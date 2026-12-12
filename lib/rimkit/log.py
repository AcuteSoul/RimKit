"""rimkit log: compact RimWorld Player.log triage for small models. Read-only, stdlib only.

  rimkit log [LOG]                summary + top groups (default: real Player.log, current session)
  rimkit log --last-test         latest isolated test snapshot, even without --keep
  rimkit log --prev               previous session log (Player-prev.log)
  rimkit log LOG --show G3        full evidence of group G3 (first occurrence)
  rimkit log LOG --show G3 --occurrence 2   second event in the same group
  rimkit log LOG --grep Prisoner  only groups whose text mentions this (case-insensitive)
  rimkit log --diff OLD NEW       groups new / gone / more frequent between two logs
  rimkit log LOG --all            include known noise groups
  rimkit log LOG --json           machine-readable output

Ideas taken from RimWorldForge (storm collapse, Harmony wrapper de-mangling, phases) and
RimDiag (event grouping, normalisation, category -> next check, impact ranking).
A clean log is NOT proof the mod works. Always test in game.
"""
import argparse, hashlib, os, re, sys
from pathlib import Path
from rimkit import env as rwenv
from rimkit.report import JsonArgumentParser, emit, envelope, error, provenance, sha256, with_evidence, with_levels

LOGDIR = str(rwenv.environment().log_dir)  # RIMWORLD_DATA or the platform default

HEAD = re.compile(
    r"(?:\b[\w.]*Exception\b|^Error\b|^\[?(?:ERROR|FATAL)\b|\bConfig error\b|Could not (?:resolve|load|find|instantiate)|"
    r"Failed to (?:load|apply|initialize|find)|Patch operation .*failed|XML error|Duplicate (?:mod|package|def)|"
    r"duplicate packageId|jobs in one tick|\[Def Error\]|Exception (?:ticking|loading|in))", re.I)
STACK = re.compile(r"^\s*(?:at |\(wrapper|\(Filename:|--->|--- End of|\[Ref |UnityEngine\.|Verse\.Log:|[\w.`+<>]+:[\w.`+<>]+\s*\()")
RIMLOGGING_ERROR = re.compile(r"^<color=[^>]+>\[[^\]]+\] \[(ERROR|FATAL)\] [^<]*</color>")
WRAP = re.compile(r"\(wrapper dynamic-method\)[^:]*:(?P<m>[A-Za-z0-9_.`+]+?)_Patch\d+")

# (regex, category, next check). First match wins. Hints point at rimkit tools, not at guesses.
RULES = [
    (r"jobs in one tick", "job_loop", "A job fails instantly and is reissued every tick. Compare the JobDriver fail conditions with what the giver puts in targetA/B/Queue."),
    (r"MissingMethodException|MissingFieldException", "api_signature", "Member missing in this game version. `rwfind` the exact member."),
    (r"Could not (?:resolve|load) type[^\n]*HarmonyLib|Could not load file or assembly '?0Harmony", "harmony_missing", "Harmony was not loaded before this mod. Check brrainz.harmony is active and above the mod, and that the game sees it (a Workshop copy needs Steam running). Do not replace Harmony calls with reflection."),
    (r"TypeLoadException|Could not find (?:a )?(?:type|class)|Could not load type", "type_missing", "Class not found. Check namespace in `rwfind`; for a mod type check it is loaded and ordered before this mod."),
    (r"Could not resolve cross-reference|Failed to find a named object", "cross_ref", "A defName reference does not exist. `rwfind` the def; check loadAfter / patch order."),
    (r"Failed to find a node with the given xpath|Patch operation .*failed|XML patch", "xpath", "xpath matched nothing. Run `rimkit check patch`; mind <success> and mod load order."),
    (r"XML error|XML format error|doesn't correspond to any field", "xml_field", "Wrong tag for this class. Find a vanilla def of the same class."),
    (r"Config error in|\[Def Error\]", "def_config", "Def validation failed. Read the message tail; often follows a type_missing or cross_ref above."),
    (r"Exception loading def", "def_load", "Def could not be built. Usually missing type or bad value; see the inner message."),
    (r"HarmonyException|Patching exception|InvalidProgramException|Could not find method for patch|expected \d+ patched", "harmony", "Patch failed to apply. Check signature and param names with `rwfind`; see harmony_postfix template."),
    (r"Exception (?:ticking|in .*Tick)|Error.*Tick", "tick_exception", "Runs every tick: fix first, this spams. Find the first stack block."),
    (r"OnGUI|Exception drawing", "gui_exception", "UI draw path. Repeats every frame."),
    (r"TypeInitializationException|Error while instantiating a mod|static constructor", "init", "Mod constructor / static init failed. Read the innermost exception."),
    (r"NullReferenceException", "null_ref", "Find first frame inside our mod; guard the null or fix the order of init."),
    (r"duplicate (?:mod|package)|Duplicate def", "duplicate", "Two copies of same packageId/defName. Remove one."),
    (r"Could not load (?:UnityEngine\.)?[Tt]exture|Failed to load texture", "texture", "texPath wrong or file missing under Textures/."),
]
# Known harmless in this setup (verified on this machine). Collapsed unless --all.
NOISE = [
    (r"(?m)^<color=[^>]+>\[[^\]]+\] \[WARN\] \[Vanilla\] </color>Could not find think node with key -?\d+$",
     "a saved job refers to a previous think tree; Verse discards the job giver"),
    (r"FMOD error: Unsupported file or audio format", "empty audio clip (vanilla/mod audio, harmless)"),
    (r"ThreadAbortException: Thread was being aborted|^Exception thrown from thread=", "thread abort at shutdown"),
    (r"shader .* is not supported on this GPU|Cannot create FMOD|FMOD failed to initialize|No audio device", "headless (-nographics) has no GPU/audio, harmless"),
    (r"GlobalTextureAtlasManager\.TryInsertStatic", "texture atlas needs a GPU; headless artifact, harmless"),
    (r"Fallback handler could not load library", "Mono startup message, harmless"),
    (r"breakpad exception handler|steamnetworkingsockets|minidump|assert_\d+_\d+\.dmp", "Steam breakpad at exit, harmless"),
]
PHASE = {"xpath": "patching", "xml_field": "def_parse", "def_config": "def_parse", "def_load": "def_parse", "cross_ref": "def_resolve",
          "type_missing": "def_parse", "harmony": "mod_init", "harmony_missing": "mod_init", "init": "mod_init", "api_signature": "mod_init",
          "tick_exception": "runtime", "job_loop": "runtime", "gui_exception": "runtime", "null_ref": "runtime", "texture": "runtime"}
PARSER_VERSION = "4"
MONO_FALLBACK = re.compile(r"^Fallback handler could not load library ")
LOG_BOUNDARY = re.compile(r"^<color=[^>]+>\[[^\]]+\] \[(?:INFO|WARN|DEBUG|TRACE)\] ")

def norm(s):
    s = WRAP.sub(lambda m: m.group("m"), s)
    s = re.sub(r"\[Ref [0-9A-Fa-f]+\]", "[Ref]", s)
    s = re.sub(r"0x[0-9A-Fa-f]{4,}", "0x#", s)
    s = re.sub(r"\bthread=\d+", "thread=#", s)
    s = re.sub(r"\b\d+\b", "#", s)
    return re.sub(r"\s+", " ", s).strip()

def category(text):
    for pat, cat, hint in RULES:
        if re.search(pat, text, re.I): return cat, hint
    return "other", "Read the evidence. Do not guess a culprit from one stack frame."

def noise(text):
    for pat, why in NOISE:
        if re.search(pat, text, re.I): return why
    return None

def score(cat, text):
    base = {"init": 90, "harmony": 90, "type_missing": 80, "tick_exception": 80, "job_loop": 75, "api_signature": 80,
            "cross_ref": 60, "xpath": 60, "def_config": 55, "xml_field": 55, "def_load": 55, "null_ref": 50}.get(cat, 30)
    if re.search(r"Game\.\.ctor|InitNewGame|GenerateWorld|FinalizeInit|LoadedModManager", text): base = max(base, 95)
    return base

def read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", errors="replace").splitlines()

def continues_event(line):
    return (line.strip() and not LOG_BOUNDARY.match(line) and not MONO_FALLBACK.match(line)
            and not (HEAD.search(line) and not STACK.match(line)))


def parse(lines, grep=None, occurrence=None, issues=None):
    """Keep one matching stack per group. Rank IDs before filtering the session."""
    needle = grep.casefold() if grep else None
    selected = {}
    lines = [RIMLOGGING_ERROR.sub(r"[\1] ", line) for line in lines]
    start = 0
    for i, l in enumerate(lines):
        if l.startswith("Initialize engine version"): start = i
    groups, order = {}, []
    i = start
    n = len(lines)
    while i < n:
        l = lines[i]
        if l.strip() and not STACK.match(l) and HEAD.search(l):
            j = i + 1
            while not MONO_FALLBACK.match(l) and j < n and j - i < 80 and continues_event(lines[j]):
                j += 1
            if j < n and lines[j].startswith("(Filename:"): j += 1
            ev = lines[i:j]
            text = "\n".join(ev)
            fp = hashlib.sha1(norm(l).encode()).hexdigest()[:8]
            capped = bool(
                j - i >= 80
                and j < n
                and continues_event(lines[j])
            )
            g = groups.get(fp)
            if g is None:
                cat, hint = category(text)
                g = groups[fp] = {"id": None, "fp": fp, "count": 0, "line": i + 1, "head": l.strip()[:200], "cat": cat, "hint": hint,
                                  "noise": noise(text), "evidence": ev, "incomplete": capped, "score": score(cat, text),
                                  "patched": sorted({m.group("m") for m in WRAP.finditer(text)})}
                order.append(fp)
            elif capped:
                g["incomplete"] = True
            g["count"] += 1
            if (needle and needle in text.casefold()) or occurrence == g["count"]:
                if fp not in selected:
                    # Only the selected evidence is retained, even for long storms.
                    cat, hint = category(text)
                    selected[fp] = dict(line=i + 1, head=l.strip()[:200], cat=cat, hint=hint,
                                        noise=noise(text), evidence=ev, score=score(cat, text),
                                        patched=sorted({m.group("m") for m in WRAP.finditer(text)}),
                                        occurrence=g["count"], matches=0)
                selected[fp]["matches"] += 1
            i = max(j, i + 1)
        else:
            i += 1
    for rank, group in enumerate(sorted(groups.values(), key=lambda g: (-g["score"], g["line"])), 1):
        group["id"] = f"G{rank}"
    if needle or occurrence:
        if issues is not None and any(g["incomplete"] for g in groups.values()):
            issues.append("at least one log event exceeded the evidence cap")
        order = [fp for fp in order if fp in selected]
        groups = {fp: groups[fp] for fp in order}
        for fp, group in groups.items():
            group.update(selected[fp])
            matches = group.pop("matches")
            if needle:
                group["total_count"], group["count"] = group["count"], matches
    return groups, order, start

def frames(ev, k=4):
    out = []
    for l in ev[1:]:
        s = l.strip()
        if s.startswith("(Filename"): continue
        s = WRAP.sub(lambda m: m.group("m"), s)
        out.append(s[:150])
        if len(out) >= k: break
    return out

def snapshot(path, operation, grep=None, occurrence=None):
    def identity(stat):
        if os.name == "nt":
            # Windows fstat and stat disagree on device/inode/ctime fields.
            return stat.st_size, stat.st_mtime_ns
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    with open(path, "rb") as stream:
        before = os.fstat(stream.fileno())
        raw = stream.read()
        after = os.fstat(stream.fileno())
    try:
        current = os.stat(path)
        changed = (identity(before) != identity(after) or identity(after) != identity(current)
                   or len(raw) != after.st_size)
    except FileNotFoundError:
        changed = True

    issues = []
    try:
        body = raw.decode("utf-8")
    except UnicodeDecodeError:
        body = raw.decode("utf-8", errors="replace")
        issues.append("invalid UTF-8 bytes were replaced")
    if not body.strip():
        issues.append("log snapshot is empty")
    if raw and not raw.endswith((b"\n", b"\r")):
        issues.append("log snapshot ends without a line terminator")
    if b"\x00" in raw:
        issues.append("log snapshot contains NUL bytes")
    groups, order, start = parse(body.splitlines(), grep, occurrence, issues)
    origin = provenance(operation, "player_log", path, sha256(raw), parser_version=PARSER_VERSION)
    snapshot_row = with_evidence({"session_start_line": start + 1}, origin)
    if changed:
        attribution = "changed_during_read"
    elif issues or any(group["incomplete"] for group in groups.values()):
        attribution = "incomplete"
    else:
        attribution = "verified"
    return groups, order, snapshot_row, issues, attribution


def log_report(args, path):
    operation = "rwlog.show" if args.show else "rwlog.summary"
    if args.diff:
        operation = "rwlog.diff"
    paths = args.diff or [path]
    try:
        snapshots = [snapshot(path, operation, args.grep, getattr(args, "occurrence", None)) for path in paths]
    except OSError as exc:
        status = "source_missing" if isinstance(exc, FileNotFoundError) else "tool_failure"
        return error(operation, status, str(exc), checked_sources=list(paths),
                     unknowns=["log snapshot could not be read"])

    groups, order, latest, _, attribution = snapshots[-1]
    unknowns = ["runtime attribution requires a verified source or scenario"]
    issues = [issue for _, _, _, issues, _ in snapshots for issue in issues]
    changed = any(state == "changed_during_read" for *_, state in snapshots)
    incomplete = bool(issues) or any(
        group["incomplete"] for parsed, *_ in snapshots for group in parsed.values())
    unknowns.extend(issues)
    if changed:
        attribution = "changed_during_read"
        unknowns.append("log changed during read")
    elif incomplete:
        attribution = "incomplete"
    if incomplete and not issues:
        unknowns.append("at least one log event exceeded the evidence cap")

    gl = sorted((groups[key] for key in order), key=lambda group: (-group["score"], group["line"]))
    if args.grep:
        unknowns.append("events outside the text filter were excluded")

    def record(group, snap=latest, full=False, **extra):
        block = group["evidence"]
        line_range = [group["line"], group["line"] + len(block) - 1]
        origin = {**snap["provenance"], "line_range": line_range}
        state = ("changed_during_read" if changed else "incomplete"
                 if group["incomplete"] or issues else "unverified")
        values = {key: value for key, value in group.items() if key != "evidence"}
        values.update(extra, frames=frames(block), line_range=line_range, attribution=state)
        if full:
            values["evidence"] = block
        row = with_evidence({key: value for key, value in values.items() if key != "id"}, origin)
        return {**row, "id": group["id"]}

    truncated = False
    if args.diff:
        old, _, older, _, _ = snapshots[0]
        new = [record(group, change="new") for group in gl
               if group["fp"] not in old and (args.all or not group["noise"])]
        gone = [record(group, older, change="gone") for key, group in old.items()
                if key not in groups and (args.all or not group["noise"])]
        more = [record(group, change="more", old_count=old[group["fp"]]["count"])
                for group in gl if group["fp"] in old and group["count"] >= 5
                and group["count"] > old[group["fp"]]["count"] * 2]
        truncated = any(len(category) > args.top for category in (new, gone, more))
        rows = new[:args.top] + gone[:args.top] + more[:args.top]
    elif args.show:
        rows = [record(group, full=True) for group in gl if group["id"].lower() == args.show.lower()]
    else:
        rows = [record(group) for group in gl if args.all or not group["noise"]]

    if changed or issues or (incomplete and not rows):
        status = "unchecked"
    elif args.show and not rows:
        status = "not_found"
        unknowns.append(f"group {args.show!r} was absent from the selected log groups")
    else:
        status = "found" if rows or truncated else "clean"
    origin = latest["provenance"]
    return envelope(
        operation, status, results=rows, truncated=truncated,
        evidence=[item["evidence_id"] for item in rows] + [item[2]["evidence_id"] for item in snapshots],
        unknowns=unknowns, log=paths[-1], input_sha256=origin["input_sha256"],
        input_hash=origin["input_sha256"], parser_version=PARSER_VERSION,
        session_start_line=latest["session_start_line"], snapshot_id=latest["evidence_id"],
        snapshots=[item[2] for item in snapshots], groups=rows, provenance=origin,
        attribution=attribution, incomplete=incomplete, changed_during_read=changed)


def main():
    ap = JsonArgumentParser("rwlog", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log", nargs="?"); ap.add_argument("--prev", action="store_true")
    ap.add_argument("--last-test", action="store_true")
    ap.add_argument("--show"); ap.add_argument("--grep"); ap.add_argument("--all", action="store_true")
    ap.add_argument("--json", action="store_true"); ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--diff", nargs=2, metavar=("OLD", "NEW"))
    ap.add_argument("--occurrence", type=int, help="1-based event number within --show GROUP")
    a = ap.parse_args()
    if a.occurrence is not None and (a.occurrence < 1 or not a.show or a.grep):
        ap.error("--occurrence requires --show, a positive number and no --grep")
    if a.top < 0 or a.diff and a.show:
        ap.error("--top must be non-negative and --diff cannot be used with --show")
    path = a.log or f"{LOGDIR}/{'Player-prev.log' if a.prev else 'Player.log'}"
    if a.last_test:
        if a.log or a.prev or a.diff:
            ap.error("--last-test cannot be combined with LOG, --prev or --diff")
        path = str(Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "rwtest/last-test.log")
    if a.json:
        report = with_levels(log_report(a, path))
        return emit(report, 2 if report["status"] in {"not_found", "source_missing", "tool_failure"} else None)

    if a.diff:
        g1, _, _ = parse(read(a.diff[0]), a.grep); g2, _, _ = parse(read(a.diff[1]), a.grep)
        new = [g for f, g in g2.items() if f not in g1 and (a.all or not g["noise"])]
        gone = [g for f, g in g1.items() if f not in g2 and (a.all or not g["noise"])]
        more = [(g1[f], g) for f, g in g2.items() if f in g1 and g["count"] > g1[f]["count"] * 2 and g["count"] >= 5]
        print(f"NEW {len(new)}  GONE {len(gone)}  MORE {len(more)}")
        for g in sorted(new, key=lambda g: -g["score"])[:a.top]: print(f"+ x{g['count']} [{g['cat']}] {g['head'][:140]}")
        for g in gone[:a.top]: print(f"- x{g['count']} [{g['cat']}] {g['head'][:140]}")
        for o, g in more[:a.top]: print(f"~ x{o['count']}->x{g['count']} [{g['cat']}] {g['head'][:120]}")
        return

    if not os.path.isfile(path): print(f"FAIL no log: {path}"); sys.exit(2)
    lines = read(path)
    issues = []
    groups, order, start = parse(lines, a.grep, a.occurrence, issues)
    gl = sorted(groups.values(), key=lambda g: (-g["score"], g["line"]))
    for issue in issues:
        print(f"Partial search: {issue}", file=sys.stderr)
    real = [g for g in gl if not g["noise"]]
    nz = [g for g in gl if g["noise"]]

    if a.show:
        g = next((x for x in gl if x["id"].lower() == a.show.lower()), None)
        if not g: print(f"FAIL no matching event in group {a.show}"); sys.exit(2)
        print(f"{g['id']} x{g['count']} line {g['line']} [{g['cat']}]\nNEXT: {g['hint']}\n---")
        print("\n".join(g["evidence"])); return

    tot = sum(g["count"] for g in real)
    print(f"{os.path.basename(path)}: session from line {start+1}, {len(lines)} lines | {len(real)} error groups ({tot} events), {len(nz)} noise groups hidden")
    cats = {}
    for g in real: cats[g["cat"]] = cats.get(g["cat"], 0) + g["count"]
    if cats: print("by category: " + ", ".join(f"{c}={n}" for c, n in sorted(cats.items(), key=lambda x: -x[1])))
    storms = [g for g in real if g["count"] >= 25]
    if storms: print(f"STORMS: {', '.join(g['id'] for g in storms)} repeat >=25x. Use --show G1 --occurrence N to inspect a repeat.")
    for g in (gl if a.all else real)[:a.top]:
        tag = f" (noise: {g['noise']})" if g["noise"] else ""
        if a.grep:
            tag += f"  (first match at occurrence {g['occurrence']} of {g['total_count']})"
        print(f"\n{g['id']} x{g['count']} L{g['line']} [{g['cat']}/{PHASE.get(g['cat'], 'other')}]{tag}\n  {g['head']}")
        if g["patched"]: print(f"  harmony-patched: {', '.join(g['patched'])}")
        for f in frames(g["evidence"]): print(f"    {f}")
        print(f"  NEXT: {g['hint']}")
    if len(real) > a.top: print(f"\n... {len(real)-a.top} more. --top N or --grep WORD.")
    if not real and a.grep: print("No matching errors in the selected evidence.")
    elif not real: print("No errors in this session. Not proof the mod works: test in game.")

if __name__ == "__main__":
    sys.exit(main())
