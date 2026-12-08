"""Run rimkit test and report runtime acceptance evidence for RimWorld 1.6."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from rimkit import env as rwenv
from xml.etree import ElementTree

from lxml import etree


from rimkit.report import file_hash, is_sha256, sha256, validate_envelope
from rimkit.modprofile import Mod, package_ids


GAME_VERSION = "1.6"
GAME_RELEASE = re.compile(r"\d+\.\d+\.\d+(?: rev\d+)?")
LOG_INFO = re.compile(r"^<color=[^>]+>\[[^\]]+\] \[INFO\] \[(?:Vanilla|Mod\.[a-z0-9_.-]+)\](?: \[[^\]]+\])* </color>")
LOG_MOD_SUFFIX = re.compile(r" \{mod_id=[a-z0-9_.-]+\}$")


def strict_json(raw):
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"invalid JSON constant {value}")

    return json.loads(raw, object_pairs_hook=object_pairs, parse_constant=invalid_constant)


def installed_version(game):
    if not game.is_file():
        raise ValueError(f"RimWorld runtime is missing: {game}")
    version_file = next((folder / "Version.txt" for folder in list(game.parents)[:4]
                         if (folder / "Version.txt").is_file()), game.parent / "Version.txt")
    value = version_file.read_text(encoding="utf-8").strip()
    if not GAME_RELEASE.fullmatch(value):
        raise ValueError(f"invalid RimWorld Version.txt: {version_file}")
    return ".".join(value.split()[0].split(".")[:2]), value


def log_values(log, marker):
    prefix = marker + " "
    for line in log.splitlines():
        line, decorated = LOG_INFO.subn("", line)
        if decorated:
            line = LOG_MOD_SUFFIX.sub("", line)
        if line.startswith(prefix):
            yield line[len(prefix):]


def log_game_version(log):
    versions = {value for value in log_values(log, "RimWorld") if GAME_RELEASE.fullmatch(value)}
    return versions.pop() if len(versions) == 1 else None


def pickle_verdict(path, expected):
    try:
        raw = path.read_bytes()
        report = strict_json(raw)
        scenarios = report["scenarios"]
        if not isinstance(scenarios, list) or not all(
                isinstance(scenario, dict) and isinstance(scenario.get("name"), str)
                and isinstance(scenario.get("outcome"), str) for scenario in scenarios):
            raise ValueError("invalid Pickle scenarios")
        outcomes = [scenario["outcome"] for scenario in scenarios if scenario["name"] == expected]
        evidence = {
            "expected_scenario": expected,
            "matched_scenario": expected if len(outcomes) == 1 else None,
            "outcome": outcomes[0] if len(outcomes) == 1 else None,
            "exit_reason": report["exitReason"],
            "failed": report["failed"],
            "matches": len(outcomes),
            "path": str(path),
            "sha256": sha256(raw),
        }
        if report["exitReason"] == "passed" and type(report["failed"]) is int and report["failed"] == 0:
            if outcomes == ["Passed"]:
                return None, evidence
    except (OSError, ValueError, KeyError, TypeError):
        return "Pickle report missing or invalid", None
    return f"Pickle did not pass expected scenario {expected!r}", evidence


def succeeded_pickle(directory, run, scenario):
    if (run.get("stop_reason") != "exit" or type(run.get("process_exit_code")) is not int
            or run["process_exit_code"] != 0):
        return None
    failure, evidence = pickle_verdict(directory / "pickle/summary.json", scenario)
    return evidence if not failure and evidence == run.get("pickle") else None


def observed_identity(obj, run):
    return (isinstance(obj, dict) and type(obj.get("schema")) is int and obj["schema"] == 1
            and obj.get("run_id") == run["run_id"]
            and type(obj.get("process_id")) is int and obj["process_id"] == run["process_id"])


def save_reload_shape(report):
    if not isinstance(report, dict):
        return False
    name = report.get("save_name")
    assertions = report.get("assertions")
    return (type(report.get("schema")) is int and report["schema"] == 1
            and type(report.get("save_reload_passed")) is bool
            and isinstance(name, str) and bool(name.strip()) and not re.search(r"[/\\\x00]", name)
            and isinstance(assertions, list) and bool(assertions)
            and all(isinstance(item, dict) and all(
                isinstance(item.get(key), str) and item[key].strip()
                for key in ("name", "expected", "observed")) for item in assertions)
            and len({item["name"] for item in assertions}) == len(assertions))


def verify_save_reload(path, directory, run, scenario, log):
    raw = path.read_bytes()
    obj = strict_json(raw)
    if not save_reload_shape(obj):
        raise ValueError("save/reload report missing or invalid")
    if (not observed_identity(obj, run) or obj.get("scenario") != scenario
            or not obj["save_reload_passed"]
            or any(item["expected"] != item["observed"] for item in obj["assertions"])):
        raise ValueError("save/reload assertions or run identity did not match")
    logged = list(log_values(log, "RIMKIT_SAVE_RELOAD"))
    if logged != [raw.decode("utf-8").strip()]:
        raise ValueError("save/reload report does not match the retained run log")
    save = directory / "Saves" / (obj["save_name"] + ".rws")
    digest = obj.get("save_sha256")
    if (not is_sha256(digest) or save.resolve() != save or not save.is_file()
            or file_hash(save) != digest):
        raise ValueError("save/reload file is missing or does not match the game observation")
    return {"path": str(path), "sha256": sha256(raw), "run_id": run["run_id"],
            "save_path": str(save), "save_sha256": digest}


def collect_probe(log, run, errors):
    probe = {"observations": [], "errors": errors, "unknowns": []}
    try:
        for encoded in log_values(log, "RIMKIT_PROBE"):
            row = strict_json(encoded)
            if not observed_identity(row, run):
                raise ValueError("invalid probe schema or duplicate/stale run identity")
            sequence = len(probe["observations"]) + 1
            if type(row.get("sequence")) is not int or row["sequence"] != sequence or sequence > 2:
                raise ValueError("duplicate or out-of-order probe observation")
            if row.get("game_version") != run["game_version"]:
                raise ValueError("probe game version differs from the observed process")
            mods = row.get("active_mods")
            if (not isinstance(mods, list) or not mods
                    or any(not isinstance(mod, str) or not mod.strip() for mod in mods)
                    or list(package_ids(mods)) != run["load_order"] or len(set(package_ids(mods))) != len(mods)):
                raise ValueError("probe runtime mod order differs from the isolated profile")
            ticks = row.get("ticks_game")
            if (type(row.get("map_loaded")) is not bool or "ticks_game" not in row
                    or (ticks is not None and (type(ticks) is not int or ticks < 0))
                    or type(row.get("ready")) is not bool):
                raise ValueError("invalid probe map, tick or readiness")
            target = row.get("target")
            if target is not None and (not isinstance(target, dict)
                    or any(not isinstance(target.get(key), str) or not target[key].strip()
                           for key in ("def_name", "field"))
                    or (target.get("value") is not None and type(target["value"]) is not int)):
                raise ValueError("invalid probe Def target")
            if target is not None and target.get("value") is None:
                target["value"] = None
                probe["unknowns"].append(f"observation {sequence}: Def value unavailable")
            probe["observations"].append(row)
        if len(probe["observations"]) != 2:
            raise ValueError("incomplete probe observations")
        before, after = probe["observations"]
        if not all(row["ready"] and row["map_loaded"] for row in (before, after)):
            raise ValueError("probe did not observe readiness and a loaded map")
        if before["ticks_game"] is None or after["ticks_game"] is None or before["ticks_game"] >= after["ticks_game"]:
            raise ValueError("probe ticks did not advance")
        if before.get("target") != after.get("target"):
            raise ValueError("probe Def target was inconsistent between observations")
        if errors != []:
            raise ValueError("probe log contained runtime errors or could not be verified")
    except (ValueError, KeyError, TypeError) as exc:
        probe["problem"] = str(exc)
    return probe


def check_inputs(profile, game, report):
    if not profile.is_file():
        report["reasons"].append("profile is missing")
    if not game.is_file():
        report["reasons"].append("RimWorld runtime is missing")
    if report["reasons"]:
        return False

    game_version, game_version_text = installed_version(game)
    report["installed_game_version"] = game_version_text
    if game_version != GAME_VERSION:
        report["reasons"].append(
            f"runtime version {game_version_text!r} does not match required {GAME_VERSION}")
    try:
        raw = profile.read_bytes()
        report["profile_hash"] = sha256(raw)
        configured = ElementTree.fromstring(raw).findtext("version", "")
        if not configured.startswith(GAME_VERSION + ".") and configured != GAME_VERSION:
            report["reasons"].append(
                f"profile version {configured!r} does not match required {GAME_VERSION}")
    except (OSError, ElementTree.ParseError):
        report["reasons"].append("profile is missing or malformed")
    return not report["reasons"]


def check_provenance(mod_path, manifest_path, report):
    from rimkit.stage import read_build_manifest

    manifest, report["build_manifest_hash"] = read_build_manifest(manifest_path)
    expected = manifest["mod_dll"]
    report["expected_mod_dll_hash"] = expected["sha256"]
    root = Path(mod_path)
    found = [dll for dll in root.rglob(expected["name"])
             if dll.parent.name == "Assemblies" and (dll.is_file() or dll.is_symlink())]
    if len(found) != 1 or not found[0].is_file() or found[0].resolve() != found[0]:
        raise ValueError("expected exactly one regular manifest DLL in the mod directory")
    report["mod_dll_path"] = str(found[0])
    report["mod_dll_in_mod_directory_hash"] = file_hash(found[0])
    report["mod_dll_hash_match"] = report["mod_dll_in_mod_directory_hash"] == expected["sha256"]
    if not report["mod_dll_hash_match"]:
        raise ValueError("mod DLL SHA-256 differs from build manifest")


def verify_log(path, expected_hash):
    parsed = subprocess.run([sys.executable, (Path(__file__).resolve().parents[2] / "bin" / "rwlog"), path, "--json"],
                            capture_output=True, text=True, timeout=15)
    payload = validate_envelope(strict_json(parsed.stdout))
    if payload.get("operation") != "rwlog.summary" or not isinstance(payload.get("groups"), list):
        raise ValueError("invalid rimkit log output")
    groups = payload["groups"]
    keys = ("status", "parser_version", "input_sha256", "incomplete", "changed_during_read",
            "snapshot_id", "unknowns")
    evidence = {key: payload.get(key) for key in keys}
    evidence["returncode"] = parsed.returncode
    evidence["verified"] = (
        parsed.returncode == 0 and payload["status"] == ("found" if groups else "clean")
        and payload["changed_during_read"] is False and payload["incomplete"] is False
        and payload["input_sha256"] == expected_hash and file_hash(path) == expected_hash)
    return groups, evidence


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
        path = directory / "Player.snapshot.log"
        if run.get("log_path") == str(path) and path.resolve() == path:
            raw = path.read_bytes()
        else:
            # Retain this legacy run's log for diagnostics. Acceptance requires
            # the original rimkit test snapshot for passing runtime provenance.
            raw = player_log.read_bytes()
            with tempfile.NamedTemporaryFile(dir=directory, prefix="rwaccept-", suffix=".log",
                                             delete=False) as snapshot:
                snapshot.write(raw)
            path = Path(snapshot.name)
        evidence["log_path"] = str(path)
        evidence["log_hash"] = report["log_hash"] = sha256(raw)
        groups, parser = verify_log(path, run.get("log_hash"))
        evidence["groups"] = groups
        evidence["parser_result"] = parser
        report["error_groups_clear"] = parser["verified"] and not groups and run.get("no_log_errors") is True
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        evidence["parser_result"]["error"] = str(exc)
    return raw.decode("utf-8", errors="replace") if evidence["log_hash"] else ""


def isolated_mod_order(raw):
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ValueError("isolated profile is malformed") from exc
    ids = [node.text for node in root.findall("./activeMods/li")]
    order = list(package_ids(ids))
    if root.tag != "ModsConfigData" or not order or len(order) != len(ids):
        raise ValueError("isolated profile has invalid or duplicate active mod IDs")
    return order


def isolated_profile(directory, run):
    path = directory / "Config/ModsConfig.xml"
    raw = path.read_bytes()
    profile = run["provenance"]["isolated_profile"]
    if str(path) != profile["path"] or sha256(raw) != profile["sha256"]:
        raise ValueError("isolated profile does not match recorded bytes")
    if isolated_mod_order(raw) != run["load_order"]:
        raise ValueError("isolated profile does not match recorded mod order")


def invoke_rwtest(cmd, env, timeout):
    with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            proc.terminate()
            try:
                proc.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
            raise
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def run_acceptance(args, profile, report):
    run_id = uuid4().hex
    cmd = [sys.executable, args.rwtest, report["mod_path"], "--json", "--keep",
           "--profile", str(profile), "--version", GAME_VERSION,
           "--max", str(args.max), "--idle", str(args.idle)]
    if args.window:
        cmd.append("--window")
    if args.extra:
        cmd.extend(["--with", args.extra])
    for marker in args.ready:
        cmd.extend(["--ready", marker])
    if args.pickle_feature:
        cmd.extend(["--pickle", args.pickle_feature, "--expect", args.pickle_scenario])
    env = {**os.environ, "RIMKIT_RUN_ID": run_id}
    completed = invoke_rwtest(cmd, env, args.max + 35)
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    try:
        rwtest = strict_json(lines[-1]) if lines else None
    except ValueError:
        rwtest = None
    if not isinstance(rwtest, dict) or rwtest.get("operation") != "rwtest.run":
        report["status"] = "FAIL"
        report["reasons"].append("invalid or missing rimkit test report")
        return
    report["rwtest"] = rwtest
    blocked = rwtest.get("status") in {"profile_missing", "tool_failure"}
    failures = report["reasons"]
    results = rwtest.get("results")
    if blocked:
        failures.append((rwtest.get("warnings") or ["rimkit test setup failed"])[0])
        if not results:
            return
    if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
        report["status"] = "FAIL"
        failures.append("rimkit test did not return one runtime result")
        return
    run = results[0]
    log_text = collect_log(run, report)
    report["run_id"] = run.get("run_id")
    report["game_version"] = log_game_version(log_text)
    report["readiness"] = bool(args.ready) and all(marker in log_text for marker in args.ready)
    if args.map_marker:
        report["map_marker_observed"] = all(marker in log_text for marker in args.map_marker)
    directory = Path(run.get("artifact_path") or ".").resolve()
    identity_ok = False
    try:
        validate_envelope(rwtest)
        if (directory.name != "run-" + run_id or run.get("run_id") != run_id
                or run.get("process_started") is not True or type(run.get("process_id")) is not int
                or run["process_id"] <= 0 or run.get("profile_hash") != report["profile_hash"]
                or run.get("log_path") != str(directory / "Player.snapshot.log")
                or (directory / "Player.snapshot.log").resolve() != directory / "Player.snapshot.log"
                or file_hash(profile) != report["profile_hash"]):
            raise ValueError("run identity, process or input profile did not match")
        isolated_profile(directory, run)
        if report.get("mod_dll_path"):
            dll = Path(report["mod_dll_path"])
            mod = Mod.read(Path(report["mod_path"]))
            selected = mod.files("Assemblies", dll.name, report["installed_game_version"].split()[0],
                                 set(run["load_order"]))
            if [path.resolve() for path in selected] != [dll]:
                raise ValueError("manifest DLL is outside the isolated runtime load folders")
        identity_ok = True
    except (OSError, ValueError, KeyError, TypeError, ElementTree.ParseError, etree.XMLSyntaxError) as exc:
        failures.append(f"invalid runtime provenance: {exc}")
    if (report["game_version"] is None or report["game_version"] != run.get("game_version")
            or report["game_version"].split()[0] != report["installed_game_version"].split()[0]):
        failures.append("observed game version did not match the installed release")
    rwtest_passed = (identity_ok and completed.returncode == 0 and rwtest.get("status") == "found"
                     and rwtest.get("command_exit_code") == 0 and rwtest.get("ok") is True
                     and report["game_version"] is not None and not failures)
    if args.pickle_scenario and identity_ok:
        report["pickle"]["evidence"] = succeeded_pickle(directory, run, args.pickle_scenario)
    report["pickle"]["passed"] = bool(rwtest_passed and report["pickle"].get("evidence")
                                      and report["error_groups_clear"] and report["readiness"])
    report["runtime_tested"] = report["pickle"]["passed"]
    report["load_tested"] = (rwtest_passed and report["readiness"] and report["error_groups_clear"]
                             and ((run.get("stop_reason") == "idle" and run.get("startup_idle") is True)
                                  or report["runtime_tested"]))
    if args.probe and identity_ok:
        log_evidence = report["log_evidence"] or {}
        errors = log_evidence.get("groups") if log_evidence.get("parser_result", {}).get("verified") else None
        report["probe"] = collect_probe(log_text, run, errors)
        observations = report["probe"]["observations"]
        if observations:
            report["map_loaded"] = observations[-1]["map_loaded"]
        report["game_state_observed"] = "problem" not in report["probe"] and report["runtime_tested"]
        report["unknowns"].extend(report["probe"]["unknowns"])
    if args.save_reload_report and report["runtime_tested"]:
        try:
            path = Path(args.save_reload_report).expanduser()
            if not path.is_absolute():
                path = directory / path
                if not path.resolve().is_relative_to(directory):
                    raise ValueError("relative save/reload report escaped isolated run")
            report["save_reload"]["evidence"] = verify_save_reload(
                path.resolve(), directory, run, args.pickle_scenario, log_text)
            report["save_reload"]["passed"] = report["save_reload_tested"] = True
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report["save_reload"]["problem"] = str(exc)

    if not rwtest_passed:
        failures.append("rimkit test did not pass")
    if not report["readiness"]:
        failures.append("readiness marker missing")
    if args.map_marker and not report["map_marker_observed"]:
        failures.append("map marker missing")
    if not report["log_hash"]:
        failures.append("log evidence missing")
    if not report["error_groups_clear"]:
        failures.append("log error groups are present or unverified")
    if not report["load_tested"]:
        failures.append("mod load evidence not established")
    if args.pickle_feature and not report["pickle"]["passed"]:
        failures.append("named Pickle scenario did not pass")
    if args.probe and not report["game_state_observed"]:
        failures.append("structured game state evidence did not pass")
    if report["save_reload"]["requested"] and not report["save_reload_tested"]:
        failures.append("required save/reload evidence did not pass")
    report["status"] = "BLOCKED" if blocked else "FAIL" if failures else "PASS"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mod_path")
    ap.add_argument("--profile", required=True, help="path to ModsConfig.xml")
    ap.add_argument("--version", required=True, help=f"RimWorld version (only {GAME_VERSION})")
    ap.add_argument("--ready", action="append", default=[])
    ap.add_argument("--map-marker", action="append", default=[])
    ap.add_argument("--probe", action="store_true", help="require two structured game observations from Pickle")
    ap.add_argument("--window", action="store_true")
    ap.add_argument("--with", dest="extra", default="", help="additional package IDs for the isolated profile")
    ap.add_argument("--pickle-feature")
    ap.add_argument("--pickle-scenario")
    ap.add_argument("--save-reload-report")
    ap.add_argument("--require-save-reload", action="store_true",
                    help="require a passing external save/reload report")
    ap.add_argument("--build-manifest", type=Path, help="rimkit build staging manifest")
    ap.add_argument("--rwtest", default=str((Path(__file__).resolve().parents[2] / "bin" / "rwtest")))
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
        "installed_game_version": None, "run_id": None,
        "probe": None, "game_state_observed": False, "map_marker_observed": None,
        "mod_path": str(Path(args.mod_path).expanduser().resolve()), "readiness": False,
        "map_loaded": None, "log_evidence": None, "error_groups_clear": False,
        "load_tested": False, "runtime_tested": False, "save_reload_tested": False,
        "profile_hash": None, "log_hash": None,
        "build_manifest": str(manifest_path) if manifest_path else None,
        "build_manifest_hash": None, "expected_mod_dll_hash": None,
        "mod_dll_in_mod_directory_hash": None, "mod_dll_hash_match": None, "mod_dll_path": None,
        "pickle": {"requested": pickle_requested,
                   "feature": args.pickle_feature, "scenario": args.pickle_scenario, "passed": False},
        "save_reload": {"requested": save_reload_requested,
                        "report": args.save_reload_report, "passed": False},
        "rwtest": None, "reasons": [], "artifacts": [], "unknowns": [],
    }
    game = rwenv.environment().executable
    if not manifest_path:
        report["unknowns"].append("build manifest was not supplied; loaded DLL provenance unchecked")
    try:
        if check_inputs(profile, game, report):
            if manifest_path:
                check_provenance(report["mod_path"], manifest_path, report)
            if pickle_requested and not all(value and value.strip()
                                            for value in (args.pickle_feature, args.pickle_scenario)):
                report["status"] = "FAIL"
                report["reasons"].append("--pickle-feature and --pickle-scenario require non-empty values together")
            elif any(not marker.strip() for marker in (*args.ready, *args.map_marker)):
                report["status"] = "FAIL"
                report["reasons"].append("readiness and map markers must be non-empty")
            elif not args.ready:
                report["status"] = "FAIL"
                report["reasons"].append("readiness marker missing")
            elif (args.probe or save_reload_requested) and not pickle_requested:
                report["status"] = "FAIL"
                report["reasons"].append("probe and save/reload evidence require a named Pickle scenario")
            else:
                run_acceptance(args, profile, report)
                if manifest_path and report["rwtest"] is not None:
                    pins = (report["build_manifest_hash"], report["mod_dll_in_mod_directory_hash"])
                    check_provenance(report["mod_path"], manifest_path, report)
                    if pins != (report["build_manifest_hash"], report["mod_dll_in_mod_directory_hash"]):
                        raise ValueError("build manifest or mod DLL changed during runtime")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["status"] = "BLOCKED"
        report["reasons"].append(str(exc))
        for key in ("load_tested", "runtime_tested", "save_reload_tested", "game_state_observed"):
            report[key] = False
    report["unknowns"].extend(key for key in ("load_tested", "runtime_tested", "save_reload_tested")
                              if not report[key])
    if report["map_loaded"] is None:
        report["unknowns"].append("map_loaded")
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["status"] == "PASS" else (2 if report["status"] == "BLOCKED" else 1)


if __name__ == "__main__":
    sys.exit(main())
