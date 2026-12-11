"""Run RimWorld in an isolated profile and check startup or a Pickle scenario.

  rimkit test MODDIR [--profile MODSCONFIG] [--version 1.6] [--output REPORT]
                [--dry] [--max 240] [--idle 25] [--window] [--with ID,ID]
                [--ready LOG_TEXT] [--keep] [--pickle FILTER --expect SCENARIO]

Uses the user's load order as a tie breaker. RIMWORLD_MODSCONFIG can select an
alternate base profile. Each run has its own save folder, ModsConfig and log.
The default startup check looks for a stable log and a live process; supply
--ready to require a known log marker. It does not prove gameplay.
Pickle runs in a window and needs installed Pickle and its dependencies.
"""
import heapq
from contextlib import ExitStack
import json
import os
import shutil
import signal
import subprocess
import sys
import re
import time
from uuid import uuid4
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from lxml import etree
from rimkit import env as rwenv
from rimkit.modprofile import CONFIG, ENV, GAME, Profile, package_ids
from rimkit.accept import installed_version, isolated_mod_order, log_game_version, pickle_verdict, verify_log
from rimkit.report import (JsonArgumentParser, emit, envelope, error, file_hash,
                    profile_provenance, provenance, sha256,
                    with_evidence, with_levels)


report_output = None


def emit_run(payload, code=0):
    if report_output is not None:
        Path(report_output).write_text(json.dumps({**payload, "command_exit_code": code}) + "\n")
    return emit(payload, code)


TOLERATED_LOG_ISSUES = {"log snapshot ends without a line terminator"}
ATTRIBUTION_NOTE = "runtime attribution requires a verified source or scenario"


def log_tail(log, count=5):
    """The last non-empty lines of the log, to show why a run stopped."""
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [line.strip()[:200] for line in lines if line.strip()][-count:]


def steam_running():
    """True/False when it can be established, None otherwise."""
    try:
        if os.name == "nt":
            result = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq steam.exe"],
                                    capture_output=True, text=True, timeout=30)
            return '"steam.exe"' in result.stdout.casefold() if result.returncode == 0 else None
        result = subprocess.run(["pgrep", "-x", "steam"], capture_output=True, timeout=30)
        return {0: True, 1: False}.get(result.returncode)
    except (OSError, subprocess.SubprocessError):
        return None


def workshop_note(profile, order):
    """The game lists Workshop mods only through a running Steam client."""
    workshop = getattr(ENV, "workshop", None)
    if not workshop:
        return None
    from_workshop = [pid for pid in order for copy in profile.installed.get(pid, ())[:1]
                     if copy.path.resolve().is_relative_to(Path(workshop).resolve())]
    if from_workshop and steam_running() is False:
        return (f"{', '.join(from_workshop)} come(s) from Steam Workshop and Steam is not running; "
                "the game may not load them (start Steam, or copy the mod into the game's Mods folder)")
    return None


LINK_PREFIX = "_rwtest_"
HARMONY = "brrainz.harmony"
CORE = "ludeon.rimworld"
PICKLE = "rimworks.pickle"
json_output = False


def dependencies(mod, version):
    return mod.metadata("modDependencies", version, "li/packageId/text()")


def setup_error_status(message):
    profile_terms = (
        "missing activeMods",
        "invalid version",
        "package not found",
        "ambiguous install",
    )
    return "profile_missing" if any(term in message for term in profile_terms) else "tool_failure"


def test_order(profile, target, extras):
    selected = {target.id: target}
    todo = [CORE, HARMONY, target.id, *extras]
    seen = set()
    for pid in todo:
        if pid in seen:
            continue
        seen.add(pid)
        if pid not in selected:
            selected[pid] = profile.resolve(pid)
        todo.extend(dependencies(selected[pid], profile.version))

    order = [p for p in profile.order if p in selected]
    order.extend(p for p in selected if p not in order)
    ranks = {pid: i for i, pid in enumerate(order)}
    graph = TopologicalSorter()
    for pid in order:
        mod = selected[pid]
        graph.add(pid, *dependencies(mod, profile.version))
        for field in ("loadAfter", "forceLoadAfter"):
            graph.add(pid, *(p for p in mod.metadata(field, profile.version, "li/text()") if p in selected))
        for field in ("loadBefore", "forceLoadBefore"):
            for p in mod.metadata(field, profile.version, "li/text()"):
                if p in selected:
                    graph.add(p, pid)
    graph.prepare()
    ready = []
    result = []
    while graph.is_active():
        for pid in graph.get_ready():
            heapq.heappush(ready, (ranks[pid], pid))
        _, pid = heapq.heappop(ready)
        result.append(pid)
        graph.done(pid)
    return result


def write_config(directory, profile, order):
    config = directory / "Config"
    config.mkdir()
    root = etree.Element("ModsConfigData")
    etree.SubElement(root, "version").text = profile.build
    active = etree.SubElement(root, "activeMods")
    known = etree.SubElement(root, "knownExpansions")
    for pid in order:
        etree.SubElement(active, "li").text = pid
    official = ENV.content_dir("Data").resolve()
    for pid, copies in sorted(profile.installed.items()):
        if pid != CORE and any(mod.path.parent.resolve() == official for mod in copies):
            # The game auto-enables installed official expansions unknown to ModsConfig.
            etree.SubElement(known, "li").text = pid
    etree.ElementTree(root).write(str(config / "ModsConfig.xml"), xml_declaration=True, encoding="utf-8")


def interrupted(signum, frame):
    raise InterruptedError(f"rimkit test received signal {signum}")


WINDOWS = os.name == "nt"


def stop_game(proc):
    if proc.poll() is not None:
        return
    try:
        if WINDOWS:
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if WINDOWS:
            # The game is started in its own process group; end the whole tree.
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
    except ProcessLookupError:
        proc.wait()


def link_mod(link, target):
    """Make the mod visible in the game's Mods folder without copying it.

    Windows symlinks need administrator rights or developer mode, so a
    directory junction is used there; removing it leaves the target intact.
    """
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def unlink_mod(link):
    if WINDOWS:
        try:
            os.rmdir(link)  # removes a junction, never the folder it points to
        except FileNotFoundError:
            pass
    else:
        link.unlink(missing_ok=True)


def observe(proc, log, args):
    start = time.monotonic()
    last_change = start
    last_size = 0
    ready = False
    while True:
        if (code := proc.poll()) is not None:
            return "exit", code
        now = time.monotonic()
        if now - start >= args.max:
            return "timeout", None
        size = log.stat().st_size if log.exists() else 0
        if size != last_size:
            last_size, last_change = size, now
            if args.pickle is None and args.ready:
                raw = log.read_text(encoding="utf-8", errors="replace")
                ready = all(marker in raw for marker in args.ready)
        startup_observed = ready if args.ready else size > 20000
        if args.pickle is None and startup_observed and now - last_change >= args.idle:
            return "idle", None
        time.sleep(0.5)


def run(directory, mod, needs_link, args, selected_profile, order, run_id, installed):
    log = directory / "Player.log"
    config = directory / "Config/ModsConfig.xml"
    link = None
    cmd = [str(ENV.executable), f"-savedatafolder={directory}", "-logFile", str(log)]
    if args.pickle is not None:
        reports = directory / "pickle"
        cmd.extend([f"-pickle-run={args.pickle}", f"-pickle-report-dir={reports}", "-pickle-no-http"])
    if args.window or args.pickle is not None:
        cmd.extend(["-screen-fullscreen", "0", "-screen-width", "800", "-screen-height", "600"])
    else:
        cmd.extend(["-batchmode", "-nographics"])
    env = {**os.environ, "SteamAppId": "294100", "SteamGameId": "294100", "LC_ALL": "C"}
    env["RIMKIT_RUN_ID"] = run_id
    proc = None
    try:
        if needs_link:
            path = ENV.content_dir("Mods") / (LINK_PREFIX + mod.id)
            link_mod(path, mod.path)
            link = path
        group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS
                 else {"start_new_session": True})
        proc = subprocess.Popen(cmd, cwd=GAME, env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, **group)
        started = time.monotonic()
        why, code = observe(proc, log, args)
        elapsed = time.monotonic() - started
    finally:
        try:
            if proc is not None:
                stop_game(proc)
        finally:
            if link is not None:
                unlink_mod(link)

    if not json_output:
        print(f"stopped: {why}" + (f" (code {code})" if code is not None else ""))
    failures = []
    groups = None
    pickle_evidence = None
    scenario_passed = None
    tool_failure = False
    log_hash = None
    readiness = False if args.ready else None
    log_unknowns = []
    notes = []
    triage_error = None
    log_snapshot = None
    snapshot_path = None
    observed_version = None
    if why == "timeout" or (why == "exit" and code != 0):
        failures.append("game exited unsuccessfully or exceeded the time limit")
    if args.pickle is None and why != "idle":
        size = log.stat().st_size if log.is_file() else 0
        if why == "exit":
            failures.append(f"game closed by itself after {elapsed:.0f} s (exit code {code}) before "
                            f"startup finished; Player.log {size // 1024} KB")
        else:
            failures.append("game did not reach the startup observation window")
    if args.pickle is not None:
        problem, pickle_evidence = pickle_verdict(reports / "summary.json", args.expect)
        scenario_passed = problem is None and why == "exit" and code == 0
        if problem:
            failures.append(problem)
    config_hash = None
    try:
        raw_config = config.read_bytes()
        config_hash = sha256(raw_config)
        if isolated_mod_order(raw_config) != order:
            failures.append("game changed the isolated active mod order")
    except (OSError, ValueError, etree.XMLSyntaxError):
        failures.append("isolated ModsConfig could not be verified")
    if not log.is_file():
        failures.append("no Player.log produced")
    else:
        raw = log.read_bytes()
        snapshot_path = directory / "Player.snapshot.log"
        snapshot_path.write_bytes(raw)
        # Keep just the latest isolated snapshot across normal run cleanup.
        latest = directory / "last-test.log"
        latest.write_bytes(raw)
        latest.replace(directory.parent / "last-test.log")
        log_hash = sha256(raw)
        game_log = raw.decode("utf-8", errors="replace")
        observed_version = log_game_version(game_log)
        if observed_version is None or observed_version.split()[0] != installed.split()[0]:
            failures.append("game process version missing or differs from installed release")
        try:
            parsed_groups, parser = verify_log(snapshot_path, log_hash)
            if parser["verified"]:
                groups, log_snapshot = parsed_groups, parser
            elif parser["changed_during_read"] or parser["input_sha256"] != log_hash:
                log_unknowns.append("Player.log snapshot changed while collecting run evidence")
            elif parser["incomplete"]:
                untolerated = set(parser["unknowns"]) - TOLERATED_LOG_ISSUES - {ATTRIBUTION_NOTE}
                if not untolerated:
                    # We stop the game ourselves, often mid-write: a cut last line is expected.
                    groups, log_snapshot = parsed_groups, parser
                    notes.append("Player.log ends mid-line (the game was stopped while writing); "
                                 "the cut last line was not checked")
                else:
                    log_unknowns.extend(parser["unknowns"])
                    log_unknowns.append("Player.log snapshot was incomplete")
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
            triage_error = f"{type(exc).__name__}: {exc}"
        if groups is None:
            reason = triage_error or "; ".join(u for u in log_unknowns if u) or "rimkit log gave no verified result"
            failures.append(f"Player.log could not be read reliably ({reason}); "
                            f"next: rimkit log {snapshot_path}")
            tool_failure = not log_unknowns
        else:
            if not json_output:
                print(f"Player.log: {len(groups)} error groups")
                for group in groups[:10]:
                    print(f"{group['id']} [{group['cat']}] {group['head'][:160]}")
            if groups:
                failures.append("Player.log contains error groups")
        if args.ready:
            missing = [text for text in args.ready if text not in game_log]
            readiness = not missing
            failures.extend(f"missing readiness marker {text!r}" for text in missing)
    if not json_output:
        for note in notes:
            print(f"note: {note}")
    if failures:
        if not json_output:
            for problem in failures:
                print(f"FAIL {problem}")
            tail = log_tail(log)
            if tail and not groups:
                print("Player.log ends with:")
                for line in tail:
                    print(f"  {line}")
    elif args.pickle is not None:
        if not json_output:
            print(f"OK Pickle scenario {args.expect!r}")
    else:
        if not json_output:
            print("OK startup smoke" + (" (required markers observed)" if args.ready else " (log stability only)"))
    retained = failures or args.keep or args.pickle is not None
    if retained and not json_output:
        print(f"artifacts: {directory}")
    status = "tool_failure" if tool_failure else "runtime_failed" if failures else "found"
    code = 2 if tool_failure and json_output else int(bool(failures))
    if json_output:
        parser = {"parser_version": log_snapshot["parser_version"]} if log_snapshot else {}
        origin = provenance(
            "rwtest.run", "player_log" if log_hash else "isolated_game_run", snapshot_path if log_hash else mod.path,
            log_hash, profile=selected_profile,
            isolated_profile={"path": str(config), "sha256": config_hash,
                              "game_version": selected_profile["game_version"]}, **parser)
        load_tested = not failures and why == "idle"
        runtime_tested = not failures and scenario_passed is True
        result = with_evidence({
            "run_id": run_id,
            "process_started": True,
            "process_id": proc.pid,
            "game_version": observed_version,
            "installed_game_version": installed,
            "load_order": order,
            "process_exit_code": proc.returncode,
            "stop_reason": why,
            "startup_idle": why == "idle",
            "readiness_marker": readiness is True,
            "required_markers": args.ready,
            "no_log_errors": groups == [],
            "map_loaded": None,
            "scenario_passed": scenario_passed,
            "pickle": pickle_evidence,
            "save_reload_passed": None,
            "artifact_path": str(directory) if retained else None,
            "profile_hash": selected_profile["sha256"],
            "command": cmd,
            "log_hash": log_hash,
            "log_path": str(snapshot_path) if retained and snapshot_path else None,
            "log_snapshot_id": log_snapshot.get("snapshot_id") if log_snapshot else None,
            "load_tested": load_tested,
            "runtime_tested": runtime_tested,
            "save_reload_tested": False,
        }, origin)
        passed = [name for name in ("load_tested", "runtime_tested") if result[name]]
        unknowns = ["map presence and save/reload were not checked",
                    "game version in profile provenance is the configured version", *log_unknowns, *notes]
        if not args.ready:
            unknowns.append("no readiness marker was requested")
        emit_run(with_levels(envelope(
            "rwtest.run", status, results=[result], evidence=[result["evidence_id"]],
            warnings=failures, unknowns=unknowns), *passed), code)
    if not retained:
        shutil.rmtree(directory)
    return code


def main():
    global json_output, report_output
    ap = JsonArgumentParser("rwtest.run", description=__doc__)
    ap.add_argument("moddir")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--profile", default=str(CONFIG))
    ap.add_argument("--version", default="1.6", choices=["1.6"])
    ap.add_argument("--output", help="retain the JSON report and imply --json")
    ap.add_argument("--max", type=int, default=240)
    ap.add_argument("--idle", type=int, default=25)
    ap.add_argument("--window", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--with", dest="extra", default="")
    ap.add_argument("--ready", action="append", default=[])
    ap.add_argument("--pickle")
    ap.add_argument("--expect")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    json_output = args.json or args.output is not None
    signal.signal(signal.SIGTERM, interrupted)
    report_output = args.output
    if (args.pickle is None) != (args.expect is None):
        ap.error("--pickle and --expect must be supplied together")
    if any(not value.strip() for value in (args.pickle, args.expect, *args.ready)
                           if value is not None):
        ap.error("scenario, filter and readiness values must be non-empty")
    if args.max <= 0 or args.idle <= 0:
        ap.error("--max and --idle must be positive")

    profile_path = Path(args.profile).expanduser().resolve()
    selected_profile = None
    profile_loaded = False
    operation = "rwtest.plan" if args.dry else "rwtest.run"
    try:
        digest = file_hash(profile_path) if json_output else None
        profile = Profile(profile_path)
        if profile.version != args.version:
            raise ValueError(f"unsupported profile version {profile.version}")
        profile_loaded = True
        if json_output:
            if file_hash(profile_path) != digest:
                return emit_run(with_levels(error(operation, "stale_index",
                                              f"profile changed during selection: {profile_path}")), 2)
            selected_profile = profile_provenance(profile, digest)
        if json_output and not Path(args.moddir).is_dir():
            return emit_run(with_levels(error(operation, "invalid_input", f"no mod directory: {args.moddir}")), 2)
        mod = profile.resolve(str(Path(args.moddir).resolve()))
        if json_output:
            mod.folders(profile.release, profile.active | {mod.id})
        copies = profile.installed.get(mod.id, [])
        if len(copies) > 1 or (copies and copies[0].path.resolve() != mod.path):
            raise ValueError(f"packageId {mod.id} already installed at {', '.join(str(m.path) for m in copies)}")
        extras = package_ids(args.extra.split(","))
        if args.pickle is not None:
            extras = (*extras, PICKLE)
        order = test_order(profile, mod, extras)
        if not json_output:
            print(f"mod {mod.id} | load order: {', '.join(order)}")
            if (note := workshop_note(profile, order)):
                print(f"note: {note}")
        if args.dry:
            if json_output:
                about = mod.path / "About/About.xml"
                row = with_evidence({"mod": mod.id, "load_order": order, "link_needed": not copies},
                                    provenance(operation, "mod_metadata", about, file_hash(about),
                                               profile=selected_profile))
                return emit_run(with_levels(envelope(
                    operation, "found", results=[row], evidence=[row["evidence_id"]],
                    unknowns=["game process was not started"])))
            else:
                print(f"DRY order: {order}")
                print(f"DRY link needed: {not copies}")
            return 0
        cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "rwtest"
        cache.mkdir(parents=True, exist_ok=True)
        with ExitStack() as held:
            try:
                held.enter_context(rwenv.file_lock(cache / ".process.lock", blocking=False))
            except BlockingIOError as exc:
                raise ValueError("another rimkit test run is using this cache") from exc
            executable = ENV.executable
            release, installed = installed_version(executable)
            if release != args.version:
                raise ValueError(f"installed runtime {installed!r} does not match {args.version}")
            if rwenv.game_running(ENV):
                raise ValueError("RimWorld is running. Close it before starting an isolated test.")
            run_id = os.environ.get("RIMKIT_RUN_ID", uuid4().hex)
            if not re.fullmatch(r"[a-f0-9]{32}", run_id):
                raise ValueError("invalid RimKit run ID")
            directory = cache / f"run-{run_id}"
            directory.mkdir(mode=0o700)
            write_config(directory, profile, order)
            if not json_output:
                print(f"running: {directory}", flush=True)
            # A failed launch must never point the user at an earlier run.
            (cache / "last-test.log").unlink(missing_ok=True)
            return run(directory, mod, not copies, args, selected_profile, order, run_id, installed)
    except (OSError, ValueError, CycleError, etree.XMLSyntaxError, subprocess.TimeoutExpired) as exc:
        if json_output:
            status = setup_error_status(str(exc)) if profile_loaded else "profile_missing"
            return emit_run(with_levels(error(
                "rwtest.run", status, str(exc), requested_profile=str(profile_path),
                unknowns=["run evidence could not be collected"])), 2)
        else:
            print(f"FAIL {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
