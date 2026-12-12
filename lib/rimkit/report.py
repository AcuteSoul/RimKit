"""Shared versioned JSON envelope and evidence for RimKit CLI tools."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


SCHEMA = 1
FAILURE_STATUSES = frozenset({
    "tool_failure", "invalid_input", "not_found", "source_missing",
    "ambiguous", "stale_index", "profile_missing", "unchecked",
    "runtime_failed", "approval_required",
})
EVIDENCE_LEVELS = (
    "syntax_valid", "references_valid", "compiled", "load_tested",
    "runtime_tested", "save_reload_tested", "visual_tested",
)


def envelope(operation, status, result_count=None, truncated=False, results=None,
             evidence=None, warnings=None, unknowns=None, **extra):
    results = [] if results is None else results
    return {
        **extra,
        "schema": SCHEMA,
        "ok": status not in FAILURE_STATUSES,
        "operation": operation,
        "status": status,
        "result_count": len(results) if result_count is None else result_count,
        "truncated": truncated,
        "results": results,
        "evidence": [] if evidence is None else evidence,
        "warnings": [] if warnings is None else warnings,
        "unknowns": [] if unknowns is None else unknowns,
    }


def error(operation, status, message, **extra):
    return envelope(operation, status, warnings=[message], **extra)


def emit(payload, code=None):
    if code is None:
        code = int(payload["status"] in FAILURE_STATUSES)
    print(json.dumps({**payload, "command_exit_code": code}))
    return code


class JsonArgumentParser(argparse.ArgumentParser):
    def __init__(self, operation, **kwargs):
        super().__init__(**kwargs)
        self.operation = operation

    def error(self, message):
        if "--json" in sys.argv[1:]:
            raise SystemExit(emit(error(self.operation, "invalid_input", message), 2))
        super().error(message)


def evidence_levels(*passed):
    return {name: name in passed for name in EVIDENCE_LEVELS}


def with_levels(payload, *passed):
    levels = evidence_levels(*passed)
    payload["evidence_levels"] = levels
    payload["unchecked"] = [name for name, proven in levels.items() if not proven]
    return payload


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def file_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def profile_provenance(profile, digest):
    return {"path": str(profile.config.resolve()), "sha256": digest,
            "game_version": profile.version}


def provenance(operation, source_kind, path, digest=None, **extra):
    return {
        "operation": operation,
        "source_kind": source_kind,
        "input_path": str(Path(path).resolve()),
        **({"input_sha256": digest} if digest is not None else {}),
        **extra,
    }


def with_evidence(result, origin):
    identity = json.dumps([origin, result], sort_keys=True, ensure_ascii=True).encode()
    return {**result, "provenance": origin, "evidence_id": f"ev-{sha256(identity)}"}


def validate_envelope(report):
    """Check core fields before using a report as command evidence."""
    if not isinstance(report, dict) or type(report.get("schema")) is not int or report["schema"] != SCHEMA:
        raise ValueError("expected a schema 1 report object")
    for field in ("operation", "status"):
        value = report.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"invalid envelope field {field}")
    for field in ("ok", "truncated"):
        if type(report.get(field)) is not bool:
            raise ValueError(f"invalid envelope field {field}")
    for field in ("results", "evidence", "warnings", "unknowns"):
        if not isinstance(report.get(field), list):
            raise ValueError(f"invalid envelope field {field}")
    if type(report.get("result_count")) is not int or report["result_count"] != len(report["results"]):
        raise ValueError("result_count must count returned records")
    if report["ok"] != (report["status"] not in FAILURE_STATUSES):
        raise ValueError("ok conflicts with status")
    if any(not isinstance(item, str) for field in ("warnings", "unknowns") for item in report[field]):
        raise ValueError("warnings and unknowns must contain strings")
    if "command_exit_code" in report:
        code = report["command_exit_code"]
        if type(code) is not int or (code == 0) != report["ok"]:
            raise ValueError("command_exit_code conflicts with status")
    if "evidence_levels" in report:
        levels = report["evidence_levels"]
        if (not isinstance(levels, dict) or levels.keys() != set(EVIDENCE_LEVELS)
                or any(type(value) is not bool for value in levels.values())):
            raise ValueError("invalid evidence_levels")
    return report
