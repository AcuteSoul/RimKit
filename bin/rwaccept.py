#!/usr/bin/env python3
"""Run rwtest and produce a strict, structured runtime acceptance report."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save_reload(value):
    if not value:
        return False, "save/reload report was not supplied"
    try:
        report = json.loads(Path(value).read_text())
        passed = report.get("save_reload_passed") is True
        return passed, None if passed else "save/reload assertion did not pass"
    except (OSError, ValueError, TypeError):
        return False, "save/reload report missing or invalid"


def installed_version(game):
    version_file = game.parent / "Version.txt"
    value = version_file.read_text(errors="replace").strip()
    parts = value.split()
    if not parts or len(parts[0].split(".")) < 2:
        raise ValueError(f"invalid RimWorld Version.txt: {version_file}")
    return ".".join(parts[0].split(".")[:2]), value


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mod_path")
    ap.add_argument("--profile", required=True, help="ModsConfig.xml or profile path")
    ap.add_argument("--version", required=True, choices=("1.6", "1.7"))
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
    report = {
        "schema": 1, "operation": "rwaccept.run", "status": "BLOCKED",
        "profile": str(Path(args.profile).resolve()), "version": args.version,
        "game_version": None,
        "mod_path": str(Path(args.mod_path).resolve()), "readiness": False,
        "map_loaded": False, "log_evidence": False, "error_groups_clear": False,
        "pickle": {"requested": bool(args.pickle_feature), "passed": False},
        "save_reload": {"requested": bool(args.save_reload_report), "passed": False},
        "rwtest": None, "reasons": [], "artifacts": [],
    }
    profile = Path(args.profile).expanduser().resolve()
    steamapps = Path(os.environ.get(
        "RIMWORLD_STEAMAPPS",
        Path.home() / ".local/share/Steam/steamapps",
    )).expanduser()
    game = steamapps / "common/RimWorld/RimWorldLinux"
    if not profile.is_file():
        report["reasons"].append("profile is missing")
    if not game.is_file():
        report["reasons"].append("RimWorld runtime is missing")
    try:
        if report["reasons"]:
            report["status"] = "BLOCKED"
        else:
            game_version, game_version_text = installed_version(game)
            report["game_version"] = game_version_text
            if game_version != args.version:
                report["reasons"].append(
                    f"runtime version {game_version_text!r} does not match requested {args.version}")
            try:
                configured = ElementTree.parse(profile).findtext("version", "")
                if not configured.startswith(args.version + ".") and configured != args.version:
                    report["reasons"].append(
                        f"profile version {configured!r} does not match requested {args.version}")
            except (OSError, ElementTree.ParseError):
                report["reasons"].append("profile is missing or malformed")
            if report["reasons"]:
                report["status"] = "BLOCKED"
                text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
                if args.output:
                    Path(args.output).write_text(text)
                print(text, end="")
                return 2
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
            report["rwtest"] = json.loads(lines[-1]) if lines else None
            if (report["rwtest"] or {}).get("status") in {"profile_missing", "tool_failure"}:
                report["status"] = "BLOCKED"
                report["reasons"].append((report["rwtest"] or {}).get("warnings", ["rwtest setup failed"])[0])
                text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
                if args.output:
                    Path(args.output).write_text(text)
                print(text, end="")
                return 2
            run = ((report["rwtest"] or {}).get("results") or [{}])[0]
            report["artifacts"] = [run["artifact_path"]] if run.get("artifact_path") else []
            log_path = Path(run["artifact_path"]) / "Player.log" if run.get("artifact_path") else None
            log_text = log_path.read_text(errors="replace") if log_path and log_path.is_file() else ""
            report["readiness"] = bool(args.ready) and all(marker in log_text for marker in args.ready)
            report["map_loaded"] = bool(args.map_marker) and all(marker in log_text for marker in args.map_marker)
            report["log_evidence"] = bool(log_path and log_path.is_file() and log_text)
            report["error_groups_clear"] = run.get("no_log_errors") is True
            report["pickle"]["passed"] = (args.pickle_feature is not None and
                                           run.get("scenario_passed") is True and
                                           (report["rwtest"] or {}).get("status") == "found")
            report["save_reload"]["passed"], reason = save_reload(args.save_reload_report)
            if reason:
                report["reasons"].append(reason)
            if completed.returncode != 0:
                report["reasons"].append("rwtest did not pass")
            if not report["readiness"]:
                report["reasons"].append("readiness marker missing")
            if args.map_marker and not report["map_loaded"]:
                report["reasons"].append("map marker missing")
            if not report["log_evidence"]:
                report["reasons"].append("log evidence missing")
            if not report["error_groups_clear"]:
                report["reasons"].append("log error groups are present or unverified")
            if args.pickle_feature and not report["pickle"]["passed"]:
                report["reasons"].append("named Pickle scenario did not pass")
            if args.save_reload_report and not report["save_reload"]["passed"]:
                report["reasons"].append("save/reload assertion failed")
            required = [report["readiness"], report["log_evidence"],
                        report["error_groups_clear"]]
            if args.map_marker:
                required.append(report["map_loaded"])
            if args.pickle_feature:
                required.append(report["pickle"]["passed"])
            if args.save_reload_report:
                required.append(report["save_reload"]["passed"])
            report["status"] = "PASS" if completed.returncode == 0 and all(required) else "FAIL"
    except (OSError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        report["status"] = "BLOCKED"
        report["reasons"].append(str(exc))
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text)
    print(text, end="")
    return 0 if report["status"] == "PASS" else (2 if report["status"] == "BLOCKED" else 1)


if __name__ == "__main__":
    sys.exit(main())
