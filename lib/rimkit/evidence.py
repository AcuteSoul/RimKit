"""Read a cached MCP report by its full content hash."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys


def cache_root():
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "rimkit/mcp"


def save_report(directory, raw):
    data = raw.encode("utf-8")
    key = hashlib.sha256(data).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (key + ".json")
    if not path.exists():
        path.write_bytes(data)
    return str(path), key


def select(raw, field):
    """Select a field from the producer JSON, never execute a query."""
    value = json.loads(raw)
    for part in field.split("."):
        if isinstance(value, list) and part.isdecimal():
            value = value[int(part)]
        elif isinstance(value, dict):
            value = value[part]
        else:
            raise ValueError("invalid field")
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser(prog="rimkit evidence", description=__doc__)
    parser.add_argument("id", help="report_id printed by MCP")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--select", metavar="FIELD", help="one JSON path, e.g. scoped.results.3 or results.0.xml")
    mode.add_argument("--full", action="store_true", help="write the exact report bytes")
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{64}", args.id):
        parser.error("expected a SHA-256 report ID")
    cache = cache_root()
    for path in cache.glob(f"mcp-*/{args.id}.json"):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != args.id:
            continue
        if args.select is not None:
            try:
                text = select(raw, args.select)
            except (ValueError, KeyError, IndexError):
                parser.error("field absent or report is not JSON")
            if len(text.encode()) > 4096:
                parser.error("field exceeds 4096 bytes; select a child or redirect --full to a file")
            print(text)
        elif args.full:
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
