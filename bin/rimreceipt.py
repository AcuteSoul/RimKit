#!/usr/bin/env python3
"""Collect a small receipt from command JSON reports without changing the workspace."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def git_revision():
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def read_result(spec):
    operation, separator, filename = spec.partition("=")
    if not separator or not operation or not filename:
        raise ValueError(f"result must be OPERATION=FILE: {spec}")
    path = Path(filename).expanduser().resolve()
    raw = path.read_bytes()
    return {
        "operation": operation,
        "file": str(path),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "report": json.loads(raw),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--request", required=True)
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--result", action="append", default=[])
    ap.add_argument("--changed-file", action="append", default=[])
    ap.add_argument("--command", action="append", default=[])
    ap.add_argument("--unknown", action="append", default=[])
    ap.add_argument("--output")
    args = ap.parse_args()
    try:
        results = [read_result(spec) for spec in args.result]
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 2
    receipt = {
        "schema": 1,
        "request": args.request,
        "task_id": args.task_id,
        "git_revision": git_revision(),
        "changed_files": args.changed_file,
        "commands": args.command,
        "results": results,
        "unknowns": args.unknown,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    destination = Path(args.output).expanduser() if args.output else (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) /
        "rimkit" / "receipts" / f"{args.task_id}.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    print(destination)
    return 0


if __name__ == "__main__":
    sys.exit(main())
