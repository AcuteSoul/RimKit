"""Find small, verifiable examples in installed or explicitly selected C# sources."""
import os
import re
from pathlib import Path
import subprocess

from rimkit.env import decomp_dir
from rimkit.flow import action_role
from rimkit.mechanics import CALLBACK_GROUPS, HARMONY_CALLBACKS, LIFECYCLE, source_classes
from rimkit.report import JsonArgumentParser, emit, envelope, error, provenance, sha256, with_evidence

OP = "rimkit.examples"

# Review questions are authored guidance. Matches come only from the selected source.
BASES = {
    "jobs": ("JobDriver",),
    "workgiver": ("WorkGiver", "WorkGiver_Scanner"),
    "thinktree": ("ThinkNode", "ThinkNode_JobGiver", "ThinkNode_Conditional", "ThinkTree"),
    "thing-comp": ("ThingComp",),
    "hediff": ("Hediff", "HediffWithComps", "HediffComp"),
    "need": ("Need",),
    "stats": ("StatPart", "StatWorker"),
    "recipe": ("RecipeWorker", "Recipe_Surgery"),
    "ability": ("Ability", "CompAbilityEffect"),
    "gene": ("Gene",),
    "incident": ("IncidentWorker",),
    "building": ("Building", "ThingWithComps"),
    "defs": ("Def",),
}
CROSS_CUTTING = {
    "ticks": CALLBACK_GROUPS["tick_callback"],
    "scribe": CALLBACK_GROUPS["save_callback"],
    "harmony": HARMONY_CALLBACKS,
}
REVIEW = {
    "jobs": "Check reservation and cancellation. Read the final toil body to verify its effect.",
    "workgiver": "Check target eligibility separately from reservation and reachability.",
    "thinktree": "Check the owning ThinkTreeDef, node order and the condition that admits the job giver.",
    "thing-comp": "Check the owning ThingDef, comp registration and state after save/load.",
    "hediff": "Check severity thresholds, removal and whether the same effect can be applied twice.",
    "need": "Check initial level, interval updates and the constraints of the owning NeedDef.",
    "stats": "Compare the value and explanation conditions, including requests without a Thing.",
    "recipe": "Check the RecipeDef worker and whether the target, ingredients or products are handled on this path.",
    "ability": "Check target validation, the effect callback and the ability's XML comp registration.",
    "gene": "Check add and removal symmetry, including effects owned by the gene and state restored from a save.",
    "incident": "Check eligibility, target selection and success conditions in the execution method.",
    "building": "Check the ThingDef and match spawn and teardown behavior across new placement and reload.",
    "defs": "Check when cross-references resolve and compare raw and effective XML.",
    "ticks": "Check actual tick frequency and repeated scans or allocations.",
    "scribe": "Compare saved keys and defaults with older saves. Check reference restoration.",
    "harmony": "Check the exact target overload, injected arguments and how a patch affects the original call.",
}


def matches(cls, mechanic):
    if mechanic in BASES:
        return cls["base"] in BASES[mechanic] and bool(cls["callbacks"])
    if mechanic == "harmony":
        return any(cb.get("role", "").startswith("harmony_") for cb in cls["callbacks"])
    return any(cb["member"] in CROSS_CUTTING[mechanic] for cb in cls["callbacks"])


def trace_hint(record):
    owners = record.get("possible_owner", {}).get("value") or []
    for mechanic in (*BASES, "harmony", "ticks"):
        if any(matches(cls, mechanic) for cls in owners):
            return REVIEW[mechanic]
    if any(a.get("key") and a.get("in") in CROSS_CUTTING["scribe"]
           for group in record.get("mechanics", []) for a in group.get("actions", [])):
        return REVIEW["scribe"]
    return None


def candidates(root, mechanic):
    # Filter a game-sized source tree in one pass. Parse just the candidate files.
    # "Def" occurs in almost every file. Filter that group by callbacks.
    needles = (LIFECYCLE["Def"] if mechanic == "defs" else ("Harmony",) if mechanic == "harmony"
               else BASES.get(mechanic) or CROSS_CUTTING[mechanic])
    cmd = ["rg", "--no-config", "--no-ignore", "-l", "-0", "-F", "-g", "*.cs",
           "-g", "!obj", "-g", "!bin", "-g", "!.git"]
    for needle in needles:
        cmd.extend(["-e", needle])
    proc = subprocess.run([*cmd, "."], cwd=root, capture_output=True, timeout=30)
    if proc.returncode not in (0, 1):
        raise OSError(os.fsdecode(proc.stderr).strip()[:300] or "source search failed")
    return sorted(root / os.fsdecode(name) for name in proc.stdout.split(b"\0") if name)


def examples(root, mechanic, uses=None, limit=3, *, interface=None, field=None, callback=None):
    root = root.expanduser().resolve()
    requested = list(dict.fromkeys([uses] if isinstance(uses, str) else uses or ()))
    scope = dict(root=str(root), mechanic=mechanic,
                 uses=requested[0] if len(requested) == 1 else requested or None)
    scope.update({key: value for key, value in (("interface", interface), ("field", field), ("callback", callback)) if value})
    if any(not action_role(action) for action in requested):
        return error(OP, "invalid_input", "Use a recognized action such as Reserve or JobMaker.MakeJob.", **scope)
    if field and not re.fullmatch(r"[A-Za-z_]\w*", field):
        return error(OP, "invalid_input", "Use a simple C# field identifier.", **scope)
    field_pattern = re.compile(r"\b" + re.escape(field) + r"\b") if field else None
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
        for cls in source_classes(body, signals=True, field=field_pattern):
            if not matches(cls, mechanic):
                continue
            bases = cls.get("base_types", [])
            if interface and not any(interface in (name, name.rsplit(".", 1)[-1])
                                     for name in (bases[1:] if cls["base"] in LIFECYCLE else bases)):
                continue
            declarations = [cb for cb in cls["callbacks"] if (not callback or cb["member"] == callback) and (
                mechanic in BASES or (cb["role"].startswith("harmony_") if mechanic == "harmony"
                                      else cb["member"] in CROSS_CUTTING[mechanic]))]
            callbacks = {cb["member"]: cb["line"] for cb in declarations}
            if not callbacks:
                continue
            sites = [site for site in cls.get("field_sites", []) if site["in"] in callbacks]
            if field and not sites:
                continue
            calls = [s for s in cls["steps"] if s.get("in") in callbacks]
            if mechanic == "scribe" and not any(s["role"] == "save_binding" for s in calls):
                continue
            if requested and not set(requested).issubset({s["action"] for s in calls}):
                continue
            if requested:
                calls = [s for s in calls if s["action"] in requested]
            # Repeated calls do not boost a class's rank.
            unique = {}
            for call in calls:
                unique.setdefault((call["in"], call["action"]), call)
            visible = list(unique.values())
            if requested:
                # Show one example of every requested action before repeated pairs.
                preferred = [next(s for s in visible if s["action"] == action) for action in requested]
                visible = preferred + [s for s in visible if s not in preferred]
            elif mechanic == "scribe":
                visible.sort(key=lambda s: s["role"] != "save_binding")
            action_limit = max(6, len(requested))
            row = dict(file=path.relative_to(root).as_posix(), line=cls["line"],
                       end_line=cls["end_line"],
                       name=cls["qualified"], base=cls["base"], callbacks=callbacks,
                       callback_declarations=declarations, actions=visible[:action_limit],
                       actions_omitted=max(0, len(unique) - action_limit))
            if sites:
                row["field_sites"] = sites[:6]
                row["field_sites_omitted"] = max(0, len(sites) - 6)
            roles = {s["role"] for s in calls}
            rank = (-min(len(roles), 4), -min(len(callbacks), 3), row["end_line"] - row["line"],
                    row["file"], row["line"], row["name"])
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
                    truncated=len(rows) < total or any(row["actions_omitted"] or row.get("field_sites_omitted") for row in rows),
                    warnings=warnings[:3], skipped_files=len(warnings), review=REVIEW[mechanic],
                    evidence=[row["evidence_id"] for row in rows],
                    unknowns=["Source matches only. Activation and execution are unverified."])


def main():
    parser = JsonArgumentParser(OP, description=__doc__)
    parser.add_argument("mechanic", choices=REVIEW)
    parser.add_argument("--in", dest="root", type=Path, default=decomp_dir(), help="source directory")
    parser.add_argument("--uses", action="append", help="require an exact action, repeat to require all")
    parser.add_argument("--interface", help="require a name in the C# base list, e.g. IExposable")
    parser.add_argument("--field", help="require an identifier inside a relevant callback")
    parser.add_argument("--callback", "--lifecycle", help="require an exact lifecycle callback name")
    parser.add_argument("--limit", type=int, choices=range(1, 11), default=3, metavar="1..10")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = examples(args.root, args.mechanic, args.uses, args.limit, interface=args.interface,
                      field=args.field, callback=args.callback)
    if args.json:
        return emit(report, 2 if report["status"] == "invalid_input" else None)
    print(f"{report['status']} in {report['root']} [source only]")
    for message in report["warnings"]:
        print(f"? {message}")
    for row in report["results"]:
        print(f"{row['file']}:{row['line']}  {row['name']} : {row['base']}")
        print("  " + ", ".join(f"{cb['member']}:{cb['line']} [{cb['role']}]" for cb in row["callback_declarations"]))
        for call in row["actions"]:
            target = call.get("job") or call.get("key") or call.get("target")
            suffix = " " + target[:80] if target else ""
            print(f"  {call['line']} {call['in']} -> {call['action']}{suffix} [{call['role']}]")
        for site in row.get("field_sites", []):
            print(f"  {site['line']} {site['in']} mentions {args.field}")
        if row["actions_omitted"]:
            print(f"  ... {row['actions_omitted']} more recognized actions")
    if len(report["results"]) < report.get("available", 0):
        print(f"Showing {len(report['results'])} of {report['available']} candidates.")
    if report["results"]:
        print("Review: " + report["review"])
    return 2 if report["status"] == "invalid_input" else int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
