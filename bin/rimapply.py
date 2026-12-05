#!/usr/bin/env python3
"""Validate, safely apply, and roll back an owned file-change plan."""

import argparse
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from rwjson import envelope, error


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    value = json.loads(Path(path).read_text())
    if not isinstance(value, dict):
        raise ValueError("JSON document must be an object")
    return value


def workspace_path(value, workspace):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = workspace / path
    path = path.resolve()
    try:
        relative = path.relative_to(workspace.resolve()).as_posix()
    except ValueError as exc:
        raise ValueError(f"path outside workspace: {value}") from exc
    return path, relative


def plan_digest(plan):
    unsigned = dict(plan)
    unsigned.pop("validation", None)
    return sha256(json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode())


def manifest_owner(manifest, relative):
    records = manifest.get("files", manifest)
    if not isinstance(records, dict):
        raise ValueError("ownership manifest files must be an object")
    record = records.get(relative)
    if isinstance(record, str):
        return record
    if isinstance(record, dict):
        return record.get("owner")
    return None


def new_bytes(item, workspace):
    if "content_base64" in item:
        return base64.b64decode(item["content_base64"], validate=True)
    if "content" in item:
        if not isinstance(item["content"], str):
            raise ValueError("content must be a string")
        return item["content"].encode()
    if "source" in item:
        source, _ = workspace_path(item["source"], workspace)
        return source.read_bytes()
    raise ValueError("file change needs content, content_base64, or source")


def load_context(plan_path, args):
    plan = read_json(plan_path)
    if plan.get("schema") != 1:
        raise ValueError("apply plan schema must be 1")
    workspace = Path(args.workspace or plan.get("workspace", ".")).expanduser().resolve()
    if not workspace.is_dir():
        raise ValueError("workspace is not a directory")
    owner = plan.get("owner")
    if not isinstance(owner, str) or not owner:
        raise ValueError("plan owner is required")
    allowlist = plan.get("allowlist")
    if allowlist is None and args.allowlist:
        policy = read_json(args.allowlist)
        allowlist = policy.get("allowed_files")
    if not isinstance(allowlist, list) or not allowlist or any(
            not isinstance(item, str) for item in allowlist):
        raise ValueError("allowlist must be a non-empty array of paths")
    manifest_path = args.ownership or plan.get("ownership_manifest")
    if not manifest_path:
        raise ValueError("ownership manifest is required")
    manifest = read_json(manifest_path)
    if not isinstance(plan.get("files"), list) or not plan["files"]:
        raise ValueError("plan files must be a non-empty array")
    return plan, workspace, owner, set(allowlist), manifest


def inspect_plan(plan_path, args, require_validation=False):
    plan, workspace, owner, allowlist, manifest = load_context(plan_path, args)
    if require_validation:
        validation = plan.get("validation", {})
        if (validation.get("status") != "validated" or
                validation.get("plan_sha256") != plan_digest(plan)):
            raise ValueError("plan has not been validated")
    records = []
    seen = set()
    for item in plan["files"]:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ValueError("each file change needs a path")
        path, relative = workspace_path(item["path"], workspace)
        if path.exists() and not path.is_file():
            raise ValueError(f"target is not a regular file: {relative}")
        if relative in seen:
            raise ValueError(f"duplicate plan path: {relative}")
        seen.add(relative)
        if relative not in allowlist:
            raise ValueError(f"path outside allowlist: {relative}")
        actual = sha256(path.read_bytes()) if path.is_file() else None
        expected = item.get("expected_sha256")
        if expected != actual:
            raise ValueError(f"source hash mismatch for {relative}")
        current_owner = manifest_owner(manifest, relative)
        if not current_owner:
            raise ValueError(f"missing owner for {relative}")
        if current_owner != owner:
            raise ValueError(f"ownership conflict for {relative}: {current_owner}")
        data = new_bytes(item, workspace)
        record = {
            "path": relative, "owner": owner, "old_sha256": actual,
            "new_sha256": sha256(data), "exists": path.exists(),
            "new_bytes": data, "absolute": path,
        }
        records.append(record)
    return plan, workspace, owner, records


def public_records(records):
    return [{k: value for k, value in item.items() if k not in ("new_bytes", "absolute")}
            for item in records]


def git_revision(workspace):
    result = subprocess.run(["git", "-C", str(workspace), "rev-parse", "HEAD"],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def report(operation, status, plan, workspace, owner, records, backup=None, warning=None):
    result = {
        "plan": plan,
        "files": public_records(records),
        "backup_location": str(backup) if backup else None,
        "owner": owner,
        "git_revision": git_revision(workspace),
        "status": status,
    }
    return envelope(operation, status, result_count=1, results=[result],
                    warnings=[warning] if warning else [])


def write_backup(backup, plan_path, workspace, owner, records):
    entries = []
    for item in records:
        target = item["absolute"]
        current_hash = sha256(target.read_bytes()) if target.is_file() else None
        if current_hash != item["old_sha256"]:
            raise ValueError(f"source changed before backup: {item['path']}")
        backup_file = backup / "files" / item["path"]
        if target.is_file():
            backup_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(target, backup_file)
        entries.append({
            "path": item["path"], "owner": owner, "existed": item["exists"],
            "old_sha256": item["old_sha256"],
            "backup_sha256": sha256(target.read_bytes()) if target.is_file() else None,
            "new_sha256": item["new_sha256"],
        })
    manifest = {
        "schema": 1, "plan_sha256": plan_digest(read_json(plan_path)),
        "workspace": str(workspace), "owner": owner, "files": entries,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path = backup / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    (backup / "manifest.sha256").write_text(sha256(manifest_path.read_bytes()) + "\n")


def restore_after_failed_apply(backup, workspace, manifest):
    """Restore the pre-apply bytes without trusting the partially written tree."""
    for item in manifest["files"]:
        target, _ = workspace_path(item["path"], workspace)
        backup_file = backup / "files" / item["path"]
        if item["existed"]:
            if not backup_file.is_file() or sha256(backup_file.read_bytes()) != item["backup_sha256"]:
                raise ValueError(f"backup bytes do not match manifest: {item['path']}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(backup_file, target)
        elif target.exists():
            target.unlink()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("plan", "check", "dry-run", "apply", "rollback"))
    ap.add_argument("path")
    ap.add_argument("--workspace")
    ap.add_argument("--allowlist")
    ap.add_argument("--ownership")
    ap.add_argument("--output")
    ap.add_argument("--backup-dir")
    args = ap.parse_args()
    try:
        if args.command == "rollback":
            backup = Path(args.path).expanduser().resolve()
            manifest = read_json(backup / "manifest.json")
            workspace = Path(manifest["workspace"]).resolve()
            manifest_hash = (backup / "manifest.sha256").read_text().strip()
            if sha256((backup / "manifest.json").read_bytes()) != manifest_hash:
                raise ValueError("backup manifest hash mismatch")
            restored = []
            for item in manifest["files"]:
                target, _ = workspace_path(item["path"], workspace)
                backup_file = backup / "files" / item["path"]
                current_hash = sha256(target.read_bytes()) if target.is_file() else None
                if current_hash != item["new_sha256"]:
                    raise ValueError(f"target changed after apply: {item['path']}")
                if item["existed"]:
                    if not backup_file.is_file() or sha256(backup_file.read_bytes()) != item["backup_sha256"]:
                        raise ValueError(f"backup bytes do not match manifest: {item['path']}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(backup_file, target)
                elif target.exists():
                    target.unlink()
                restored.append({"path": item["path"], "sha256": sha256(target.read_bytes()) if target.is_file() else None})
            result = {"backup_location": str(backup), "files": restored,
                      "owner": manifest.get("owner"), "status": "rolled_back"}
            payload = envelope("rimapply.rollback", "rolled_back", result_count=1, results=[result])
        else:
            validated = args.command in ("apply",)
            plan, workspace, owner, records = inspect_plan(args.path, args, validated)
            if args.command in ("plan", "check"):
                plan["validation"] = {"status": "validated", "plan_sha256": plan_digest(plan)}
                if args.command == "plan":
                    destination = Path(args.output) if args.output else Path(args.path)
                    destination.write_text(json.dumps(plan, indent=2) + "\n")
                payload = report("rimapply." + args.command, "validated",
                                 plan, workspace, owner, records)
            elif args.command == "dry-run":
                payload = report("rimapply.dry-run", "dry_run", plan, workspace, owner, records)
            else:
                backup_root = Path(args.backup_dir or workspace / ".rimkit-backups").resolve()
                backup_root.mkdir(parents=True, exist_ok=True)
                backup = Path(tempfile.mkdtemp(prefix="apply-", dir=backup_root))
                write_backup(backup, args.path, workspace, owner, records)
                backup_manifest = read_json(backup / "manifest.json")
                try:
                    for item in records:
                        item["absolute"].parent.mkdir(parents=True, exist_ok=True)
                        item["absolute"].write_bytes(item["new_bytes"])
                    for item in records:
                        if sha256(item["absolute"].read_bytes()) != item["new_sha256"]:
                            raise ValueError(f"post-apply hash mismatch: {item['path']}")
                except Exception:
                    restore_after_failed_apply(backup, workspace, backup_manifest)
                    raise
                payload = report("rimapply.apply", "applied", plan, workspace, owner, records, backup)
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if args.output and args.command != "plan":
            Path(args.output).write_text(text)
        print(text, end="")
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError,
            base64.binascii.Error) as exc:
        print(json.dumps(error("rimapply." + args.command, "approval_required", str(exc))))
        return 1


if __name__ == "__main__":
    sys.exit(main())
