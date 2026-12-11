"""Read a cached MCP report by its full content hash."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys


def main():
    parser = argparse.ArgumentParser(prog="rimkit evidence", description=__doc__)
    parser.add_argument("id", help="report_id printed by MCP")
    parser.add_argument("--full", action="store_true", help="write the exact report bytes")
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{64}", args.id):
        parser.error("expected a SHA-256 report ID")
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "rimkit/mcp"
    for path in cache.glob(f"mcp-*/{args.id}.json"):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != args.id:
            continue
        if args.full:
            sys.stdout.buffer.write(raw)
        else:
            print(path)
            try:
                report = json.loads(raw)
            except ValueError:
                return
            if isinstance(report, dict):
                print(json.dumps({key: report[key] for key in
                                  ("operation", "status", "result_count", "truncated")
                                  if key in report}))
        return
    parser.error("report absent or changed in this user's MCP cache")


if __name__ == "__main__":
    main()
