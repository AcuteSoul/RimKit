#!/usr/bin/env python3
"""Run rwtest and report runtime acceptance evidence for RimWorld 1.6."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree


GAME_VERSION = "1.6"


def save_reload(value):
    try:
        report = json.loads(Path(value).expanduser().read_text())
        if (not isinstance(report, dict) or type(report.get("schema")) is not int
                or report["schema"] != 1 or type(report.get("save_reload_passed")) is not bool
                or not isinstance(report.get("save_name"), str) or not report["save_name"].strip()
                or not isinstance(report.get("assertions"), list)):
            raise ValueError("invalid save/reload report")
        passed = report["save_reload_passed"]
        return passed, None if passed else "save/reload assertion did not pass"
    except (OSError, ValueError):
        return False, "save/reload report missing or invalid"


def installed_version(game):
    version_file = game.parent / "Version.txt"
    value = version_file.read_text(errors="replace").strip()
    parts = value.split()
    if not parts or not re.fullmatch(r"\d+\.\d+(?:\.\d+)*", parts[0]):
        raise ValueError(f"invalid RimWorld Version.txt: {version_file}")
    return ".".join(parts[0].split(".")[:2]), value


def check_inputs(profile, game, report):
    if not profile.is_file():
        report["reasons"].append("profile is missing")
    if not game.is_file():
        report["reasons"].append("RimWorld runtime is missing")
    if report["reasons"]:
        return False

    game_version, game_version_text = installed_version(game)
    report["game_version"] = game_version_text
    if game_version != GAME_VERSION:
        report["reasons"].append(
            f"runtime version {game_version_text!r} does not match required {GAME_VERSION}")
    try:
        raw = profile.read_bytes()
        report["profile_hash"] = hashlib.sha256(raw).hexdigest()
        configured = ElementTree.fromstring(raw).findtext("version", "")
        if not configured.startswith(GAME_VERSION + ".") and configured != GAME_VERSION:
            report["reasons"].append(
                f"profile version {configured!r} does not match required {GAME_VERSION}")
    except (OSError, ElementTree.ParseError):
        report["reasons"].append("profile is missing or malformed")
    return not report["reasons"]


def check_provenance(mod_path, manifest_path, report):
    from rwstage import read_build_manifest, sha256

    manifest, report["build_manifest_hash"] = read_build_manifest(manifest_path)
    expected = manifest["mod_dll"]
    report["expected_mod_dll_hash"] = expected["sha256"]
    # rwstage publishes one DLL under 1.6. Also support mods with a standard
    # Common or root Assemblies folder, while rejecting ambiguous candidates.
    root = Path(mod_path)
    candidates = [folder / "Assemblies" / expected["name"]
                  for folder in (root / GAME_VERSION, root / "Common", root)]
    found = [dll for dll in candidates if dll.exists() or dll.is_symlink()]
    if len(found) != 1 or not found[0].is_file() or found[0].resolve() != found[0]:
        raise ValueError("expected exactly one regular manifest DLL in the mod directory")
    report["mod_dll_in_mod_directory_hash"] = sha256(found[0])
    report["mod_dll_hash_match"] = report["mod_dll_in_mod_directory_hash"] == expected["sha256"]
    if not report["mod_dll_hash_match"]:
        raise ValueError("mod DLL SHA-256 differs from build manifest")


def collect_log(run, report):
    artifact = run.get("artifact_path")
    if not artifact:
        return ""
    directory = Path(artifact).resolve()
    report["artifacts"].append(str(directory))
    player_log = directory / "Player.log"
    evidence = {
        "artifact_path": str(directory), "player_log_path": str(player_log), "log_path": None,
        "log_hash": None, "groups": None, "parser_result": {"verified": False},
    }
    report["log_evidence"] = evidence
    try:
        raw = player_log.read_bytes()
        # A runtime helper can append shutdown diagnostics after rwtest exits.
        # Parse and retain the same snapshot used for the acceptance hash.
        with tempfile.NamedTemporaryFile(dir=directory, prefix="rwaccept-", suffix=".log",
                                         delete=False) as snapshot:
            snapshot.write(raw)
        path = Path(snapshot.name)
        evidence["log_path"] = str(path)
        evidence["log_hash"] = report["log_hash"] = hashlib.sha256(raw).hexdigest()
        parsed = subprocess.run([sys.executable, Path(__file__).with_name("rwlog"), path, "--json"],
                                capture_output=True, text=True, timeout=30)
        evidence["parser_result"]["returncode"] = parsed.returncode
        payload = json.loads(parsed.stdout)
        if (not isinstance(payload, dict) or payload.get("operation") != "rwlog.summary"
                or not isinstance(payload.get("groups"), list)):
            raise ValueError("invalid rwlog output")
        groups = evidence["groups"] = payload["groups"]
        keys = ("status", "parser_version", "input_sha256", "incomplete", "changed_during_read")
        evidence["parser_result"].update({key: payload.get(key) for key in keys})
        verified = (parsed.returncode == 0 and payload["status"] == ("found" if groups else "clean")
                    and payload["changed_during_read"] is False
                    and payload["input_sha256"] == evidence["log_hash"] == run.get("log_hash"))
        evidence["parser_result"]["verified"] = verified
        report["error_groups_clear"] = verified and not groups and run.get("no_log_errors") is True
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        evidence["parser_result"]["error"] = str(exc)
    return raw.decode("utf-8", errors="replace") if evidence["log_hash"] else ""


def run_acceptance(args, profile, report):
    cmd = [sys.executable, args.rwtest, report["mod_path"], "--json", "--keep",
           "--max", str(args.max), "--idle", str(args.idle)]
    for marker in args.ready:
        cmd.extend(["--ready", marker])
    if args.pickle_feature:
        cmd.extend(["--pickle", args.pickle_feature, "--expect", args.pickle_scenario])
    env = {**os.environ, "RIMWORLD_MODSCONFIG": str(profile)}
    completed = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=args.max + 30)
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    try:
        rwtest = json.loads(lines[-1]) if lines else None
    except ValueError:
        rwtest = None
    if not isinstance(rwtest, dict) or rwtest.get("operation") != "rwtest.run":
        report["status"] = "FAIL"
        report["reasons"].append("invalid or missing rwtest report")
        return
    report["rwtest"] = rwtest or None
    if rwtest.get("status") in {"profile_missing", "tool_failure"}:
        report["reasons"].append((rwtest.get("warnings") or ["rwtest setup failed"])[0])
        return

    results = rwtest.get("results")
    if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
        report["status"] = "FAIL"
        report["reasons"].append("rwtest did not return one runtime result")
        return
    run = results[0]
    log_text = collect_log(run, report)
    report["readiness"] = bool(args.ready) and all(marker in log_text for marker in args.ready)
    if args.map_marker:
        report["map_loaded"] = all(marker in log_text for marker in args.map_marker)
    rwtest_passed = completed.returncode == 0 and rwtest.get("status") == "found"
    report["pickle"]["passed"] = (bool(args.pickle_scenario) and run.get("scenario_passed") is True
                                  and rwtest_passed)
    report["runtime_tested"] = report["pickle"]["passed"]
    report["load_tested"] = (rwtest_passed and report["readiness"] and report["error_groups_clear"]
                             and (run.get("load_tested") is True or report["runtime_tested"]))

    failures = report["reasons"]
    if not rwtest_passed:
        failures.append("rwtest did not pass")
    if not report["readiness"]:
        failures.append("readiness marker missing")
    if args.map_marker and not report["map_loaded"]:
        failures.append("map marker missing")
    if not report["log_hash"]:
        failures.append("log evidence missing")
    if not report["error_groups_clear"]:
        failures.append("log error groups are present or unverified")
    if not report["load_tested"]:
        failures.append("mod load evidence not established")
    if args.pickle_feature and not report["pickle"]["passed"]:
        failures.append("named Pickle scenario did not pass")
    if report["save_reload"]["requested"] and not report["save_reload_tested"]:
        failures.append("required save/reload evidence did not pass")
    report["status"] = "FAIL" if failures else "PASS"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mod_path")
    ap.add_argument("--profile", required=True, help="path to ModsConfig.xml")
    ap.add_argument("--version", required=True, help=f"RimWorld version (only {GAME_VERSION})")
    ap.add_argument("--ready", action="append", default=[])
    ap.add_argument("--map-marker", action="append", default=[])
    ap.add_argument("--pickle-feature")
    ap.add_argument("--pickle-scenario")
    ap.add_argument("--save-reload-report")
    ap.add_argument("--require-save-reload", action="store_true",
                    help="require a passing external save/reload report")
    ap.add_argument("--build-manifest", type=Path, help="rwbuild.py staging manifest")
    ap.add_argument("--rwtest", default=str(Path(__file__).with_name("rwtest")))
    ap.add_argument("--max", type=int, default=240)
    ap.add_argument("--idle", type=int, default=25)
    ap.add_argument("--output")
    args = ap.parse_args()
    if args.version != GAME_VERSION:
        print(f"FAIL unsupported RimWorld version: {args.version}", file=sys.stderr)
        return 1

    profile = Path(args.profile).expanduser().resolve()
    manifest_path = args.build_manifest.expanduser().absolute() if args.build_manifest else None
    pickle_requested = args.pickle_feature is not None or args.pickle_scenario is not None
    save_reload_requested = args.require_save_reload or args.save_reload_report is not None
    report = {
        "schema": 1, "operation": "rwaccept.run", "status": "BLOCKED",
        "profile": str(profile), "version": GAME_VERSION, "game_version": None,
        "mod_path": str(Path(args.mod_path).expanduser().resolve()), "readiness": False,
        "map_loaded": None, "log_evidence": None, "error_groups_clear": False,
        "load_tested": False, "runtime_tested": False, "save_reload_tested": False,
        "profile_hash": None, "log_hash": None,
        "build_manifest": str(manifest_path) if manifest_path else None,
        "build_manifest_hash": None, "expected_mod_dll_hash": None,
        "mod_dll_in_mod_directory_hash": None, "mod_dll_hash_match": None,
        "pickle": {"requested": pickle_requested,
                   "feature": args.pickle_feature, "scenario": args.pickle_scenario, "passed": False},
        "save_reload": {"requested": save_reload_requested,
                        "report": args.save_reload_report, "passed": False},
        "rwtest": None, "reasons": [], "artifacts": [], "unknowns": [],
    }
    steamapps = Path(os.environ.get(
        "RIMWORLD_STEAMAPPS",
        Path.home() / ".local/share/Steam/steamapps",
    )).expanduser()
    game = steamapps / "common/RimWorld/RimWorldLinux"
    if not manifest_path:
        report["unknowns"].append("build manifest was not supplied; loaded DLL provenance unchecked")
    try:
        if check_inputs(profile, game, report):
            if manifest_path:
                check_provenance(report["mod_path"], manifest_path, report)
            if args.save_reload_report:
                passed, reason = save_reload(args.save_reload_report)
                report["save_reload"]["passed"] = report["save_reload_tested"] = passed
                if reason:
                    report["unknowns"].append(reason)
            if pickle_requested and not all(value and value.strip()
                                            for value in (args.pickle_feature, args.pickle_scenario)):
                report["status"] = "FAIL"
                report["reasons"].append("--pickle-feature and --pickle-scenario require non-empty values together")
            elif any(not marker.strip() for marker in (*args.ready, *args.map_marker)):
                report["status"] = "FAIL"
                report["reasons"].append("readiness and map markers must be non-empty")
            else:
                run_acceptance(args, profile, report)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["status"] = "BLOCKED"
        report["reasons"].append(str(exc))
    report["unknowns"].extend(key for key in ("load_tested", "runtime_tested", "save_reload_tested")
                              if not report[key])
    if report["map_loaded"] is None:
        report["unknowns"].append("map_loaded")
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text)
    print(text, end="")
    return 0 if report["status"] == "PASS" else (2 if report["status"] == "BLOCKED" else 1)


if __name__ == "__main__":
    sys.exit(main())
