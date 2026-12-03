#!/usr/bin/env python3
"""Shared versioned JSON envelope for RimKit command-line tools."""

SCHEMA = 1


def envelope(operation, status, result_count=0, truncated=False, results=None,
             evidence=None, warnings=None, unknowns=None, **extra):
    payload = {
        "schema": SCHEMA,
        "ok": status not in {"tool_failure", "invalid_input", "not_found",
                             "source_missing", "ambiguous", "stale_index",
                             "profile_missing", "unchecked", "runtime_failed",
                             "approval_required"},
        "operation": operation,
        "status": status,
        "result_count": result_count,
        "truncated": truncated,
        "results": results or [],
        "evidence": evidence or [],
        "warnings": warnings or [],
        "unknowns": unknowns or [],
    }
    payload.update(extra)
    return payload


def error(operation, status, message, **extra):
    return envelope(operation, status, warnings=[message], **extra)
