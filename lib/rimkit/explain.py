"""Explain one RimWorld mechanic and check its API anchors against local DLL metadata."""

from pathlib import Path
import subprocess

from rimkit.report import JsonArgumentParser, emit, envelope, provenance, with_evidence

OP = "rimkit.explain"

# These are authored explanations for RimWorld 1.6. Metadata answers which
# declarations exist in the selected DLL, independently of these explanations.
TOPICS = {
    "reservations": (
        "A work scan can probe reachability and reservation eligibility. The job driver attempts the reservation in TryMakePreToilReservations and handles failure before the toils run.",
        "Check the same target, stack count and maximum pawns at both sites. Verify the failure and cleanup paths in the driver.",
        ("Verse.AI.ReservationUtility.CanReserve", "Verse.AI.ReservationUtility.Reserve",
         "Verse.AI.JobDriver.TryMakePreToilReservations"),
        "rimkit examples jobs --uses Reserve",
    ),
    "job-lifecycle": (
        "A work giver or think node selects a job. Its JobDef selects the JobDriver, which reserves targets and builds toils with movement, waits, effects and failure conditions.",
        "Follow JobMaker.MakeJob to the JobDef and read the final successful toil. Check interruption alongside normal completion.",
        ("Verse.AI.JobMaker.MakeJob", "Verse.AI.JobDriver.MakeNewToils", "Verse.AI.JobDriver.EndJobWith"),
        "rimkit examples jobs --callback MakeNewToils",
    ),
    "scribe": (
        "An ExposeData callback participates in save and load phases. Choose a Scribe helper for the value, cross-reference or owned object, and keep the serialized label and defaults compatible.",
        "Check base saves, cross-reference resolution and PostLoadInit before using restored objects. Exercise a save/reload with old and current data.",
        ("Verse.IExposable.ExposeData", "Verse.Scribe_Values.Look", "Verse.Scribe_References.Look", "Verse.LoadSaveMode.PostLoadInit"),
        "rimkit examples scribe --interface IExposable",
    ),
    "ticking": (
        "A Thing's tickerType controls its scheduled ticking. Inspect the owning thing's dispatch to components. Needs, hediffs and game or map components have separate update paths.",
        "Check frequency and lifecycle ownership before adding per-tick work. Inspect actual dispatch for interval, rare and long callbacks.",
        ("Verse.ThingDef.tickerType", "Verse.ThingComp.CompTick", "Verse.ThingComp.CompTickRare", "Verse.ThingComp.CompTickLong"),
        "rimkit examples ticks --uses IsHashIntervalTick",
    ),
    "def-inheritance": (
        "Raw Def XML is patched before inheritance. Named parents supply inherited values. A child can add its own value even when the effective Def already has one from a parent.",
        "Check whether the field exists on the raw child when choosing Add or Replace. Inspect sibling impact before editing a shared parent.",
        ("Verse.XmlInheritance", "Verse.Def.ResolveReferences"),
        "rimkit find -d DEF --effective --mod DIR",
    ),
    "thinktree": (
        "A pawn's think tree runs nodes to select jobs. The tree structure and node order determine which conditions and job givers participate.",
        "Find the tree assignment and the XML node path. Check which condition gates the job giver and how the node reports failure.",
        ("Verse.AI.ThinkNode.TryIssueJobPackage", "Verse.AI.ThinkNode_JobGiver.TryGiveJob"),
        "rimkit examples thinktree",
    ),
    "harmony": (
        "Harmony registers patches against a selected target overload. Prefixes and postfixes receive injected arguments according to their signatures and the target method.",
        "Confirm the exact target overload and patch argument kinds. Check whether a prefix can suppress the original call and review nearby patches on that target.",
        ("HarmonyLib.Harmony.PatchAll", "HarmonyLib.AccessTools.Method"),
        "rimkit check harmony DIR",
    ),
}


def _assembly(topic):
    if topic == "harmony":
        from rimkit.check import harmony_dll
        return harmony_dll()
    from rimkit.env import environment
    return environment().managed_dir / "Assembly-CSharp.dll"


def explain(topic, dll=None):
    from rimkit import typeindex

    summary, review, anchors, next_command = TOPICS[topic]
    result = dict(topic=topic, guidance_status="authored", game_series="1.6", summary=summary,
                  review=review, next_command=next_command, anchors=[])
    issues = ["Metadata proves declarations only. Dispatch, patch order and gameplay remain unverified."]
    warnings = []
    index = None
    try:
        dll = dll or _assembly(topic)
        if dll is None or not Path(dll).expanduser().is_file():
            warnings.append(f"Local DLL unavailable{f' ({dll})' if dll else ''}. Pass --dll or check rimkit doctor.")
        else:
            index = typeindex.load(Path(dll).expanduser())
    except (OSError, ValueError, typeindex.IndexUnavailable, subprocess.TimeoutExpired) as exc:
        warnings.append(f"Local DLL metadata unavailable: {exc}")
    if not index:
        result["anchors"] = [{"query": query, "status": "unchecked"} for query in anchors]
        result["metadata_status"] = "unchecked"
        return envelope(OP, "unchecked", results=[result], warnings=warnings, unknowns=issues)

    types = {row["name"]: row for row in index["types"]}
    origin = provenance(OP, "pe_metadata", index["assembly"], index["assembly_sha256"])
    evidence = []
    for query in anchors:
        owner, _, member = query.rpartition(".")
        if query in types:
            declaration = types[query]
            matches = [{"kind": "type", "signature": typeindex.type_declaration(declaration),
                        "metadata_token": declaration.get("metadata_token")}]
        else:
            matches = [row for row in typeindex.members(types[owner], include_all=True)
                       if row["name"] == member] if owner in types else []
        row = dict(query=query, status="exact_metadata" if matches else "not_found")
        if matches:
            row.update(declarations=matches[:2], declaration_count=len(matches))
            row = with_evidence(row, origin)
            evidence.append(row["evidence_id"])
        result["anchors"].append(row)
    result["metadata_status"] = "complete" if len(evidence) == len(anchors) else "partial" if evidence else "not_found"
    return envelope(OP, "found" if evidence else "unchecked", results=[result], evidence=evidence,
                    warnings=warnings, unknowns=issues,
                    truncated=any(row.get("declaration_count", 0) > 2 for row in result["anchors"]))


def main():
    parser = JsonArgumentParser(OP, description=__doc__)
    parser.add_argument("topic", choices=TOPICS)
    parser.add_argument("--dll", type=Path, help="check this DLL instead of the installed assembly")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = explain(args.topic, args.dll)
    if args.json:
        return emit(report)
    result = report["results"][0]
    print(result["summary"])
    print(result["review"])
    print(f"Local metadata [{result['metadata_status']}]")
    for row in result["anchors"]:
        print(f"  {row['query']} [{row['status']}]")
        for declaration in row.get("declarations", []):
            print(f"    {declaration['signature']}")
        if row.get("declaration_count", 0) > 2:
            print(f"    Showing 2 of {row['declaration_count']} declarations")
    for message in report["warnings"] + report["unknowns"]:
        print(f"  {message}")
    print(f"Next  {result['next_command']}")
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
