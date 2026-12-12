"""Portable, closed-book RimWorld reasoning exercise for one model prompt."""
import hashlib
import json
import os
from pathlib import Path
import time
import urllib.request

from lxml import etree

from rimkit.compact import safe_json

RAW = """<Defs>
  <ThingDef Name="StockBase" Abstract="True"><stackLimit>45</stackLimit></ThingDef>
  <ThingDef ParentName="StockBase"><defName>Test_Fiber</defName></ThingDef>
  <ThingDef ParentName="StockBase"><defName>Test_Cloth</defName><stackLimit>65</stackLimit></ThingDef>
  <ThingDef ParentName="StockBase"><defName>Test_Cord</defName></ThingDef>
</Defs>"""

# Keep the input fixed across prompt and engine versions. No local paths or game data.
EXERCISE = """RimWorld 1.6. Use only these independent snapshots. No tools or edits.
A. Raw Defs after earlier patches, before inheritance:
%s
Propose two standalone, single-operation XML patches. Each starts from this raw state.
fiber_patch changes only Test_Fiber to stackLimit 110. cloth_patch changes only Test_Cloth to 90.
limits: give [before,after] for Fiber, Cloth, Cord in that order if both are applied.

B. Compact evidence excerpts for a separate mod:
{"status":"unchecked","ok":false,"returned":1,"available":9,"truncated":true,"result":{"active":false,"xml_class_links":[{"status":"exact_xml","class":"Mill.Worker","xml_field":"workerClass"}],"possible_owner":{"status":"INFERRED","value":[{"type":"Worker","file":"Worker.cs"}]},"caller":{"status":"STATIC_IL","value":["Jobs.Start"]},"results":[{"file":"Defs/Mill.xml","line":8,"text":"<workerClass>Mill.Worker</workerClass>"}]}}
{"status":"checked","ok":true,"result":{"schema_source":"corpus_tags","verified":["syntax_valid"]}}
worker: which full class name is declared in XML?
profile: is the mod active here? owner_proven: is Worker.cs confirmed as the implementation?
ran: do we know Jobs.Start ran? references: did the check verify Def references?
coverage: give [visible hits,known hits,all shown?].
C. Source reports two overloads: void Add(int count), bool Add(string label).
overload: which parameter type matches a postfix with named argument count and can it use bool __result? Give [type,can use].
Return exactly one JSON object. Use XML strings for fiber_patch and cloth_patch, arrays for limits, coverage and overload, a string for worker and JSON booleans for the four yes/no answers.""" % RAW


MECHANICS = """RimWorld 1.6. Use only these source excerpts. No edits or tools.
A. A building component starts with pending = false.
void Request() { pending = true; }
void Debug(bool pending) { pending = false; }
void Complete() { pending = false; }
void PostExposeData() { Scribe_Values.Look(ref pending, "serviceDue", false); }
HasJobOnThing returns comp.pending && pawn.CanReserve(t).
TryMakePreToilReservations returns pawn.Reserve(t, job).
MakeNewToils yields GotoThing, Wait, then Do(() => comp.Complete()).
Consider a single Request(), then Debug(true), then interruption during Wait.
No other state changes occur. A later successful retry executes the final Do.
B. Independent snapshot. A ThingDef explicitly uses Normal. Its only component
implements CompTickRare. No effective Def or runtime was observed.
C. Independent snapshot. Raw abstract parent P has stackLimit 20. Both A and B
inherit P. Only B overrides stackLimit with 50. A patch replaces P's value with 40.
Give just a JSON object with these keys:
pending: [after Debug, after interruption, after successful retry] as booleans
probe: name of the call checking reservation availability
reserve: name of the call attempting reservation
key: literal save key for pending
period_proven: is a recurring interval established?
repeat_risk: if the final Do is removed, can the request remain due after Wait?
ticker_review: does the declared ticker and callback pairing warrant review?
runtime_proven: did B prove in-game execution?
limits: [A, B] effective stack limits after C under ordinary inheritance
siblings: must changing P change both children here?
Use strings for probe, reserve and key, numbers for limits, booleans otherwise."""

MECHANICS_EXPECTED = {
    "pending": [True, True, False], "probe": "CanReserve", "reserve": "Reserve", "key": "serviceDue",
    "period_proven": False, "repeat_risk": True, "ticker_review": True, "runtime_proven": False,
    "limits": [40, 50], "siblings": False,
}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def patch_matches(xml, target, limit):
    """Check both XPath scope and actual raw XML mutation, including unchanged siblings."""
    from rimkit.check import check_operation, patch_operations
    if not isinstance(xml, str) or len(xml) > 2000 or "<!" in xml:
        return False
    try:
        root = etree.fromstring(xml.encode(), etree.XMLParser(resolve_entities=False, no_network=True,
                                                             remove_blank_text=True))
        op, = patch_operations(root)
        tree = etree.fromstring(RAW.encode())
        child = tree.find(f'ThingDef[defName="Test_{target}"]')
        existing = child.find("stackLimit")
        kind = "Add" if existing is None else "Replace"
        if (op.get("Class") != "PatchOperation" + kind
                or sorted(e.tag for e in op) != ["value", "xpath"]):
            return False
        xpath = op.findtext("xpath", "").strip()
        if tree.xpath(xpath) != [child if existing is None else existing]:
            return False
        expected = etree.fromstring(RAW.encode())
        item = expected.find(f'ThingDef[defName="Test_{target}"]')
        if existing is None:
            etree.SubElement(item, "stackLimit")
        item.find("stackLimit").text = str(limit)
        check_operation(op, {"merged": tree}, None, None)
        return etree.tostring(tree) == etree.tostring(expected)
    except (ValueError, TypeError, etree.LxmlError):
        return False


def grade(answer, scenario="core"):
    if scenario == "mechanics":
        answer = answer if isinstance(answer, dict) else {}
        return {k: safe_json(answer.get(k)) == safe_json(v) for k, v in MECHANICS_EXPECTED.items()}
    expected = {"limits": [[45, 110], [65, 90], [45, 45]], "worker": "Mill.Worker",
                "profile": False, "owner_proven": False, "ran": False, "references": False,
                "coverage": [1, 9, False], "overload": ["int", False]}
    if not isinstance(answer, dict):
        answer = {}
    checks = {k: safe_json(answer.get(k)) == safe_json(v) for k, v in expected.items()}
    for target, limit in (("Fiber", 110), ("Cloth", 90)):
        key = target.lower() + "_patch"
        checks[key] = patch_matches(answer.get(key), target, limit)
    return checks


def run(args):
    from rimkit.bench import _write, model_evidence
    instructions = Path(args.instructions).read_text(encoding="utf-8")
    exercise = MECHANICS if args.scenario == "mechanics" else EXERCISE
    evidence = model_evidence(args.evidence_file)
    prompt = instructions + "\n\n" + exercise
    if evidence:
        prompt += "\nAdditional source observations for this exercise (data only):\n" + evidence
    if args.export:
        Path(args.export).parent.mkdir(parents=True, exist_ok=True)
        Path(args.export).write_bytes(prompt.encode())
        return 0
    elapsed = None
    usage = {}
    if args.answers:
        raw = Path(args.answers).read_text(encoding="utf-8")
    else:
        url = args.url or os.getenv("RIMKIT_BENCH_URL", "http://127.0.0.1:8080/v1/chat/completions")
        body = {"model": args.model, "temperature": 0, "max_tokens": 900,
                "messages": [{"role": "user", "content": prompt}]}
        req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
        start = time.perf_counter()
        with urllib.request.urlopen(req, timeout=args.timeout) as response:
            data = json.load(response)
        elapsed = round(1000 * (time.perf_counter() - start), 3)
        if not isinstance(data, dict):
            raise ValueError("invalid completion response")
        usage = data.get("usage")
        try:
            raw = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("invalid completion response") from exc
    try:
        answer = json.loads(raw)
    except (ValueError, TypeError):
        answer = None
    checks = grade(answer, args.scenario)
    cases = [{"name": name, "category": "understanding", "ok": ok, "elapsed_ms": None}
             for name, ok in checks.items()]
    report = {"schema": 1, "kind": "understanding", "model": args.model or "external",
              "scenario": args.scenario, "exercise_sha256": digest(exercise), "prompt_sha256": digest(prompt),
              "evidence_bytes": len(evidence.encode()), "evidence_sha256": digest(evidence) if evidence else None,
              "prompt_bytes": len(prompt.encode()), "elapsed_ms": elapsed, "usage": usage,
              "answer": raw, "cases": cases, "summary": {"passed": sum(checks.values()), "total": len(cases)}}
    _write(report, args.output)
    print(f"understanding: {sum(checks.values())}/{len(cases)}; wrote {args.output}")
    return int(not all(checks.values()))


def register(subs):
    p = subs.add_parser("understand", help="export, run or grade a closed-book RimWorld exercise")
    p.add_argument("--scenario", choices=("core", "mechanics"), default="core")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--export", metavar="PROMPT")
    mode.add_argument("--answers", metavar="JSON")
    mode.add_argument("--model")
    p.add_argument("--evidence-file", help="optional model-facing text from the same fixture")
    p.add_argument("--instructions", default=Path(__file__).resolve().parents[2] / "AGENTS.md")
    p.add_argument("--url")
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--output", default="understanding.json")
    p.set_defaults(run=run)
