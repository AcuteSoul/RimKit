"""Find small, verifiable examples in installed or explicitly selected C# sources."""
import os
import re
from pathlib import Path
import subprocess

from rimkit.env import decomp_dir
from rimkit.flow import CALL
from rimkit.mechanics import LIFECYCLE, source_classes
from rimkit.report import JsonArgumentParser, emit, envelope, error, provenance, sha256, with_evidence

OP = "rimkit.examples"

# Review questions are authored guidance. Matches come only from the selected source.
BASES = {
    "jobs": ("JobDriver",),
    "workgiver": ("WorkGiver", "WorkGiver_Scanner"),
    "thing-comp": ("ThingComp",),
    "hediff": ("Hediff", "HediffWithComps", "HediffComp"),
    "stats": ("StatPart", "StatWorker"),
    "defs": ("Def",),
}
CROSS_CUTTING = {
    "ticks": ("Tick", "TickRare", "TickLong", "CompTick", "CompTickRare", "CompTickLong",
              "GameComponentTick", "MapComponentTick", "CompPostTick", "AbilityTick"),
    "scribe": ("ExposeData", "PostExposeData", "CompExposeData"),
}
REVIEW = {
    "jobs": "Check reservation and cancellation. Read the final toil body to verify its effect.",
    "workgiver": "Check target eligibility separately from reservation and reachability.",
    "thing-comp": "Check the owning ThingDef, comp registration and state after save/load.",
    "hediff": "Check severity thresholds, removal and whether the same effect can be applied twice.",
    "stats": "Compare the value and explanation conditions, including requests without a Thing.",
    "defs": "Check when cross-references resolve and compare raw and effective XML.",
    "ticks": "Check actual tick frequency and repeated scans or allocations.",
    "scribe": "Compare saved keys and defaults with older saves. Check reference restoration.",
}


def matches(cls, mechanic):
    if mechanic in BASES:
        return cls["base"] in BASES[mechanic] and bool(cls["callbacks"])
    return any(cb["member"] in CROSS_CUTTING[mechanic] for cb in cls["callbacks"])


def trace_hint(record):
    owners = record.get("possible_owner", {}).get("value") or []
    for mechanic in ("jobs", "workgiver", "hediff", "stats", "ticks", "thing-comp", "defs"):
        if any(matches(cls, mechanic) for cls in owners):
            return REVIEW[mechanic]
    if any(a.get("key") and a.get("in") in CROSS_CUTTING["scribe"]
           for group in record.get("mechanics", []) for a in group.get("actions", [])):
        return REVIEW["scribe"]
    return None


def candidates(root, mechanic):
    # Filter a game-sized source tree in one pass. Parse just the candidate files.
    # "Def" occurs in almost every file. Filter that group by callbacks.
    needles = LIFECYCLE["Def"] if mechanic == "defs" else BASES.get(mechanic) or CROSS_CUTTING[mechanic]
    cmd = ["rg", "--no-config", "--no-ignore", "-l", "-0", "-F", "-g", "*.cs",
           "-g", "!obj", "-g", "!bin", "-g", "!.git"]
    for needle in needles:
        cmd.extend(["-e", needle])
    proc = subprocess.run([*cmd, "."], cwd=root, capture_output=True, timeout=30)
    if proc.returncode not in (0, 1):
        raise OSError(os.fsdecode(proc.stderr).strip()[:300] or "source search failed")
    return sorted(root / os.fsdecode(name) for name in proc.stdout.split(b"\0") if name)


def examples(root, mechanic, uses=None, limit=3):
    root = root.expanduser().resolve()
    scope = dict(root=str(root), mechanic=mechanic, uses=uses)
    if uses is not None and not (re.fullmatch(r"[\w.]+", uses) and CALL.fullmatch(uses + "(")):
        return error(OP, "invalid_input", "Use a recognized action such as Reserve or JobMaker.MakeJob.", **scope)
    if not root.is_dir():
        return error(OP, "source_missing", "Select --in DIR or run rimkit decomp.", **scope)
    try:
        paths = candidates(root, mechanic)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return error(OP, "tool_failure", str(exc), **scope)
    hits, warnings, total = [], [], 0
    for path in paths:
        try:
            raw = path.read_bytes()
            body = raw.decode("utf-8-sig")
        except (OSError, UnicodeError) as exc:
            warnings.append(f"{path.name}: {exc}")
            continue
        digest = None
        for cls in source_classes(body, signals=True):
            if not matches(cls, mechanic):
                continue
            callbacks = {cb["member"]: cb["line"] for cb in cls["callbacks"]
                         if mechanic in BASES or cb["member"] in CROSS_CUTTING[mechanic]}
            calls = [s for s in cls["steps"] if s.get("in") in callbacks]
            if mechanic == "scribe":
                calls = [s for s in calls if s["action"].startswith("Scribe_")]
                if not calls:
                    continue
            if uses:
                calls = [s for s in calls if s["action"] == uses]
                if not calls:
                    continue
            # Repeated calls do not boost a class's rank.
            unique = {}
            for call in calls:
                unique.setdefault((call["in"], call["action"]), call)
            row = dict(file=path.relative_to(root).as_posix(), line=cls["line"],
                       name=cls["qualified"], base=cls["base"], callbacks=callbacks,
                       actions=list(unique.values())[:6], actions_omitted=max(0, len(unique)-6))
            rank = (-len(callbacks), -len(unique), row["file"], row["line"], row["name"])
            total += 1
            if len(hits) == limit and rank >= hits[-1][0]:
                continue
            digest = digest or sha256(raw)
            hits.append((rank, with_evidence(row, provenance(OP, "source_text", path, digest))))
            hits.sort(key=lambda hit: hit[0])
            del hits[limit:]
    rows = [row for _, row in hits]
    status = "unchecked" if warnings else "found" if rows else "not_found"
    return envelope(OP, status, **scope, results=rows, available=total,
                    truncated=len(rows) < total or any(row["actions_omitted"] for row in rows),
                    warnings=warnings[:3], skipped_files=len(warnings), review=REVIEW[mechanic],
                    evidence=[row["evidence_id"] for row in rows],
                    unknowns=["Source matches only. Activation and execution are unverified."])


def main():
    parser = JsonArgumentParser(OP, description=__doc__)
    parser.add_argument("mechanic", choices=REVIEW)
    parser.add_argument("--in", dest="root", type=Path, default=decomp_dir(), help="source directory")
    parser.add_argument("--uses", help="exact recognized action inside a relevant callback, e.g. Reserve")
    parser.add_argument("--limit", type=int, choices=range(1, 11), default=3, metavar="1..10")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = examples(args.root, args.mechanic, args.uses, args.limit)
    if args.json:
        return emit(report, 2 if report["status"] == "invalid_input" else None)
    print(f"{report['status']} in {report['root']} [source only]")
    for message in report["warnings"]:
        print(f"? {message}")
    for row in report["results"]:
        print(f"{row['file']}:{row['line']}  {row['name']} : {row['base']}")
        print("  " + ", ".join(f"{name}:{line}" for name, line in row["callbacks"].items()))
        for call in row["actions"]:
            target = call.get("job") or call.get("key") or call.get("target")
            suffix = " " + target[:80] if target else ""
            print(f"  {call['line']} {call['in']} -> {call['action']}{suffix}")
        if row["actions_omitted"]:
            print(f"  ... {row['actions_omitted']} more recognized actions")
    if len(report["results"]) < report.get("available", 0):
        print(f"Showing {len(report['results'])} of {report['available']} candidates.")
    if report["results"]:
        print("Review: " + report["review"])
    return 2 if report["status"] == "invalid_input" else int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
