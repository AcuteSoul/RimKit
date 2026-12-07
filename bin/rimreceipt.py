#!/usr/bin/env python3
"""Collect hashed command reports into a receipt outside the workspace by default."""

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from rwaccept import (collect_probe, log_game_version, save_reload_shape, strict_json,
                      succeeded_pickle, verify_log, verify_save_reload)
from rwbuild import verify_stage
from rwjson import (JsonArgumentParser, emit, envelope, error, evidence_levels, file_hash,
                    is_sha256, sha256, validate_envelope)


REPORT_SECTIONS = {
    "rimcode.trace": "task_trace",
    "rimplan": "plan",
    "rwbuild": "build_result",
    "rwtest.run": "rwtest_result",
    "rwaccept": "acceptance",
}
EXTERNAL_OPERATIONS = {"rwaccept.run": "rwaccept", "rwbuild": "rwbuild",
                       "plan": "rimplan", "save_reload": "save_reload"}


def git(*args):
    result = subprocess.run(["git", *args], capture_output=True)
    return result.stdout if result.returncode == 0 else None


def receipt_diff(changed_files):
    """Hash tracked Git diff plus deterministic bytes for listed untracked files."""
    diff = git("diff", "--binary", "HEAD", "--") or b""
    repo = Path.cwd().resolve()
    additions = bytearray()
    for value in changed_files:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = repo / path
        path = path.resolve()
        relative = path.relative_to(repo).as_posix() if path.is_relative_to(repo) else str(path)
        tracked = git("ls-files", "--error-unmatch", "--", relative)
        if tracked or not path.is_file():
            continue
        data = path.read_bytes()
        additions.extend(f"\nRIMKIT-UNTRACKED\0{relative}\0{len(data)}\0".encode())
        additions.extend(data)
    return diff + bytes(additions)


def object_field(report, key):
    value = report.get(key)
    return value if isinstance(value, dict) else {}


def build_manifest(report):
    return (report.get("game_version") == "1.6" and report.get("target_framework") == "net472"
            and isinstance(report.get("command"), list) and bool(report["command"])
            and report["command"][0] == "rwbuild.py"
            and isinstance(report.get("input_dlls"), dict)
            and is_sha256(object_field(report, "mod_dll").get("sha256"))
            and isinstance(object_field(report, "mod_dll").get("name"), str))


def read_result(spec):
    label, separator, filename = spec.partition("=")
    if not separator or not label.strip() or not filename:
        raise ValueError(f"result must be OPERATION=FILE: {spec}")
    path = Path(filename).expanduser().resolve()
    raw = path.read_bytes()
    try:
        report = strict_json(raw)
        if not isinstance(report, dict) or type(report.get("schema")) is not int or report["schema"] != 1:
            raise ValueError("expected a schema 1 report object")
        operation = report.get("operation")
        if operation == "rwaccept.run":
            if (report.get("status") not in ("PASS", "FAIL", "BLOCKED")
                    or not isinstance(report.get("reasons"), list)
                    or not all(type(report.get(key)) is bool for key in
                               ("load_tested", "runtime_tested", "save_reload_tested"))):
                raise ValueError("invalid rwaccept report")
        elif label in {"rwbuild", "rwbuild.py", "rwbuild.build"} and build_manifest(report):
            operation = "rwbuild"
        elif label in {"plan", "rimplan"} and isinstance(report.get("target"), dict) and isinstance(
                report.get("xpath"), str) and report.get("operation") in {"add", "replace", "remove", "set", "insert"}:
            operation = "plan"
        elif label == "save_reload" and save_reload_shape(report):
            operation = "save_reload"
        else:
            validate_envelope(report)
        family = EXTERNAL_OPERATIONS.get(operation, operation.split(".", 1)[0])
        aliases = {operation, family}
        if operation == "rimcode.trace":
            aliases.update(("rimtrace", "rimtrace.py", "rimtrace.trace"))
        if operation == "rwbuild":
            aliases.update(("rwbuild.py", "rwbuild.build"))
        if label not in aliases:
            raise ValueError(f"label {label!r} does not match report operation {operation!r}")
        unknowns = report.get("unknowns", [])
        if not isinstance(unknowns, list) or any(not isinstance(item, str) for item in unknowns):
            raise ValueError("unknowns must contain strings")
        for field in ("evidence", "results", "compiler_evidence"):
            if field in report and not isinstance(report[field], list):
                raise ValueError(f"{field} must be an array")
        groups = report.get("groups", [])
        if operation.startswith("rwlog.") and (
                not isinstance(groups, list) or any(not isinstance(group, dict) for group in groups)):
            raise ValueError("rwlog groups must be objects")
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return {"operation": label, "file": str(path), "sha256": sha256(raw), "report": report}, operation


def rwtest_levels(report, snapshot=None):
    try:
        validate_envelope(report)
    except ValueError:
        return set()
    if (report.get("operation") != "rwtest.run" or report.get("status") != "found"
            or report.get("command_exit_code", 0) != 0):
        return set()
    rows = report.get("results")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return set()
    run = rows[0]
    if (run.get("process_started") is not True or run.get("no_log_errors") is not True
            or not is_sha256(run.get("log_hash"))):
        return set()
    directory = run.get("artifact_path")
    if not directory or not isinstance(directory, str):
        return set()
    try:
        log_path = Path(snapshot or run.get("log_path") or Path(directory) / "Player.log")
        log = log_path.read_bytes()
        game_version = log_game_version(log.decode("utf-8"))
        if sha256(log) != run["log_hash"] or game_version is None or game_version != run.get("game_version"):
            return set()
        groups, parsed = verify_log(log_path, run["log_hash"])
        if groups or not parsed["verified"]:
            return set()
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        return set()
    levels = set()
    claims = object_field(report, "evidence_levels")
    if (claims.get("load_tested") is True and run.get("load_tested") is True
            and run.get("startup_idle") is True and run.get("stop_reason") == "idle"
            and (run.get("required_markers") == [] or run.get("readiness_marker") is True)):
        levels.add("load_tested")
    pickle = object_field(run, "pickle")
    expected = pickle.get("expected_scenario")
    if (claims.get("runtime_tested") is True and run.get("runtime_tested") is True
            and run.get("scenario_passed") is True and run.get("stop_reason") == "exit"
            and type(run.get("process_exit_code")) is int and run["process_exit_code"] == 0
            and isinstance(expected, str) and expected.strip() and pickle.get("matched_scenario") == expected
            and succeeded_pickle(Path(directory), run, expected)):
        levels.add("runtime_tested")
    return levels


def report_levels(operation, report):
    if operation == "save_reload":
        # A standalone report carries assertions, but needs a matching runtime and save.
        return set()
    if operation == "rwtest.run":
        return rwtest_levels(report)
    if operation == "rwaccept.run":
        if report["status"] != "PASS":
            return set()
        run_report = object_field(report, "rwtest")
        log = object_field(report, "log_evidence")
        nested = rwtest_levels(run_report, log.get("log_path"))
        if not nested:
            return set()
        run = run_report["results"][0]
        parser = object_field(log, "parser_result")
        verified_log = (parser.get("verified") is True and parser.get("returncode") == 0
                        and parser.get("status") == "clean" and log.get("groups") == []
                        and is_sha256(log.get("log_hash"))
                        and log["log_hash"] == report.get("log_hash") == run.get("log_hash")
                        and parser.get("input_sha256") == log["log_hash"]
                        and parser.get("changed_during_read") is False
                        and parser.get("incomplete") is False)
        if not verified_log or report.get("error_groups_clear") is not True:
            return set()
        try:
            if file_hash(log["log_path"]) != log["log_hash"]:
                return set()
        except (OSError, KeyError, TypeError):
            return set()
        levels = set()
        if (report["load_tested"] and report.get("readiness") is True
                and nested & {"load_tested", "runtime_tested"}):
            levels.add("load_tested")
        pickle = object_field(report, "pickle")
        if (report["runtime_tested"] and pickle.get("passed") is True
                and "runtime_tested" in nested and
                pickle.get("scenario") == run["pickle"]["matched_scenario"]):
            levels.add("runtime_tested")
        return levels

    claims = object_field(report, "evidence_levels")
    if operation in {"rwcheck.cs", "rwcheck.csproj"}:
        if (report["status"] != "compiled" or type(report.get("exit_code")) is not int
                or report["exit_code"] != 0):
            return set()
        candidates = {"syntax_valid", "references_valid", "compiled"}
    elif operation in {"rwcheck.def", "rwcheck.patch", "rwcheck.mod"} and report["status"] == "checked":
        candidates = {"syntax_valid", "references_valid"} if operation != "rwcheck.mod" else {"syntax_valid"}
    else:
        return set()
    return {key for key in candidates if claims.get(key) is True and report.get(key) is True}


def linked_observations(reports):
    observed = set()
    save_reports = {record["sha256"] for record, kind in reports if kind == "save_reload"}
    for record, kind in reports:
        if kind != "rwaccept.run":
            continue
        acceptance = record["report"]
        if "runtime_tested" not in report_levels(kind, acceptance):
            continue
        run = acceptance["rwtest"]["results"][0]
        log = acceptance["log_evidence"]
        try:
            raw = Path(log["log_path"]).read_bytes()
            if sha256(raw) != log["log_hash"]:
                continue
            text = raw.decode("utf-8")
            probe = object_field(acceptance, "probe")
            if (acceptance.get("game_state_observed") is True
                    and probe == collect_probe(text, run, log["groups"]) and "problem" not in probe):
                observed.add("game_state_observed")
            asserted = object_field(acceptance, "save_reload")
            evidence = object_field(asserted, "evidence")
            if (asserted.get("passed") is True and evidence.get("sha256") in save_reports
                    and evidence == verify_save_reload(Path(evidence["path"]), Path(run["artifact_path"]),
                                                       run, acceptance["pickle"]["scenario"], text)):
                observed.add("save_reload_tested")
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return observed


def collect_provenance(report, profiles, dlls):
    fields = [report, *report.get("results", []), *report.get("compiler_evidence", [])]
    for row in fields:
        if not isinstance(row, dict):
            continue
        origin = object_field(row, "provenance")
        profile = origin.get("profile", row.get("profile"))
        if row.get("operation") == "rwaccept.run" and isinstance(profile, str):
            profile = {"path": profile, "sha256": row.get("profile_hash"),
                       "game_version": row.get("version")}
        if isinstance(profile, dict) and isinstance(profile.get("path"), str) and is_sha256(
                profile.get("sha256")) and profile.get("game_version") == "1.6":
            profiles.add((profile["path"], profile["sha256"], profile["game_version"]))
        path, digest = origin.get("assembly_path"), origin.get("assembly_sha256")
        if isinstance(path, str) and is_sha256(digest):
            dlls.setdefault(path, set()).add(digest)
        for path, digest in object_field(row, "dll_hashes").items():
            if is_sha256(digest):
                dlls.setdefault(path, set()).add(digest)
    if build_manifest(report):
        for name, pin in report["input_dlls"].items():
            if isinstance(pin, dict) and is_sha256(pin.get("sha256")):
                path = pin.get("path")
                dlls.setdefault(path if isinstance(path, str) else name, set()).add(pin["sha256"])
        output = report["mod_dll"]
        dlls.setdefault(output["name"], set()).add(output["sha256"])


def assemble(args, reports):
    revision = git("rev-parse", "HEAD")
    diff = receipt_diff(args.changed_file) if revision else None
    unknowns = list(args.unknown)
    wrappers = [record for record, _ in reports]
    receipt = envelope("rimreceipt.collect", "collected", results=wrappers,
                       request=args.request, task_id=args.task_id,
                       git_revision=revision.decode().strip() if revision else None,
                       profile=None, dll_hashes={}, decomp_snapshot=None,
                       evidence_ids=[], changed_files=args.changed_file,
                       diff_hash=sha256(diff) if diff is not None else None,
                       commands=args.command, rwfind_results=[], rwcheck_results=[],
                       rwlog_groups=[], created_at=datetime.now(timezone.utc).isoformat())
    receipt.update(dict.fromkeys(REPORT_SECTIONS.values()))
    ids, profiles, dlls, levels, snapshots = [], set(), {}, set(), set()
    saw_log = False
    for record, operation in reports:
        report = record["report"]
        section = REPORT_SECTIONS.get(operation, REPORT_SECTIONS.get(operation.split(".", 1)[0]))
        if section:
            receipt[section] = record
        if operation.startswith(("rwfind.", "rwcheck.")):
            receipt[f"{operation.split('.', 1)[0]}_results"].append(record)
        if operation.startswith("rwlog."):
            saw_log = True
            receipt["rwlog_groups"].extend(report.get("groups", []))
        log = object_field(report, "log_evidence")
        if isinstance(log.get("groups"), list):
            saw_log = True
            groups = [group for group in log["groups"] if isinstance(group, dict)]
            receipt["rwlog_groups"].extend(groups)
            ids.extend(group["evidence_id"] for group in groups
                       if isinstance(group.get("evidence_id"), str))
        ids.extend(item for item in report.get("evidence", []) if isinstance(item, str))
        nested_run = object_field(report, "rwtest")
        nested_ids = nested_run.get("evidence")
        if isinstance(nested_ids, list):
            ids.extend(item for item in nested_ids if isinstance(item, str))
        unknowns.extend(report.get("unknowns", []))
        if not report.get("ok", report.get("status") not in ("FAIL", "BLOCKED")):
            unknowns.append(f"{operation}: {report['status']}")
        snapshot = report.get("decomp_snapshot")
        if isinstance(snapshot, str):
            snapshots.add(snapshot)
        collect_provenance(report, profiles, dlls)
        levels.update(report_levels(operation, report))
        if operation == "rwbuild":
            try:
                verify_stage(Path(record["file"]).parent, report)
                levels.add("compiled")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                unknowns.append(f"build staging could not be verified: {exc}")

    if len(profiles) == 1:
        receipt["profile"] = dict(zip(("path", "sha256", "game_version"), next(iter(profiles))))
    else:
        unknowns.append("no profile provenance supplied" if not profiles else "reports disagree on profile provenance")
    if len(snapshots) == 1:
        receipt["decomp_snapshot"] = next(iter(snapshots))
    elif snapshots:
        unknowns.append("reports disagree on the decompilation snapshot")
    else:
        unknowns.append("no decompilation snapshot supplied")
    for path, hashes in dlls.items():
        if len(hashes) == 1:
            receipt["dll_hashes"][path] = next(iter(hashes))
        else:
            unknowns.append(f"reports disagree on DLL hash for {path}")
    missing_sections = [key for key in (*REPORT_SECTIONS.values(), "rwfind_results", "rwcheck_results")
                        if not receipt[key]]
    if not saw_log:
        missing_sections.append("rwlog_groups")
    if not any(operation == "save_reload" for _, operation in reports):
        missing_sections.append("standalone save/reload")
    unknowns.extend(f"no report supplied for {key}" for key in missing_sections)
    if diff is None:
        unknowns.append("Git revision or tracked diff could not be read")
    linked = linked_observations(reports)
    levels.update(linked)
    receipt["evidence_ids"] = receipt["evidence"] = list(dict.fromkeys(ids))
    receipt["evidence_levels"] = evidence_levels(*levels)
    receipt["unchecked"] = [key for key, passed in receipt["evidence_levels"].items() if not passed]
    receipt["unknowns"] = list(dict.fromkeys(unknowns))
    receipt["observed"] = [name for name, passed in receipt["evidence_levels"].items() if passed]
    if "game_state_observed" in linked:
        receipt["observed"].append("game_state_observed")
    receipt["assumed"] = list(dict.fromkeys(args.assumed))
    receipt["blocked"] = list(dict.fromkeys([
        *args.blocked,
        *(f"{operation}: {reason}" for record, operation in reports
          if record["report"].get("status") in {"BLOCKED", "profile_missing", "source_missing", "tool_failure"}
          for reason in (record["report"].get("reasons") or record["report"].get("warnings") or ["dependency unavailable"]))
    ]))
    receipt["command_exit_code"] = 0
    return receipt


def destination_for(args):
    if args.output:
        return Path(args.output).expanduser().resolve()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache").expanduser()
    filename = quote(args.task_id, safe="") + ".json"
    for base in (cache, Path.home() / ".cache", Path(tempfile.gettempdir())):
        path = (base / "rimkit" / "receipts" / filename).resolve()
        existing = next(parent for parent in path.parents if parent.is_dir())
        if git("-C", str(existing), "rev-parse", "--show-toplevel") is None:
            return path
    raise ValueError("could not select a default receipt destination outside Git")


def write_receipt(destination, receipt):
    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         prefix=".rimreceipt-", delete=False) as stream:
            pending = Path(stream.name)
            json.dump(receipt, stream, indent=2, allow_nan=False)
            stream.write("\n")
        pending.replace(destination)
    finally:
        if pending:
            pending.unlink(missing_ok=True)


def main():
    operation = "rimreceipt.collect"
    ap = JsonArgumentParser(operation, description=__doc__)
    ap.add_argument("--request", required=True)
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--result", action="append", default=[])
    ap.add_argument("--changed-file", action="append", default=[])
    ap.add_argument("--command", action="append", default=[])
    ap.add_argument("--unknown", action="append", default=[])
    ap.add_argument("--assumed", action="append", default=[])
    ap.add_argument("--blocked", action="append", default=[])
    ap.add_argument("--output")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    try:
        if not args.task_id.strip() or not args.request.strip():
            raise ValueError("request and task ID must be non-empty")
        reports = [read_result(spec) for spec in args.result]
        destination = destination_for(args)
        if any(str(destination) == row["file"] for row, _ in reports):
            raise ValueError("receipt output cannot replace an input report")
        receipt = assemble(args, reports)
    except FileNotFoundError as exc:
        return fail(args, "source_missing", exc)
    except ValueError as exc:
        return fail(args, "invalid_input", exc)
    except OSError as exc:
        return fail(args, "tool_failure", exc)
    try:
        write_receipt(destination, receipt)
    except (OSError, ValueError) as exc:
        return fail(args, "tool_failure", exc)
    if args.json:
        return emit(receipt)
    print(destination)
    return 0


def fail(args, status, exc):
    if args.json:
        return emit(error("rimreceipt.collect", status, str(exc),
                          unknowns=["receipt was not created"]), 2)
    print(f"FAIL {exc}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
