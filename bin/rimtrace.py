#!/usr/bin/env python3
"""Build a read-only, evidence-backed task trace for a mod search."""

import json
import subprocess
import sys
from pathlib import Path

from rwjson import emit, envelope, error, validate_envelope


RWFIND = Path(__file__).resolve().with_name("rwfind")


def lookup(operation, *args):
    try:
        result = subprocess.run(
            [sys.executable, str(RWFIND), "--json", *args],
            capture_output=True, text=True)
        payload = validate_envelope(json.loads(result.stdout))
        if (payload["operation"] != operation or (result.returncode == 0) != payload["ok"]
                or payload.get("command_exit_code", result.returncode) != result.returncode):
            raise ValueError("unexpected operation or exit status")
        return payload
    except (OSError, ValueError) as exc:
        return error(operation, "tool_failure", f"rwfind {' '.join(args)}: {exc}")


def main():
    args = [arg for arg in sys.argv[1:] if arg != "--json"]
    operation = "rimcode.trace"
    if len(args) != 3 or args[0] != "trace" or not all(arg.strip() for arg in args[1:]):
        if "--json" not in sys.argv[1:]:
            print("usage: rimtrace trace MOD TERM", file=sys.stderr)
        return emit(error(operation, "invalid_input", "usage: rimtrace trace MOD TERM"), 2)
    mod, term = args[1:]
    context = lookup("rwfind.context", "--context", mod)
    scoped = lookup("rwfind.scoped", "--in", mod, "-s", term)
    matches = scoped["results"]
    unknowns = [
        "caller was not established by scoped text search",
        "behavior owner was not established by an exact API lookup",
        "nearest working patch was not established",
        "invariant requires task-specific evidence",
        *context["unknowns"], *scoped["unknowns"],
    ]
    checked = list(dict.fromkeys(context.get("checked_sources", []) + scoped.get("checked_sources", [])))
    ids = list(dict.fromkeys(context["evidence"] + scoped["evidence"]))
    result = {
        "task": f"trace {mod} {term}",
        **{field: {"status": "UNKNOWN", "value": None} for field in
           ("possible_owner", "caller", "exact_api", "source_def_xml", "proposed_file")},
        "nearest_example": matches[:8],
        "required_checks": ["rwcheck", "rwtest"],
        "checked_sources": checked,
        "evidence_ids": ids,
        "evidence": {"context": context["results"], "scoped": matches},
        "unknowns": unknowns,
    }
    status = next((report["status"] for report in (context, scoped) if not report["ok"]), "unchecked")
    return emit(envelope(
        operation, status, results=[result], evidence=ids, unknowns=unknowns,
        warnings=context["warnings"] + scoped["warnings"], checked_sources=checked,
        truncated=context["truncated"] or scoped["truncated"] or len(matches) > 8,
        context=context, scoped=scoped))


if __name__ == "__main__":
    sys.exit(main())
