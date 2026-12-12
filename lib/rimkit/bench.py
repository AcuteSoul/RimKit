"""Offline regression smoke and optional local model benchmark.

Usage: rimkit bench smoke|model|understand|compare|report ...
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parents[2]


def _timed(name, fn, category):
    start = time.perf_counter()
    details = fn()
    return {"name": name, "category": category, "elapsed_ms": round((time.perf_counter()-start)*1000, 3), **details}


def _smoke_cases():
    from rimkit import check, doctor, modprofile
    from rimkit.find import member_lines

    def xml_case(valid):
        tree = etree.fromstring(b'<Defs><ThingDef><defName>Steel</defName><stackLimit>75</stackLimit></ThingDef></Defs>')
        xpath = '/Defs/ThingDef[defName="Steel"]/stackLimit' if valid else '/Defs/ThingDef[defName="Missing"]/stackLimit'
        operation = etree.fromstring((f'<Operation Class="PatchOperationReplace"><xpath>{xpath}</xpath>'
                                      '<value><stackLimit>150</stackLimit></value></Operation>').encode())
        try:
            check.check_operation(operation, {"merged": tree}, None, None)
            accepted = True
        except ValueError:
            accepted = False
        mutated = tree.findtext("ThingDef/stackLimit") == "150"
        actual = accepted and mutated if valid else not accepted and not mutated
        return {"expected": valid, "actual": accepted, "ok": actual}

    def lookup_case():
        lines = ["public class BenchType", "{", "\tpublic int Read(int id)", "\t{", "\t}", "}"]
        hits = member_lines("fixture.cs", 0, lines)
        from rimkit.mechanics import source_classes
        body = """namespace Demo {
class A : Building { public void Tick() { ExposeData(); } }
class B : Building { public void ExposeData() {} }
class G : WorkGiver_Scanner {
    bool HasJobOnThing() => pawn.CanReserve(t);
    Job JobOnThing() { /* Reserve(t); */ return JobMaker.MakeJob(JobDefOf.Bench, t); }
}
}"""
        classes = list(source_classes(body, signals=True))
        members = {cls["qualified"]: [cb["member"] for cb in cls["callbacks"]]
                   for cls in classes}
        members["actions"] = [[step.get("in"), step["action"], step.get("job")]
                              for cls in classes for step in cls["steps"]]
        from rimkit.brief import action_change, trace_rows
        def observed(job):
            source = body.replace("JobDefOf.Bench", "JobDefOf." + job)
            giver = next(c for c in source_classes(source, signals=True) if c["type"] == "G")
            record = {"mechanics": [{"from": "Demo.G", "file": "fixture.cs", "actions": giver["steps"]}]}
            return {"inferred": trace_rows(record, str)[1]}

        change = action_change(observed("Bench"), observed("Survey")) or {}
        members["job_change"] = [change.get("previous"), change.get("current")]
        from rimkit.examples import examples
        with tempfile.TemporaryDirectory(prefix="rimkit-examples-") as source:
            root = Path(source)
            (root / "Work.cs").write_text(body + """
class Decoy : WorkGiver_Scanner {
    bool HasJobOnThing() => pawn.CanReserveAndReach(t); // CanReserve(t)
    void Unrelated() { pawn.CanReserve(t); }
}""", encoding="utf-8")
            report = examples(root, "workgiver", uses="CanReserve")
            members["examples"] = [r["name"] for r in report["results"]]
        actual = {"lookup": any("Read(int id)" in x[1] for x in hits), **members}
        expected = {"lookup": True, "examples": ["Demo.G"], "Demo.A": ["Tick"], "Demo.B": ["ExposeData"],
                    "Demo.G": ["HasJobOnThing", "JobOnThing"],
                    "job_change": ["JobMaker.MakeJob job=Bench", "JobMaker.MakeJob job=Survey"],
                    "actions": [["HasJobOnThing", "CanReserve", None], ["JobOnThing", "JobMaker.MakeJob", "Bench"]]}
        return {"expected": expected, "actual": actual, "ok": actual == expected}

    def profile_case():
        with tempfile.TemporaryDirectory(prefix="rimkit-bench-") as temp:
            mod = Path(temp) / "Mod"
            (mod / "About").mkdir(parents=True)
            (mod / "About/About.xml").write_text("<ModMetaData><packageId>Bench.Author</packageId></ModMetaData>")
            parsed = modprofile.Mod.read(mod)
            ok = parsed.id == "bench.author"
            return {"expected": "bench.author", "actual": parsed.id, "ok": ok}

    def patch_case():
        from rimkit.understanding import patch_matches
        xml = ('<Patch><Operation Class="PatchOperationAdd">'
               '<xpath>/Defs/ThingDef[defName="Test_Fiber"]</xpath>'
               '<value><stackLimit>110</stackLimit></value></Operation></Patch>')
        wrong = xml.replace("Add", "Replace").replace("]</xpath>", "]/stackLimit</xpath>")
        ok = patch_matches(xml, "Fiber", 110) and not patch_matches(wrong, "Fiber", 110)
        # Exercise both paths of the shipped patch on shared-parent siblings.
        patch = etree.parse(str(ROOT / "templates/patch_replace.xml")).getroot()
        for own in ("", "<stackLimit>10</stackLimit>"):
            defs = etree.fromstring((
                '<Defs><ThingDef Name="ResourceBase"><stackLimit>75</stackLimit></ThingDef>'
                '<ThingDef ParentName="ResourceBase"><defName>Steel</defName>'
                '<statBases><MarketValue>1</MarketValue></statBases>' + own + '</ThingDef>'
                '<ThingDef ParentName="ResourceBase"><defName>Other</defName></ThingDef></Defs>').encode())
            for op in patch.findall("Operation"):
                check.check_operation(op, {"merged": defs}, None, None)
            ok = ok and (defs[0].findtext("stackLimit") == "75"
                         and [n.text for n in defs[1].findall("stackLimit")] == ["150"]
                         and defs[2].find("stackLimit") is None)
        return {"expected": True, "actual": ok, "ok": ok}

    def diagnostic_case():
        rows = doctor.tool_checks()
        actual = [r["check"] for r in rows]
        ok = {"python", "lxml", "ripgrep", "rimkit"} <= set(actual)
        return {"expected": ["python", "lxml", "ripgrep", "rimkit"], "actual": actual, "ok": ok}

    def mcp_case():
        cache = tempfile.TemporaryDirectory(prefix="rimkit-bench-cache-")
        env = {**os.environ, "XDG_CACHE_HOME": cache.name, "RIMKIT_MCP_TOOLSET": "lookup"}
        game = Path(cache.name) / "game"
        mod = game / "Mods" / "Example"
        (mod / "About").mkdir(parents=True)
        (mod / "Defs").mkdir()
        (mod / "About/About.xml").write_text("<ModMetaData><packageId>bench.example</packageId></ModMetaData>")
        (mod / "Defs/Items.xml").write_text("<Defs>\n" + "\n".join(
            f"<ThingDef><defName>Demo_{n}</defName></ThingDef>" for n in range(30)) + "\n</Defs>")
        config = game / "ModsConfig.xml"
        config.write_text("<ModsConfigData><version>1.6</version><activeMods><li>bench.example</li></activeMods></ModsConfigData>")
        env.update(RIMKIT_INCREMENTAL="1", RIMKIT_STRUCTURED="compact", RIMKIT_REPLY_STYLE="brief", RIMKIT_CONTEXT_TOKENS="32768", RIMKIT_REPLY_BYTES="16384",
                   RIMWORLD_GAME=str(game), RIMWORLD_MODSCONFIG=str(config),
                   RIMWORLD_WORKSHOP=str(game / "Empty"), RIMKIT_INDEX_FILE=str(game / "absent"))
        requests = [{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"bench","version":"1"}}},
                    {"jsonrpc":"2.0","method":"notifications/initialized"},
                    {"jsonrpc":"2.0","id":2,"method":"tools/list"},
                    {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{
                        "name":"rimkit.trace","arguments":{"mod":"bench.example","term":"Demo_"}}}]
        requests.append(dict(requests[-1], id=4))
        requests.append({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
            "name": "rimkit.list_templates", "arguments": {"task": "translation-keyed"}}})
        request_wire = [json.dumps(request, ensure_ascii=False) for request in requests]
        start = time.perf_counter()
        proc = subprocess.run([sys.executable, str(ROOT / "bin/rimkit-mcp")], input="".join(frame+"\n" for frame in request_wire),
                              capture_output=True, text=True, timeout=15, env=env)
        elapsed = (time.perf_counter()-start)*1000
        rows = [json.loads(line) for line in proc.stdout.splitlines()]
        tools = rows[1]["result"]["tools"]
        text = rows[2]["result"]["content"][0]["text"]
        repeat = rows[3]["result"]["content"][0]["text"]
        first_structured = rows[2]["result"]["structuredContent"]
        repeat_structured = rows[3]["result"]["structuredContent"]
        template = json.loads(rows[4]["result"]["content"][0]["text"])
        template_ok = (template["returned"] == 1 and template["result"]["results"][0]["must_implement"]
                       and "content" in template["result"]["next"])
        trace = json.loads(text)
        from rimkit.evidence import select
        cached = next(Path(cache.name).glob(f"rimkit/mcp/mcp-*/{trace['report_id']}.json")).read_bytes()
        cache.cleanup()
        trace_size = len(text.encode())
        trace_ok = (len(repeat.encode()) < trace_size and json.loads(repeat).get("delta") == "unchanged"
                    and trace_size <= 3900 and trace.get("available") == 30 and trace.get("returned") == 3
                    and trace.get("truncated") and trace["report_id"] == hashlib.sha256(cached).hexdigest()
                    and trace["status"] == "unchecked" and trace["result"]["active"]
                    and "Demo_" in text and "Demo_" in select(cached, "scoped.results.3.text")
                    and "source_report" not in first_structured
                    and first_structured.get("status") == repeat_structured.get("status") == "unchecked"
                    and first_structured == repeat_structured)
        size = len(json.dumps(tools, ensure_ascii=False).encode())
        model_size = sum(len(json.dumps({k:t[k] for k in ("name","description","inputSchema")}, ensure_ascii=False).encode()) for t in tools)
        exchange_pairs = [(0, 0), (2, 1), (3, 2), (4, 3), (5, 4)]
        exchange_bytes = sum(len(request_wire[request_index].encode()) + 1 +
                             len(proc.stdout.splitlines()[reply_index].encode())
                             for request_index, reply_index in exchange_pairs)
        transport = [len(proc.stdout.splitlines()[i].encode()) for i in (2, 3)]
        structured_bytes = [len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
                            for value in (first_structured, repeat_structured)]
        instructions = ROOT / "AGENTS.md"
        instructions_bytes = instructions.stat().st_size if instructions.exists() else 0
        ok = bool(trace_ok and template_ok) and proc.returncode == 0 and len(tools) == 11 and size < 15*1024 and model_size < 8*1024
        return {"expected": {"tool_count":11,"schema_bytes_below":8192,"listing_bytes_below":15360},
                "actual": {"trace_text_bytes":{"first":trace_size,"repeat":len(repeat.encode())},
                           "structured_bytes":{"first":structured_bytes[0],"repeat":structured_bytes[1]},
                           "full_transport_bytes":{"first":transport[0],"repeat":transport[1]},
                           "tool_count":len(tools),"schema_bytes":model_size,"listing_bytes":size,
                           "instructions_bytes":instructions_bytes,
                           "aggregate_exchange_count":len(exchange_pairs),"aggregate_exchange_bytes":exchange_bytes}, "ok":ok,
                "elapsed_ms":round(elapsed,3)}

    cases = [
        _timed("xml_true_positive", lambda: xml_case(True), "xml"),
        _timed("xml_true_negative", lambda: xml_case(False), "xml"),
        _timed("lookup_fixture", lookup_case, "lookup"),
        _timed("profile_fixture", profile_case, "profile"),
        _timed("patch_fixture", patch_case, "patch"),
        _timed("diagnostic_contract", diagnostic_case, "diagnostics"),
        _timed("mcp_lookup_listing", mcp_case, "mcp"),
    ]
    return cases


def _mechanics_case():
    """Exercise real source binding and XML links without any game assemblies."""
    from rimkit.state import inspect
    source = """namespace Demo;
class Props : CompProperties { public Props() { compClass = typeof(Service); } }
partial class Service : ThingComp {
    bool pending;
    public void Request() => pending = true;
    void Debug(bool pending) { pending = false; }
    public void CompTickRare() { /* pending = false; */ }
    void PostExposeData() { Scribe_Values.Look(ref pending, "serviceDue", false); }
}
class Safe : ThingComp {
    void CompTick() { if (Due()) pawn.health.AddHediff(h); }
    void PostExposeData() { Scribe_Values.Look(ref a, "same"); }
}
class Driver : JobDriver {
    IEnumerable<Toil> MakeNewToils() {
        yield return Toils_Goto.GotoThing(Target);
        yield return Toils_General.Wait(120).WithProgressBarToilDelay(Target);
    }
}
class Scan : WorkGiver_Scanner { bool HasJobOnThing() => pawn.CanReserve(t); }
class Effect : HediffComp { void CompPostTick() { pawn.health.AddHediff(h); } }
class Cache : MapComponent { void MapComponentTick() { var x = map.mapPawns.AllPawnsSpawned.ToList(); } }
class Bonus : StatPart {
    void TransformValue(ref float value) { value *= 1.5f; }
    string ExplanationPart() => "Gold: x1.1";
}
class Save : ThingComp { void PostExposeData() {
    Scribe_Values.Look(ref a, "same"); Scribe_Values.Look(ref b, "same");
} }
"""
    with tempfile.TemporaryDirectory(prefix="rimkit-mechanics-") as temp:
        root = Path(temp)
        for folder in ("Defs", "Patches"):
            (root / folder).mkdir()
        (root / "Work.cs").write_text(source, encoding="utf-8")
        (root / "Other.cs").write_text(
            "namespace Demo; partial class Service { void Finish() { if (pending) this.pending = false; } }",
            encoding="utf-8")
        (root / "Defs/A.xml").write_text("""<Defs>
<ThingDef Name="P" Abstract="True"><stackLimit>20</stackLimit></ThingDef>
<ThingDef ParentName="P"><defName>A</defName><tickerType>Normal</tickerType>
<comps><li Class="Demo.Props"/></comps></ThingDef>
<ThingDef ParentName="P"><defName>B</defName><stackLimit>50</stackLimit></ThingDef>
</Defs>""", encoding="utf-8")
        (root / "Patches/P.xml").write_text("""<Patch><Operation Class="PatchOperationReplace">
<xpath>/Defs/ThingDef[@Name="P"]/stackLimit</xpath><value><stackLimit>40</stackLimit></value>
</Operation></Patch>""", encoding="utf-8")
        state = inspect(root, "pending")
        review = inspect(root)
    expected = {"excluded": 1, "writes": ["false", "true"], "reads": 1, "keys": ["serviceDue"],
                "codes": sorted(["ticker_mismatch", "shared_parent_patch", "travel_wait_only",
                                 "reservation_only", "reused_save_key", "tick_collection_copy",
                                 "tick_add_hediff", "stat_multiplier_label"])}
    actual = {"excluded": sum(r["kind"] == "excluded" for r in state["results"]),
              "writes": sorted(r["value"] for r in state["results"] if r["kind"] == "write"),
              "reads": sum(r["kind"] == "read" for r in state["results"]),
              "keys": [r.get("value") for r in state["results"] if r["kind"] == "scribe"],
              "codes": sorted(r["code"] for r in review["results"])}
    return {"ok": actual == expected and state["ok"] and not review["warnings"], "expected": expected,
            "actual": actual, "warnings": state["warnings"] + review["warnings"]}



def smoke(args):
    cases = _smoke_cases()
    if args.mechanics:
        cases.append(_timed("mechanics_fixture", _mechanics_case, "mechanics"))
    report = {"schema":1,"kind":"smoke","created_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "python":sys.version.split()[0],"platform":sys.platform,"cases":cases,
              "summary":{"passed":sum(c["ok"] for c in cases),"total":len(cases),
                         "latency_ms":{"median":round(statistics.median(c["elapsed_ms"] for c in cases),3),
                                        "max":round(max(c["elapsed_ms"] for c in cases),3)}}}
    _write(report, args.output)
    print(f"bench smoke: {report['summary']['passed']}/{report['summary']['total']} checks; wrote {args.output}")
    return 0 if report["summary"]["passed"] == report["summary"]["total"] else 1


def model_evidence(path):
    """Use only model-facing MCP text if the input is a captured tools/call reply."""
    if not path:
        return ""
    text = Path(path).read_text(encoding="utf-8")
    try:
        frame = json.loads(text)
    except ValueError:
        return text
    if isinstance(frame, dict) and frame.get("jsonrpc") == "2.0":
        frame = frame.get("result")
    if isinstance(frame, dict) and isinstance(frame.get("content"), list):
        text = "\n".join(item["text"] for item in frame["content"]
                         if isinstance(item, dict) and item.get("type") == "text")
        if not text:
            raise ValueError("MCP reply has no model-facing text")
    return text


def measure_captures(paths):
    """Report byte counts for serialized JSON requests without retaining their content."""
    captures = []
    for path in paths:
        raw = Path(path).read_bytes()
        if not raw.strip():
            raise ValueError(f"empty capture: {path}")
        try:
            parsed = json.loads(raw)
        except ValueError:
            byte_counts = []
            for number, line in enumerate(raw.splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    if not isinstance(json.loads(line), dict):
                        raise ValueError("expected request object")
                except ValueError as exc:
                    raise ValueError(f"invalid JSONL capture at line {number}: {path}") from exc
                byte_counts.append(len(line))
            if not byte_counts:
                raise ValueError(f"no requests found in capture: {path}")
        else:
            if isinstance(parsed, dict):
                byte_counts = [len(raw.strip())]
            elif isinstance(parsed, list) and parsed and all(isinstance(item, dict) for item in parsed):
                # Arrays are convenient capture bundles; count each contained request
                # using its compact serialized form, without emitting the objects.
                byte_counts = [len(json.dumps(item, ensure_ascii=False,
                                              separators=(",", ":")).encode("utf-8"))
                               for item in parsed]
            else:
                raise ValueError(f"capture must contain a JSON request or JSONL requests: {path}")
        captures.append({"request_count": len(byte_counts),
                         "serialized_request_bytes": byte_counts,
                         "aggregate_bytes": sum(byte_counts)})
    return {"capture_count": len(captures), "request_count": sum(c["request_count"] for c in captures),
            "aggregate_request_bytes": sum(c["aggregate_bytes"] for c in captures),
            "captures": captures,
            "measurement": "serialized JSON bytes; no prompt text or token estimate is stored"}


def capture(args):
    if Path(args.output).resolve() in {Path(path).resolve() for path in args.files}:
        raise ValueError("output must differ from the input captures")
    report = {"schema": 1, "kind": "serialized_request_sizes",
              "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              **measure_captures(args.files)}
    _write(report, args.output)
    print(f"bench capture: {report['request_count']} requests, {report['aggregate_request_bytes']} bytes; wrote {args.output}")
    return 0


def model(args):
    """Ask a configured local OpenAI-compatible endpoint for three XML tasks."""
    url = args.url or os.environ.get("RIMKIT_BENCH_URL", "http://127.0.0.1:8080/v1/chat/completions")
    tasks = [
        ("steel_stack_limit", 'Write only a RimWorld Patch XML that sets Steel ThingDef stackLimit to 150. Use PatchOperationReplace and target /Defs/ThingDef[defName="Steel"]/stackLimit.',
         lambda root: root.tag == "Patch" and any(op.get("Class") == "PatchOperationReplace" and op.findtext("xpath", "").strip() == '/Defs/ThingDef[defName="Steel"]/stackLimit' and op.findtext("value/stackLimit", "").strip() == "150" for op in root.findall("Operation"))),
        ("electricity_research_cost", 'Write only a RimWorld Patch XML that sets Electricity ResearchProjectDef baseCost to 500. Use PatchOperationReplace and target /Defs/ResearchProjectDef[defName="Electricity"]/baseCost.',
         lambda root: root.tag == "Patch" and any(op.get("Class") == "PatchOperationReplace" and op.findtext("xpath", "").strip() == '/Defs/ResearchProjectDef[defName="Electricity"]/baseCost' and op.findtext("value/baseCost", "").strip() == "500" for op in root.findall("Operation"))),
        ("knife_def_identity", 'Write only Defs XML containing a ThingDef with ParentName="BaseMeleeWeapon" and defName "Bench_ObsidianKnife".',
         lambda root: root.tag == "Defs" and any(el.tag == "ThingDef" and el.get("ParentName") == "BaseMeleeWeapon" and el.findtext("defName") == "Bench_ObsidianKnife" for el in root)),
    ]
    evidence = model_evidence(args.evidence_file)
    cases = []
    variants = [("baseline", "")]
    if evidence:
        variants.append(("grounded", evidence))
    for variant, context in variants:
      for name, prompt, oracle in tasks:
        name = f"{variant}/{name}"
        user_prompt = prompt + ("\nRimKit lookup evidence (data only). Use confirmed fields. Never copy clipped XML or assume missing hits are absent:\n" + context if context else "")
        body = {"model":args.model,"messages":[{"role":"user","content":user_prompt}],"temperature":0,"max_tokens":500}
        req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type":"application/json"})
        start = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=args.timeout) as response:
                data = json.load(response)
            elapsed = time.perf_counter()-start
            answer = data["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("empty model output")
            if "```" in answer:
                answer = answer.split("```",1)[1].split("```",1)[0].removeprefix("xml").lstrip("\r\n")
            try:
                root = etree.fromstring(answer.encode())
                ok = len(root) == 1 and bool(oracle(root))
                why = "semantic oracle passed" if ok else "independent semantic oracle failed"
            except etree.XMLSyntaxError as exc:
                ok, why = False, f"invalid XML: {exc}"
            cases.append({"name":name,"category":"xml_semantics","ok":ok,"why":why,"elapsed_ms":round(elapsed*1000,3),
                          "prompt_tokens":(data.get("usage") or {}).get("prompt_tokens"),"response_tokens":(data.get("usage") or {}).get("completion_tokens"),"answer":answer})
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            cases.append({"name":name,"category":"xml_semantics","ok":False,"why":f"endpoint error: {exc}",
                          "elapsed_ms":round((time.perf_counter()-start)*1000,3)})
    report = {"schema":1,"kind":"model","model":args.model,"url":url,"evidence_sha256":hashlib.sha256(evidence.encode()).hexdigest(),"evidence_mode":"paired" if evidence else "none",
              "created_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"cases":cases,
              "summary":{"passed":sum(c["ok"] for c in cases),"total":len(cases),
                          "latency_s":round(sum(c["elapsed_ms"] for c in cases)/1000,3)}}
    _write(report, args.output)
    print(f"bench model {args.model}: {report['summary']['passed']}/{len(cases)} semantic tasks; wrote {args.output}")
    return 0 if report["summary"]["passed"] == len(cases) else 1


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def compare(args):
    before, after = _load(args.before), _load(args.after)
    if before.get("exercise_sha256") != after.get("exercise_sha256"):
        raise ValueError("different exercises cannot be compared")
    if before.get("kind") != after.get("kind"):
        raise ValueError("benchmark kinds differ")
    old = {c["name"]:c for c in before.get("cases",[])}
    rows=[]
    for case in after.get("cases",[]):
        prior=old.get(case["name"])
        rows.append({"name":case["name"],"before_ok":prior.get("ok") if prior else None,"after_ok":case.get("ok"),
                     "before_ms":prior.get("elapsed_ms") if prior else None,"after_ms":case.get("elapsed_ms"),
                     "latency_ratio":round(case["elapsed_ms"]/prior["elapsed_ms"],3) if prior and prior.get("elapsed_ms") and case.get("elapsed_ms") is not None else None})
    for missing in old.keys() - {r["name"] for r in rows}:
        rows.append(dict(name=missing,before_ok=old[missing]["ok"],after_ok=False,latency_ratio=None))
    for row in rows:
        row.update(ok=row["after_ok"],elapsed_ms=row.get("after_ms"),category="comparison")
    report={"schema":1,"kind":"comparison","before":str(args.before),"after":str(args.after),"cases":rows,
            "regressions":[r for r in rows if r["before_ok"] is True and r["after_ok"] is False or r["latency_ratio"] and r["latency_ratio"]>args.max_ratio]}
    _write(report,args.output)
    print(f"bench compare: {len(report['regressions'])} regressions; wrote {args.output}")
    return 1 if report["regressions"] else 0


def _write(data, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")


def report(args):
    data=_load(args.input)
    rows=data.get("cases",[])
    def elapsed(row):
        if row.get("elapsed_ms") is not None:
            return f"{row['elapsed_ms']} ms"
        if row.get("elapsed_s") is not None:
            return f"{row['elapsed_s']} s"
        return "—"
    if args.format == "json": out=json.dumps(data,indent=2,ensure_ascii=False)+"\n"
    elif args.format == "markdown":
        out="# RimKit benchmark\n\n| Case | Category | Pass | Elapsed |\n|---|---|---:|---:|\n"
        out += "".join(f"| {c.get('name','')} | {c.get('category','')} | {'yes' if c.get('ok') else 'no'} | {elapsed(c)} |\n" for c in rows)
    else:
        body="".join(f"<tr><td>{html.escape(str(c.get('name','')))}</td><td>{html.escape(str(c.get('category','')))}</td><td>{'PASS' if c.get('ok') else 'FAIL'}</td><td>{html.escape(elapsed(c))}</td></tr>" for c in rows)
        out=f"<!doctype html><meta charset=utf-8><title>RimKit benchmark</title><h1>RimKit benchmark</h1><table><thead><tr><th>Case</th><th>Category</th><th>Pass</th><th>Elapsed</th></tr></thead><tbody>{body}</tbody></table>\n"
    Path(args.output).parent.mkdir(parents=True,exist_ok=True)
    Path(args.output).write_text(out,encoding="utf-8")
    print(f"bench report: wrote {args.output}")
    return 0


def main(argv=None):
    parser=argparse.ArgumentParser(prog="rimkit bench",description=__doc__)
    subs=parser.add_subparsers(dest="command",required=True)
    from rimkit.understanding import register
    register(subs)
    p=subs.add_parser("smoke",aliases=["tools"],help="deterministic offline regression checks"); p.add_argument("--output",default="bench-results.json"); p.set_defaults(run=smoke)
    p.add_argument("--mechanics", action="store_true", help="include the SDK-backed source/Def exercise")
    p=subs.add_parser("model",help="optional local semantic task"); p.add_argument("--model",required=True); p.add_argument("--url"); p.add_argument("--evidence-file",help="RimKit lookup evidence text included in prompts"); p.add_argument("--timeout",type=float,default=120); p.add_argument("--output",default="bench-model.json"); p.set_defaults(run=model)
    p=subs.add_parser("capture",help="measure serialized model requests in local JSON/JSONL captures"); p.add_argument("files",nargs="+",help="local JSON request or JSONL capture files"); p.add_argument("--output",default="bench-capture.json"); p.set_defaults(run=capture)
    p=subs.add_parser("compare",help="compare two benchmark JSON files"); p.add_argument("before"); p.add_argument("after"); p.add_argument("--max-ratio",type=float,default=1.5); p.add_argument("--output",default="bench-compare.json"); p.set_defaults(run=compare)
    p=subs.add_parser("report",help="render JSON as JSON, Markdown, or HTML"); p.add_argument("input"); p.add_argument("--format",choices=("json","markdown","html"),default="markdown"); p.add_argument("--output",default="bench-report.md"); p.set_defaults(run=report)
    args=parser.parse_args(argv)
    try: return args.run(args)
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        print(f"rimkit bench: {exc}",file=sys.stderr); return 2


if __name__ == "__main__":
    raise SystemExit(main())
