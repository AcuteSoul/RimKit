#!/usr/bin/env python3
"""Check proposed paths against a local allowlist policy."""

import argparse
import json
import os
import stat
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from rwjson import JsonArgumentParser, emit, envelope, sha256


PROTECTED = {".git", "core", "workshop", "game", "saves", "modsconfig.xml"}


class Refusal(ValueError):
    """The input describes a change that needs approval."""


def string(value, label):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def strings(value, label, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"{label} must be {'a non-empty' if nonempty else 'an'} array")
    return [string(item, label) for item in value]


def check_name(value):
    name = ".".join(string(value, "required check name").split())
    if not all(name.split(".")):
        raise ValueError(f"invalid required check name: {value}")
    return name


def schema_one(value):
    return type(value) is int and value == 1


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def json_object(raw):
    value = json.loads(raw, object_pairs_hook=strict_object, parse_constant=invalid_constant)
    if not isinstance(value, dict):
        raise ValueError("JSON document must be an object")
    return value


def read_regular(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"expected a regular file: {path}")
        return stream.read()


def input_path(value, base=None):
    path = Path(string(value, "path")).expanduser()
    if not path.is_absolute():
        path = (base or Path.cwd()) / path
    return path.resolve()


def lexical_path(value, base):
    path = Path(string(value, "path")).expanduser()
    if ".." in path.parts:
        raise Refusal(f"path_traversal:{value}")
    return path if path.is_absolute() else base / path


def reject_symlinks(path, base):
    for entry in (*reversed(path.parents), path):
        if entry.is_relative_to(base) and entry.is_symlink():
            raise Refusal(f"symlink:{entry}")


def protected_path(path):
    # Reuse the read-only profile's configured paths, and also protect the
    # standard installation if the current process selected a fixture.
    import rwenv
    from rwprofile import CONFIG, DEFAULT_CONFIG, ENV

    standard = rwenv.Environment.from_environ({k: v for k, v in os.environ.items()
                                               if not k.startswith("RIMWORLD_")})
    roots = (*ENV.protected_roots, CONFIG, DEFAULT_CONFIG.parent.parent, *standard.protected_roots)
    return (any(part.casefold() in PROTECTED for part in path.parts)
            or any(path.is_relative_to(root.resolve()) for root in roots))


def workspace_path(value, workspace):
    lexical = lexical_path(value, workspace)
    try:
        path = lexical.resolve()
    except RuntimeError as exc:
        raise Refusal(f"symlink:{value}") from exc
    if not lexical.is_relative_to(workspace) or not path.is_relative_to(workspace):
        raise Refusal(f"outside_workspace:{value}")
    reject_symlinks(lexical, workspace)
    if path == workspace or (path.exists() and not path.is_file()):
        raise Refusal(f"not_regular_file:{value}")
    if any(entry.exists() and not entry.is_dir() for entry in path.parents):
        raise Refusal(f"not_directory:{value}")
    return path, path.relative_to(workspace).as_posix()


def policy_entry(value, workspace):
    path = lexical_path(value, workspace)
    if path == workspace or not path.is_relative_to(workspace):
        raise ValueError(f"policy path outside workspace: {value}")
    return path.relative_to(workspace).as_posix()


@dataclass(frozen=True)
class Policy:
    path: Path
    digest: str
    workspace: Path
    allowed: frozenset
    forbidden: frozenset
    checks: tuple
    versioned: bool

    @classmethod
    def load(cls, path, workspace=None, *, legacy=False, raw=None):
        raw = read_regular(path) if raw is None else raw
        policy = json_object(raw)
        versioned = "schema" in policy
        if (versioned and not schema_one(policy["schema"])) or (not versioned and not legacy):
            raise ValueError("policy schema must be 1")
        configured = policy.get("workspace")
        if versioned or "workspace" in policy:
            configured = input_path(configured, path.parent)
        root = workspace or configured or Path.cwd().resolve()
        if configured and configured != root:
            raise ValueError("policy workspace differs from the selected workspace")
        if not root.is_dir():
            raise ValueError("policy workspace is not a directory")
        allowed = strings(policy.get("allowed_files"), "allowed_files")
        forbidden = strings(policy.get("forbidden_paths", []), "forbidden_paths")
        checks = strings(policy.get("required_checks", []), "required_checks")
        if len(set(map(check_name, checks))) != len(checks):
            raise ValueError("duplicate policy required check")
        if versioned and not {"forbidden_paths", "required_checks"} <= policy.keys():
            raise ValueError("schema 1 policy requires forbidden_paths and required_checks")
        try:
            # Aliases cannot grant membership. A forbidden alias also bans its
            # resolved destination.
            allowed = frozenset(policy_entry(item, root) for item in allowed)
            denied = {policy_entry(item, root) for item in forbidden}
            for name in tuple(denied):
                resolved = (root / name).resolve()
                if resolved.is_relative_to(root):
                    denied.add(resolved.relative_to(root).as_posix())
        except (Refusal, RuntimeError) as exc:
            raise ValueError(f"invalid policy path: {exc}") from exc
        return cls(path, sha256(raw), root, allowed, frozenset(denied), tuple(checks), versioned)

    def is_forbidden(self, path):
        return protected_path(path) or (
            path.is_relative_to(self.workspace) and any(
                path.is_relative_to(self.workspace / prefix) for prefix in self.forbidden))

    def check(self, value):
        path, relative = workspace_path(value, self.workspace)
        if self.is_forbidden(path) or ".rimkit-backups" in Path(relative).parts:
            raise Refusal(f"forbidden_path:{relative}")
        if relative not in self.allowed:
            raise Refusal(f"outside_allowlist:{relative}")
        return path, relative


def artifact_path(value, *, policy=None, reserved=(), backup=False):
    path = lexical_path(value, Path.cwd())
    reject_symlinks(path, Path(path.anchor))
    if protected_path(path) or (policy and policy.is_forbidden(path)):
        raise Refusal(f"forbidden artifact location: {path}")
    if not backup and ".rimkit-backups" in path.parts:
        raise Refusal(f"reserved backup location: {path}")
    if any(path.is_relative_to(entry) for entry in reserved):
        raise Refusal(f"artifact location overlaps a workflow input or target: {path}")
    return path


def reserved_paths(values, base):
    """Reserve requested spellings and aliases even when the path gate rejects them."""
    paths = set()
    for value in values:
        try:
            path = base / Path(string(value, "path")).expanduser()
            paths.add(path)
            paths.add(path.resolve())
        except (OSError, ValueError, RuntimeError):
            continue
    return paths


def save_artifact(report_dir, payload, *, raw_plan=None, changes=(), policy=None, reserved=()):
    if not report_dir:
        return
    try:
        root = artifact_path(report_dir, policy=policy, reserved=reserved)
        root.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="rimkit-", dir=root))
        payload["artifact_path"] = str(directory)
        if raw_plan is not None:
            (directory / "plan.json").write_bytes(raw_plan)
            payload["plan_artifact"] = str(directory / "plan.json")
        if not payload["ok"]:
            diff = directory / "proposed-changes.json"
            diff.write_text(json.dumps(list(changes), indent=2) + "\n")
            payload["diff_artifact"] = str(diff)
        report = directory / "report.json"
        rendered = {**payload, "report_path": str(report)}
        report.write_text(json.dumps(rendered, indent=2) + "\n")
        payload["report_path"] = str(report)
    except (OSError, ValueError, RuntimeError) as exc:
        payload["unknowns"].append(f"could not retain report artifact: {exc}")


def main():
    parser = JsonArgumentParser("rimallow.check", description=__doc__)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--path", action="append", default=[])
    parser.add_argument("--workspace")
    parser.add_argument("--report-dir")
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    policy = policy_path = policy_hash = workspace = None
    checked, violations, unknowns = [], [], []
    status, code = "found", 0
    try:
        policy_path = input_path(args.policy)
        workspace = input_path(args.workspace) if args.workspace else None
        raw = read_regular(policy_path)
        policy_hash = sha256(raw)
        policy = Policy.load(policy_path, workspace, legacy=True, raw=raw)
        for value in args.path:
            try:
                checked.append(policy.check(value)[1])
            except Refusal as exc:
                violations.append(str(exc))
        if violations:
            status, code = "approval_required", 1
            unknowns.append("diff must be preserved and reviewed before approval")
    except (OSError, ValueError, RuntimeError) as exc:
        status, code = "invalid_input", 2
        violations.append(str(exc))
    result = {"workspace": str(policy.workspace) if policy else None, "checked_paths": checked,
              "violations": violations, "required_checks": list(policy.checks) if policy else []}
    payload = envelope(
        "rimallow.check", status, results=[result], warnings=violations, unknowns=unknowns,
        command_exit_code=code, plan_hash=None, policy_hash=policy_hash, ownership_hash=None,
        policy_path=str(policy_path or args.policy), ownership_path=None, violations=violations,
        changed_files=[], expected_hashes={}, actual_hashes={}, diff_artifact=None)
    base = policy.workspace if policy else workspace or Path.cwd()
    reserved = reserved_paths(args.path, base)
    if policy:
        reserved.update(reserved_paths(policy.allowed, base))
    if policy_path:
        reserved.add(policy_path)
    save_artifact(args.report_dir, payload, policy=policy, reserved=reserved,
                  changes=[{"path": value} for value in args.path])
    return emit(payload, code)


if __name__ == "__main__":
    sys.exit(main())
