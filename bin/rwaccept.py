#!/usr/bin/env python3
"""Run rwtest and report runtime acceptance evidence for RimWorld 1.6."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree


GAME_VERSION = "1.6"


def save_reload(value):
    try:
        report = json.loads(Path(value).read_text())
        if not isinstance(report, dict):
            raise ValueError("expected a JSON object")
        passed = report.get("save_reload_passed") is True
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


def run_acceptance(args, profile, report):
    cmd = [sys.executable, args.rwtest, args.mod_path, "--json", "--keep",
           "--max", str(args.max), "--idle", str(args.idle)]
    for marker in args.ready:
        cmd.extend(["--ready", marker])
    if args.pickle_feature:
        if not args.pickle_scenario:
            raise ValueError("--pickle-scenario is required with --pickle-feature")
        cmd.extend(["--pickle", args.pickle_feature, "--expect", args.pickle_scenario])
    env = {**os.environ, "RIMWORLD_MODSCONFIG": str(profile)}
    completed = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=args.max + 30)
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    rwtest = json.loads(lines[-1]) if lines else {}
    if not isinstance(rwtest, dict):
        raise ValueError("invalid rwtest report")
    report["rwtest"] = rwtest or None
    if rwtest.get("status") in {"profile_missing", "tool_failure"}:
        report["reasons"].append((rwtest.get("warnings") or ["rwtest setup failed"])[0])
        return

    run = (rwtest.get("results") or [{}])[0]
    log_text = ""
    if artifact := run.get("artifact_path"):
        report["artifacts"] = [artifact]
        log_path = Path(artifact) / "Player.log"
        if log_path.is_file():
            raw = log_path.read_bytes()
            report["log_hash"] = hashlib.sha256(raw).hexdigest()
            log_text = raw.decode("utf-8", errors="replace")
    report["readiness"] = bool(args.ready) and all(marker in log_text for marker in args.ready)
    report["map_loaded"] = bool(args.map_marker) and all(marker in log_text for marker in args.map_marker)
    report["log_evidence"] = bool(log_text)
    report["error_groups_clear"] = run.get("no_log_errors") is True
    report["load_tested"] = (run.get("load_tested") is True and report["readiness"]
                             and report["log_evidence"] and report["error_groups_clear"])
    report["pickle"]["passed"] = (bool(args.pickle_feature) and run.get("scenario_passed") is True
                                  and rwtest.get("status") == "found")
    report["runtime_tested"] = completed.returncode == 0 and report["pickle"]["passed"]

    failures = report["reasons"]
    if completed.returncode != 0:
        failures.append("rwtest did not pass")
    if not report["readiness"]:
        failures.append("readiness marker missing")
    if args.map_marker and not report["map_loaded"]:
        failures.append("map marker missing")
    if not report["log_evidence"]:
        failures.append("log evidence missing")
    if not report["error_groups_clear"]:
        failures.append("log error groups are present or unverified")
    if args.pickle_feature and not report["pickle"]["passed"]:
        failures.append("named Pickle scenario did not pass")
    if args.save_reload_report:
        passed, reason = save_reload(args.save_reload_report)
        report["save_reload"]["passed"] = report["save_reload_tested"] = passed
        if reason:
            failures.append(reason)
            failures.append("save/reload assertion failed")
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
    ap.add_argument("--rwtest", default=str(Path(__file__).with_name("rwtest")))
    ap.add_argument("--max", type=int, default=240)
    ap.add_argument("--idle", type=int, default=25)
    ap.add_argument("--output")
    args = ap.parse_args()
    if args.version != GAME_VERSION:
        print(f"FAIL unsupported RimWorld version: {args.version}", file=sys.stderr)
        return 1

    profile = Path(args.profile).expanduser().resolve()
    report = {
        "schema": 1, "operation": "rwaccept.run", "status": "BLOCKED",
        "profile": str(profile), "version": GAME_VERSION, "game_version": None,
        "mod_path": str(Path(args.mod_path).resolve()), "readiness": False,
        "map_loaded": False, "log_evidence": False, "error_groups_clear": False,
        "load_tested": False, "runtime_tested": False, "save_reload_tested": False,
        "profile_hash": None, "log_hash": None,
        "pickle": {"requested": bool(args.pickle_feature), "passed": False},
        "save_reload": {"requested": bool(args.save_reload_report), "passed": False},
        "rwtest": None, "reasons": [], "artifacts": [],
    }
    steamapps = Path(os.environ.get(
        "RIMWORLD_STEAMAPPS",
        Path.home() / ".local/share/Steam/steamapps",
    )).expanduser()
    game = steamapps / "common/RimWorld/RimWorldLinux"
    try:
        if check_inputs(profile, game, report):
            run_acceptance(args, profile, report)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["status"] = "BLOCKED"
        report["reasons"].append(str(exc))
    report["unknowns"] = [key for key in ("load_tested", "map_loaded", "runtime_tested", "save_reload_tested")
                          if not report[key]]
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text)
    print(text, end="")
    return 0 if report["status"] == "PASS" else (2 if report["status"] == "BLOCKED" else 1)


if __name__ == "__main__":
    sys.exit(main())
