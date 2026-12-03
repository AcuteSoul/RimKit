#!/usr/bin/env python3
"""Validate a typed Def/XML plan without writing files."""

import argparse
import json
import sys
from pathlib import Path

from lxml import etree

from rwjson import envelope, error


OPERATIONS = {"add", "replace", "remove", "set", "insert"}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("validate",))
    ap.add_argument("plan")
    ap.add_argument("--allowlist")
    args = ap.parse_args()
    try:
        plan = json.loads(Path(args.plan).read_text())
        if not isinstance(plan, dict) or plan.get("schema") != 1:
            raise ValueError("plan schema must be 1")
        target = plan.get("target")
        if not isinstance(target, dict) or not target.get("source"):
            raise ValueError("plan target.source is required")
        if plan.get("operation") not in OPERATIONS:
            raise ValueError("unsupported plan operation")
        if not isinstance(plan.get("evidence"), list) or not plan["evidence"]:
            raise ValueError("plan evidence must contain at least one ID")
        if any(not isinstance(item, str) for item in plan["evidence"]):
            raise ValueError("plan evidence IDs must be strings")
        expected = plan.get("expected_matches")
        if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
            raise ValueError("expected_matches must be a non-negative integer")
        source = Path(target["source"]).expanduser().resolve()
        if args.allowlist:
            policy = json.loads(Path(args.allowlist).read_text())
            if not isinstance(policy, dict):
                raise ValueError("allowlist must be a JSON object")
            allowed = set(policy.get("allowed_files", []))
            workspace = Path(policy.get("workspace", ".")).resolve()
            try:
                relative = source.relative_to(workspace).as_posix()
            except ValueError:
                print(json.dumps(error(
                    "rimplan.validate", "approval_required",
                    "plan source is outside workspace")))
                return 1
            if relative not in allowed:
                print(json.dumps(error(
                    "rimplan.validate", "approval_required",
                    f"plan source is outside allowlist: {relative}")))
                return 1
        root = etree.parse(str(source)).getroot()
        matches = root.xpath(plan["xpath"])
        actual = len(matches)
        status = "found" if actual == expected else "invalid_input"
        result = {
            "source": str(source),
            "xpath": plan["xpath"],
            "operation": plan["operation"],
            "expected_matches": expected,
            "actual_matches": actual,
            "evidence": plan["evidence"],
        }
        print(json.dumps(envelope(
            "rimplan.validate", status, result_count=1, results=[result],
            unknowns=[] if status == "found" else [
                "plan must be corrected before any write operation"])))
        return 0 if status == "found" else 1
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError,
            etree.XMLSyntaxError, etree.XPathError) as exc:
        print(json.dumps(error("rimplan.validate", "invalid_input", str(exc))))
        return 2


if __name__ == "__main__":
    sys.exit(main())
