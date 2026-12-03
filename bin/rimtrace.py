#!/usr/bin/env python3
"""Build a read-only, evidence-backed task trace for a mod search."""

import json
import os
import subprocess
import sys
from pathlib import Path

from rwjson import envelope, error


ROOT = Path(__file__).resolve().parent
RWFIND = ROOT / "rwfind"


def lookup(*args):
    result = subprocess.run(
        [sys.executable, str(RWFIND), "--json", *map(str, args)],
        capture_output=True, text=True)
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        return None, f"rwfind produced invalid JSON for {' '.join(map(str, args))}"
    return payload, None


def main():
    if len(sys.argv) != 4 or sys.argv[1] != "trace":
        print("usage: rimtrace trace MOD TERM", file=sys.stderr)
        return 2
    mod, term = sys.argv[2:]
    context, context_error = lookup("--context", mod)
    scoped, scoped_error = lookup("--in", mod, "-s", term)
    if context is None or scoped is None:
        message = context_error or scoped_error or "trace lookup failed"
        print(json.dumps(error("rimcode.trace", "tool_failure", message)))
        return 1
    if context.get("status") != "found":
        print(json.dumps(error(
            "rimcode.trace", context.get("status", "profile_missing"),
            "context lookup did not establish a profile-backed owner",
            context=context)))
        return 1
    if scoped.get("status") != "found":
        status = scoped.get("status", "tool_failure")
        print(json.dumps(error(
            "rimcode.trace", status,
            "scoped lookup did not establish trace evidence",
            context=context, scoped=scoped)))
        return 1

    matches = scoped.get("results", [])
    unknowns = [
        "caller was not established by scoped text search",
        "behavior owner was not established by an exact API lookup",
        "nearest working patch was not established",
        "invariant requires task-specific evidence",
    ]
    result = {
        "task": f"trace {mod} {term}",
        "possible_owner": {"status": "UNKNOWN", "value": None},
        "caller": {"status": "UNKNOWN", "value": None},
        "nearest_example": matches[:8],
        "exact_api": {"status": "UNKNOWN", "value": None},
        "source_def_xml": {"status": "UNKNOWN", "value": None},
        "proposed_file": {"status": "UNKNOWN", "value": None},
        "required_checks": ["rwcheck", "rwtest"],
        "evidence": {
            "context": context.get("results", []),
            "scoped": matches,
        },
        "unknowns": unknowns,
    }
    status = "found" if matches else "unchecked"
    print(json.dumps(envelope(
        "rimcode.trace", status, result_count=1, results=[result],
        evidence=context.get("evidence", []) +
        [item.get("file") for item in matches if item.get("file")],
        unknowns=unknowns + scoped.get("unknowns", []))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
