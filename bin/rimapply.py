#!/usr/bin/env python3
"""Validate, safely apply, and roll back an owned file-change plan."""

import argparse
import fcntl
import json
import os
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from rimallow import (Policy, Refusal, artifact_path, input_path, json_object, read_regular,
                      schema_one, string, workspace_path)
from rimplan import (INPUT_ERRORS, PlanAudit, hash_or_absent, load_ownership, ownership_error,
                     plan_digest, write_validation)
from rwjson import JsonArgumentParser, emit, is_sha256, sha256


DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
SNAPSHOT_ERRORS = (OSError, ValueError)


class TransactionFailure(Refusal):
    def __init__(self, message, *, changed=(), observed=None, unknowns=()):
        super().__init__(message)
        self.changed = changed
        self.observed = observed or {}
        self.unknowns = unknowns


@contextmanager
def directory(root, parts, *, create=False):
    current = os.dup(root)
    try:
        for part in parts:
            try:
                child = os.open(part, DIRECTORY, dir_fd=current)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, dir_fd=current)
                except FileExistsError:
                    pass
                child = os.open(part, DIRECTORY, dir_fd=current)
            os.close(current)
            current = child
        yield current
    finally:
        os.close(current)


@contextmanager
def lock_workspace(workspace):
    root = os.open(workspace.anchor, DIRECTORY)
    try:
        with directory(root, workspace.parts[1:]) as selected:
            fcntl.flock(selected, fcntl.LOCK_EX)
            yield selected
    finally:
        os.close(root)


@dataclass(frozen=True)
class Snapshot:
    data: bytes | None
    mode: int | None

    @property
    def digest(self):
        return sha256(self.data) if self.data is not None else None


def snapshot(workspace, relative):
    parts = Path(relative).parts
    try:
        with directory(workspace, parts[:-1]) as parent:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                mode = os.fstat(stream.fileno()).st_mode
                if not stat.S_ISREG(mode):
                    raise Refusal(f"not_regular_file:{relative}")
                return Snapshot(stream.read(), stat.S_IMODE(mode))
    except FileNotFoundError:
        return Snapshot(None, None)


def replace_file(workspace, relative, before, after):
    """Replace bytes atomically within an already opened, no-symlink parent."""
    parts = Path(relative).parts
    with directory(workspace, parts[:-1], create=after.data is not None) as parent:
        name = parts[-1]
        if snapshot(parent, name) != before:
            raise Refusal(f"target changed before write: {relative}")
        if after.data is None:
            os.unlink(name, dir_fd=parent)
            return
        temporary = ".rimkit-pending-" + uuid4().hex
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                if after.mode is not None:
                    os.fchmod(stream.fileno(), after.mode)
                stream.write(after.data)
            # Link creates a missing destination without clobbering a new file.
            if before.data is None:
                os.link(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
            else:
                os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            try:
                os.unlink(temporary, dir_fd=parent)
            except FileNotFoundError:
                pass


def transaction(workspace, changes):
    written = []
    try:
        for relative, before, after in changes:
            replace_file(workspace, relative, before, after)
            written.append((relative, after))
        for relative, _, after in changes:
            if snapshot(workspace, relative).digest != after.digest:
                raise Refusal(f"post-write hash mismatch: {relative}")
    except (OSError, ValueError, KeyboardInterrupt) as exc:
        previous = {relative: before for relative, before, _ in changes}
        failures = []
        for relative, written_snapshot in reversed(written):
            try:
                current = snapshot(workspace, relative)
                if current.digest != written_snapshot.digest:
                    raise Refusal("target no longer matches the bytes written by this operation")
                replace_file(workspace, relative, current, previous[relative])
                if snapshot(workspace, relative).digest != previous[relative].digest:
                    raise Refusal("restored hash mismatch")
            except SNAPSHOT_ERRORS as restore_error:
                failures.append(f"{relative}: {restore_error}")
        if failures:
            observed, changed, unknowns = {}, [], []
            for relative, _ in written:
                try:
                    observed[relative] = snapshot(workspace, relative).digest
                    if observed[relative] != previous[relative].digest:
                        changed.append(relative)
                except SNAPSHOT_ERRORS as read_error:
                    unknowns.append(f"could not confirm recovery hash for {relative}: {read_error}")
            raise TransactionFailure(
                f"transaction failed: {exc}; recovery incomplete: {', '.join(failures)}",
                changed=changed, observed=observed, unknowns=unknowns) from exc
        raise TransactionFailure(f"transaction failed: {exc}; written files restored") from exc


def check_pins(audit):
    for path, digest in audit.pins.items():
        if sha256(read_regular(path)) != digest:
            raise Refusal(f"workflow input changed after validation: {path}")


def prepare_apply(audit, args, workspace):
    if audit.plan.get("validation") != audit.validation():
        raise Refusal("plan has not been validated for these inputs (plan, policy, ownership, reports or staged bytes changed)")
    check_pins(audit)
    changes = []
    for item in audit.changes:
        before = snapshot(workspace, item.relative)
        audit.actual[item.relative] = before.digest
        if before.digest != item.old_hash:
            raise Refusal(f"source hash mismatch before backup: {item.relative}")
        changes.append((item.relative, before, Snapshot(item.new, before.mode)))
    root = artifact_path(args.backup_dir or str(audit.workspace / ".rimkit-backups"),
                         policy=audit.policy, reserved=audit.reserved(), backup=True)
    root.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="apply-", dir=root))
    return backup, changes


def write_backup(backup, audit, changes):
    records = []
    for relative, before, after in changes:
        digest = before.digest
        if digest is not None:
            path = backup / "files" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(before.data)
            if sha256(read_regular(path)) != digest:
                raise Refusal(f"backup hash mismatch: {relative}")
        records.append({"path": relative, "owner": audit.owner, "existed": digest is not None,
                        "old_sha256": digest, "backup_sha256": digest, "new_sha256": after.digest,
                        "old_mode": before.mode})
    manifest = {
        "schema": 1, "plan_hash": sha256(audit.raw), "plan_sha256": plan_digest(audit.plan),
        "plan_path": str(audit.path), "policy_path": str(audit.policy_path),
        "policy_hash": audit.policy_hash, "ownership_path": str(audit.ownership_path),
        "ownership_hash": audit.ownership_hash,
        "workspace": str(audit.workspace), "owner": audit.owner, "files": records,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    raw = (json.dumps(manifest, indent=2) + "\n").encode()
    digest = sha256(raw)
    (backup / "manifest.json").write_bytes(raw)
    (backup / "manifest.sha256").write_text(digest + "\n")
    return digest


def read_backup(backup):
    raw = read_regular(workspace_path("manifest.json", backup)[0])
    digest = read_regular(workspace_path("manifest.sha256", backup)[0]).decode("ascii").strip()
    if sha256(raw) != digest:
        raise Refusal("backup manifest hash mismatch")
    manifest = json_object(raw)
    if not schema_one(manifest.get("schema")) or not all(is_sha256(manifest.get(key)) for key in
            ("plan_hash", "plan_sha256", "policy_hash", "ownership_hash")):
        raise ValueError("invalid backup manifest")
    records = manifest.get("files")
    if not isinstance(records, list) or not records or any(not isinstance(item, dict) for item in records):
        raise ValueError("backup manifest requires file records")
    return manifest, digest


def rollback(audit, backup, args):
    manifest, digest = read_backup(backup)
    audit.workspace = input_path(manifest.get("workspace"))
    audit.owner = string(manifest.get("owner"), "manifest owner")
    audit.policy_path = input_path(manifest.get("policy_path"))
    audit.ownership_path = input_path(manifest.get("ownership_path"))
    audit.inputs.update((input_path(manifest.get("plan_path")), audit.policy_path, audit.ownership_path))
    audit.plan = {"files": manifest["files"]}
    with lock_workspace(audit.workspace) as workspace:
        audit.policy = Policy.load(audit.policy_path, audit.workspace)
        audit.policy_hash = audit.policy.digest
        audit.owners, audit.ownership_hash = load_ownership(audit.ownership_path, audit.workspace)
        if (audit.policy_hash, audit.ownership_hash) != (manifest["policy_hash"], manifest["ownership_hash"]):
            raise Refusal("rollback policy or ownership manifest changed after apply")
        changes, seen = [], set()
        for item in manifest["files"]:
            path, relative = audit.policy.check(item.get("path"))
            if path in audit.inputs or path.is_relative_to(backup):
                raise Refusal(f"workflow input cannot be a rollback target: {relative}")
            audit.targets.add(path)
            if relative in seen:
                raise ValueError(f"duplicate backup target: {relative}")
            seen.add(relative)
            old_hash = hash_or_absent(item.get("old_sha256"), "old_sha256")
            new_hash = item.get("new_sha256")
            backup_hash = item.get("backup_sha256")
            mode = item.get("old_mode")
            if (not is_sha256(new_hash) or item.get("existed") is not (old_hash is not None)
                    or old_hash != backup_hash or item.get("owner") != audit.owner
                    or (mode is not None and (type(mode) is not int or not 0 <= mode <= 0o7777))):
                raise ValueError(f"invalid backup entry: {relative}")
            issue = ownership_error(audit.owners, relative, audit.owner, old_hash)
            if issue:
                raise Refusal(issue)
            before = snapshot(workspace, relative)
            audit.expected[relative], audit.actual[relative] = new_hash, before.digest
            if before.digest != new_hash:
                audit.violations.append(f"target changed after apply: {relative}")
            old_path = workspace_path("files/" + relative, backup)[0]
            old = read_regular(old_path) if item["existed"] and old_path.is_file() else None
            after = Snapshot(old, mode)
            if after.digest != backup_hash:
                audit.violations.append(f"backup bytes do not match manifest: {relative}")
            changes.append((relative, before, after))
        if audit.violations:
            raise Refusal(audit.violations[0])
        output = check_output(audit, args.output)
        audit.pins.update({audit.policy_path: audit.policy_hash, audit.ownership_path: audit.ownership_hash})
        check_pins(audit)
        transaction(workspace, changes)
    restored = [{"path": relative, "sha256": after.digest} for relative, _, after in changes]
    payload = audit.payload("rimapply.rollback", "rolled_back", 0, backup=backup,
                            changed_files=[relative for relative, _, _ in changes],
                            extra={"files": restored, "backup_manifest_hash": digest})
    payload.update(plan_hash=manifest["plan_hash"], backup_manifest_hash=digest)
    return payload, output


def git_revision(workspace):
    result = subprocess.run(["git", "-C", str(workspace), "rev-parse", "HEAD"],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def check_output(audit, value):
    if not value:
        return None
    reserved = audit.reserved()
    path = artifact_path(value, policy=audit.policy, reserved=reserved)
    if any(entry.is_relative_to(path) for entry in reserved):
        raise Refusal(f"report output overlaps a workflow input or target: {path}")
    if path.exists() or not path.parent.is_dir():
        raise ValueError(f"report output must be a new file in an existing directory: {path}")
    return path


def main():
    command = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else "apply"
    parser = JsonArgumentParser("rimapply." + command, description=__doc__)
    parser.add_argument("command", choices=("plan", "check", "dry-run", "apply", "rollback"))
    parser.add_argument("path")
    parser.add_argument("--workspace")
    parser.add_argument("--allowlist")
    parser.add_argument("--ownership")
    parser.add_argument("--output")
    parser.add_argument("--backup-dir")
    parser.add_argument("--report-dir")
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    audit = PlanAudit(args.path)
    operation = "rimapply." + args.command
    backup = output = None
    try:
        if args.command == "rollback":
            backup = artifact_path(args.path, backup=True)
            payload, output = rollback(audit, backup, args)
        else:
            audit.inspect(args, require_files=True)
            revision = git_revision(audit.workspace)
            if args.command == "plan":
                write_validation(audit, args.output or args.path)
                payload = audit.payload(operation, "validated", 0, extra={"git_revision": revision})
            else:
                output = check_output(audit, args.output)
                if args.command == "apply":
                    with lock_workspace(audit.workspace) as workspace:
                        backup, changes = prepare_apply(audit, args, workspace)
                        digest = write_backup(backup, audit, changes)
                        check_pins(audit)
                        transaction(workspace, changes)
                    post_hashes = {relative: after.digest for relative, _, after in changes}
                    payload = audit.payload(operation, "applied", 0, backup=backup,
                                            changed_files=post_hashes, extra={"git_revision": revision})
                    payload.update(backup_manifest_hash=digest, post_apply_hashes=post_hashes)
                else:
                    status = "validated" if args.command == "check" else "dry_run"
                    payload = audit.payload(operation, status, 0, extra={"git_revision": revision})
    except TransactionFailure as exc:
        audit.actual.update(exc.observed)
        audit.unknowns.extend(exc.unknowns)
        payload = audit.failure(operation, exc, backup=backup, changed_files=exc.changed)
        output = None
    except INPUT_ERRORS as exc:
        payload = audit.failure(operation, exc, backup=backup)
        output = None

    audit.retain(args.report_dir, payload)
    if output:
        try:
            with output.open("x") as stream:
                stream.write(json.dumps(payload, indent=2) + "\n")
        except OSError as exc:
            payload["unknowns"].append(f"could not write report output: {exc}")
    return emit(payload, payload["command_exit_code"])


if __name__ == "__main__":
    sys.exit(main())
