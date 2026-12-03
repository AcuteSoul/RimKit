#!/usr/bin/env python3
"""Check proposed paths against a local allowlist policy."""

import argparse
import json
import sys
from pathlib import Path

from rwjson import envelope, error


def relative(path, workspace):
    resolved = Path(path).expanduser().resolve()
    try:
        return resolved.relative_to(workspace.resolve()).as_posix()
    except ValueError:
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--policy", required=True)
    ap.add_argument("--path", action="append", default=[])
    ap.add_argument("--workspace", default=".")
    args = ap.parse_args()
    try:
        policy = json.loads(Path(args.policy).read_text())
        if not isinstance(policy, dict):
            raise ValueError("policy must be a JSON object")
        for field in ("allowed_files", "forbidden_paths", "required_checks"):
            if field in policy and not isinstance(policy[field], list):
                raise ValueError(f"policy field {field} must be an array")
            if field in policy and any(not isinstance(item, str) for item in policy[field]):
                raise ValueError(f"policy field {field} must contain strings")
        workspace = Path(args.workspace).expanduser().resolve()
        allowed = set(policy.get("allowed_files", []))
        forbidden = tuple(policy.get("forbidden_paths", []))
        paths = [relative(path, workspace) for path in args.path]
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps(error("rimallow.check", "invalid_input", str(exc))))
        return 2
    unknown = [path for path in paths if path is None]
    violations = [
        path for path in paths if path is not None and (
            path not in allowed or any(
                path == prefix or path.startswith(prefix.rstrip("/") + "/")
                for prefix in forbidden))
    ]
    if unknown:
        violations.extend(f"outside_workspace:{path}" for path in args.path
                          if relative(path, workspace) is None)
    status = "found" if not violations else "approval_required"
    result = {
        "workspace": str(workspace),
        "checked_paths": [path for path in paths if path is not None],
        "violations": violations,
        "required_checks": policy.get("required_checks", []),
    }
    print(json.dumps(envelope(
        "rimallow.check", status, result_count=1, results=[result],
        unknowns=[] if not violations else [
            "diff must be preserved and reviewed before approval"])))
    return 0 if not violations else 1


if __name__ == "__main__":
    sys.exit(main())
