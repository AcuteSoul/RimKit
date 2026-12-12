"""Build a read-only, evidence-backed task trace for a mod search."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from lxml import etree

from rimkit.report import emit, envelope, error, validate_envelope


RWFIND = (Path(__file__).resolve().parents[2] / "bin" / "rwfind")


def lookup(operation, *args):
    try:
        result = subprocess.run(
            [sys.executable, str(RWFIND), "--json", *args],
            capture_output=True, text=True)
        payload = validate_envelope(json.loads(result.stdout))
        if (payload["operation"] != operation or (result.returncode == 0) != payload["ok"]
                or payload.get("command_exit_code", result.returncode) != result.returncode):
            raise ValueError("unexpected operation or exit status")
        return payload
    except (OSError, ValueError) as exc:
        return error(operation, "tool_failure", f"rimkit find {' '.join(args)}: {exc}")


def local_defs(context, issues):
    """Trace declarations through local raw XML. Profile patches are separate."""
    rows = context.get("results", [])
    if not rows:
        return etree.Element("Defs"), {}, {}
    root = Path(rows[0]["root"])
    paths = {}
    for scope in rows[0].get("load_folders", ["."]):
        folder = root / scope / "Defs"
        for path in sorted(folder.rglob("*.xml")):
            if not path.name.startswith("."):
                paths.setdefault(path.relative_to(folder), path)
    tree = etree.Element("Defs")
    sources = {}
    definitions = {}
    for path in paths.values():
        try:
            doc = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True))
        except (OSError, etree.XMLSyntaxError):
            issues.append(f"XML links incomplete: cannot read {path.name}")
            continue
        if doc.getroot().tag != "Defs":
            issues.append(f"XML links incomplete: {path.name} has no Defs root")
            continue
        for node in list(doc.getroot()):
            if not isinstance(node.tag, str):
                continue
            name = (node.findtext("defName") or "").strip()
            if node.get("Name") or name:
                sources[node] = str(path)
                tree.append(node)
            if name:
                definitions.setdefault((node.tag, name), []).append(node)
    return tree, sources, definitions


def declarations(node, name, tree, sources, inheritance, issues):
    from rimkit.effective import _ancestor_names
    from rimkit.flow import xml_steps
    links = []
    fields = {"class", "thingClass", "workerClass", "driverClass", "jobDriverClass",
              "hediffClass", "compClass", "giverClass", "recipeWorkerClass", "geneClass", "needClass", "abilityClass", "verbClass", "jobClass"}
    common = {"defName": name, "def_type": node.tag}
    links.append(dict(common, file=sources[node], line=node.find("defName").sourceline, status="exact_xml"))
    try:
        _ancestor_names(tree, node)
        resolved = inheritance.get(node)
    except (ValueError, RecursionError) as exc:
        issues.append(f"local inheritance unresolved: {exc}")
        resolved = node
    for child in resolved.iter():
        if child.tag in fields and (child.text or "").strip():
            field, cls = child.tag, child.text.strip()
        elif child.get("Class"):
            field, cls = ("/@Class" if child is resolved else child.tag + "/@Class"), child.get("Class")
        else:
            continue
        parent = inheritance.origin.get(child)
        source = inheritance.named[parent] if parent else node
        # Merged nodes can retain a parent line number after an override.
        # Locate the actual declaration in its original source document.
        original = next((el for el in source.iter() if el.tag == child.tag and
                         (el.get("Class") == cls if field.endswith("@Class")
                          else (el.text or "").strip() == cls)), None)
        links.append(dict(common, xml_field=field, **{"class": cls},
                          file=sources[source], line=original.sourceline if original is not None else None,
                          status="inherited_xml" if parent else "exact_xml",
                          **({"inherited_from": parent} if parent else {})))
    return links, list(xml_steps(resolved, name, inheritance, sources, node))


def trace_flow(context, term, issues):
    """Expand only typed local dependencies, never arbitrary XML string matches."""
    from rimkit.defschema import Inheritance
    from rimkit.mechanics import source_classes, files
    tree, sources, definitions = local_defs(context, issues)
    inheritance = Inheritance(tree)
    roots = context["results"][0].get("sources", []) if context["results"] else []
    paths = sorted({p for root in roots for p in files(Path(root), {".cs"})})
    classes, pending, visited = {}, [], set()
    links, bindings, steps = [], [], []
    selected = [key for key in definitions if key[1] == term]
    for key in selected:
        pending.append(("def", key, 0))
    if not selected:
        pending.append(("class", term, 0))
        if "." in term:
            pending.append(("class", term.rpartition(".")[0], 0))

    # Cheap prefilter for large mods. Parse only files declaring a reachable
    # class, even when a driver lives in a separate file from its giver.
    candidates_by_type, parsed = {}, set()
    for path in paths:
        try:
            body = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            issues.append(f"source unavailable: {path.name}")
            continue
        for short in set(re.findall(r"\bclass\s+(\w+)", body)):
            candidates_by_type.setdefault(short, []).append((path, body))

    def candidates(name):
        short = name.split(".")[-1]
        for path, body in candidates_by_type.get(short, ()):
            if path in parsed:
                continue
            parsed.add(path)
            for cls in source_classes(body, signals=True):
                classes.setdefault(cls["type"], []).append(dict(cls, file=str(path)))
        return [row for row in classes.get(short, ()) if name in (short, row["qualified"])]

    # Def -> giver -> JobDef -> driver, or Def -> props -> comp.
    while pending and len(visited) < 32:
        kind, key, depth = pending.pop(0)
        if (kind, key) in visited:
            continue
        visited.add((kind, key))
        if kind == "def":
            nodes = definitions.get(key, [])
            if len(nodes) > 1:
                issues.append(f"multiple local Defs named {key[0]}/{key[1]}; cannot follow unique owner")
                continue
            if not nodes:
                continue
            rows, refs = declarations(nodes[0], key[1], tree, sources, inheritance, issues)
            links.extend(rows)
            for row in rows:
                if row.get("class"):
                    pending.append(("class", row["class"].split(",")[0].strip(), depth + 1))
            for ref in refs:
                target = tuple(ref["to"].split("/", 1))
                ref["local"] = target in definitions
                steps.append(ref)
                if ref["local"] and depth < 2:
                    pending.append(("def", target, depth + 1))
        else:
            matches = candidates(key)
            if len({c["qualified"] for c in matches}) > 1:
                issues.append(f"ambiguous short type {key}; use a namespace-qualified class")
                continue
            for cls in matches:
                if not cls["base"] and not cls["callbacks"] and not selected:
                    continue
                binding = {k: v for k, v in cls.items() if k != "steps"}
                if binding in bindings:
                    continue
                bindings.append(binding)
                signals = cls["steps"]
                if signals:
                    steps.append({"from": cls["qualified"], "status": "INFERRED",
                                  "file": cls["file"], "actions": signals})
                for signal in signals:
                    if signal.get("job"):
                        target = ("JobDef", signal["job"])
                        signal["local"] = target in definitions
                        if depth < 3 and signal["local"]:
                            pending.append(("def", target, depth + 1))
                    if signal.get("target") and depth < 3:
                        pending.append(("class", signal["target"], depth + 1))
    if pending:
        issues.append("mechanics traversal capped at 32 nodes; narrow the trace")
    return links, bindings, steps


def call_edges(context, term, links, bindings, issues):
    """Follow incoming and outgoing static calls for the matched callbacks."""
    from rimkit.index import load_index
    rows = context.get("results", [])
    if not rows:
        return []
    root = Path(rows[0]["root"])
    path = Path(os.environ.get("RIMKIT_INDEX_FILE") or root / ".rimkit/index.json")
    if not path.is_file():
        return []
    try:
        index, status = load_index({"index": str(path)})
        if not index or status["status"] != "found" or not index.get("manifest"):
            issues.append("IL index stale or missing input hashes; rebuild before tracing calls")
            return []
        if links and any(note.startswith(("ambiguous short type", "multiple local Defs")) for note in issues):
            return []
        callbacks = {(cls["qualified"], cb["member"]) for cls in bindings for cb in cls["callbacks"]}
        def matches(identity):
            name, member = identity["type"], identity["member"]
            if links:
                return (name, member) in callbacks
            return term in (member, name, f"{name}.{member}", f"{name.split('.')[-1]}.{member}")

        # Resolve all matching methods in one pass. A virtual call to a base
        # slot is evidence of a possible receiver, never a direct caller.
        from rimkit.relations import RelationGraph, method_id
        graph = RelationGraph(index)
        targets = [method_id(row) for methods in graph.methods.values() for row in methods if matches(row)]
        if targets:
            records = graph.follow(targets, ("callers", "callees"))
        else:
            # API references can still be present when the target assembly is
            # outside the index. Only expose explicit matching call sites.
            records = (dict(edge, direction="incoming" if matches(edge["to"]) else "outgoing")
                       for edge in graph.calls if matches(edge["to"]) or matches(edge["from"]))
        hits = []
        for edge in records:
            src, dst = edge["from"], edge["to"]
            incoming = edge["direction"] == "incoming"
            target = edge.get("dispatch_target")
            hit = {"from": src["signature"], "to": dst["signature"],
                   "type": (target or (dst if incoming else src))["type"],
                   "direction": edge["direction"], "evidence_id": edge["evidence_id"],
                   "status": {"exact": "STATIC_IL", "possible": "POSSIBLE_DISPATCH",
                              "unresolved": "UNRESOLVED"}[edge["status"]]}
            if target:
                hit["dispatch_target"] = target["signature"]
            hits.append(hit)
        if any(hit["status"] != "STATIC_IL" for hit in hits):
            issues.append("possible dispatch and unresolved calls require receiver or target verification")
        return sorted(hits, key=lambda hit: (hit["status"] != "STATIC_IL", hit["direction"] != "incoming"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        issues.append("unreadable IL index; rebuild before tracing calls")
        return []


def main():
    short = "--compact" in sys.argv[1:]
    args = [arg for arg in sys.argv[1:] if arg not in ("--json", "--compact")]
    if short and "--json" in sys.argv[1:]:
        return emit(error("rimcode.trace", "invalid_input", "choose --compact or --json"), 2)
    operation = "rimcode.trace"
    if len(args) != 3 or args[0] != "trace" or not all(arg.strip() for arg in args[1:]):
        if "--json" not in sys.argv[1:]:
            print("usage: rimkit trace MOD TERM", file=sys.stderr)
        return emit(error(operation, "invalid_input", "usage: rimkit trace MOD TERM"), 2)
    mod, term = args[1:]
    context = lookup("rwfind.context", "--context", mod)
    scoped = lookup("rwfind.scoped", "--in", mod, "-s", term)
    # Ripgrep can return the same evidence through overlapping source roots.
    # Keep one row per physical source location and bias toward a short, useful
    # example list rather than repeating the same snippet in the trace.
    matches = []
    seen = set()
    for row in scoped["results"]:
        key = (row.get("file"), row.get("line"), row.get("text"))
        if key in seen:
            continue
        seen.add(key)
        matches.append(row)
    xml_examples = [row for row in matches if row.get("source_kind") == "mod_xml"]
    cs_examples = [row for row in matches if row.get("source_kind") == "mod_source"]
    # Keep both kinds of evidence visible in the first three compact hits.
    examples = cs_examples[:1] + xml_examples[:1] + cs_examples[1:3] + xml_examples[1:3]
    unknowns = []
    links, bindings, steps = trace_flow(context, term, unknowns)
    edges = call_edges(context, term, links, bindings, unknowns)
    callers = list(dict.fromkeys(edge["from"] for edge in edges if edge["direction"] == "incoming" and edge["status"] == "STATIC_IL"))
    if links:
        unknowns.append("local XML before patches; use --effective for profile replay")
    if edges:
        unknowns.append("static IL calls do not establish execution in the game")
    if not callers:
        unknowns.append("caller was not established by scoped text search or an available metadata IL graph")
    unknowns.extend([*context["unknowns"], *scoped["unknowns"],
                     "behavior owner was not established by an exact API lookup",
                     "nearest working patch was not established", "invariant requires task-specific evidence"])
    checked = list(dict.fromkeys(context.get("checked_sources", []) + scoped.get("checked_sources", [])))
    ids = list(dict.fromkeys(context["evidence"] + scoped["evidence"]))
    ids.extend(e["evidence_id"] for e in edges)
    result = {
        "task": f"trace {mod} {term}",
        **{field: {"status": "UNKNOWN", "value": None} for field in
           ("possible_owner", "caller", "exact_api", "source_def_xml", "proposed_file")},
        **({"source_def_xml": {"status": "EXACT", "value": [row for row in links
                                                            if row["status"] == "exact_xml"]}} if links else {}),
        **({"caller": {"status": "STATIC_IL", "value": callers}} if callers else {}),
        **({"possible_owner": {"status": "INFERRED", "value": bindings}} if bindings else {}),
        "mechanics": steps,
        "il_edges": edges,
        "xml_class_links": links,
        "nearest_example": examples,
        "example_sources": {"csharp": len(cs_examples), "xml": len(xml_examples)},
        "required_checks": ["rwcheck", "rwtest"],
        "checked_sources": checked,
        "evidence_ids": ids,
        "evidence": {"context": context["results"], "scoped": matches},
        "unknowns": unknowns,
    }
    status = next((report["status"] for report in (context, scoped) if not report["ok"]), "unchecked")
    if status == "not_found" and context["ok"] and (links or bindings or edges):
        status = "unchecked"
    if not short and "--json" not in sys.argv and sys.argv[0] == "rimkit trace":
        from rimkit.cli import print_trace
        print_trace(result, status, context["warnings"] + scoped["warnings"])
        return 1
    report = envelope(
        operation, status, results=[result], evidence=ids, unknowns=unknowns,
        warnings=context["warnings"] + scoped["warnings"], checked_sources=checked,
        truncated=context["truncated"] or scoped["truncated"] or len(matches) > len(examples),
        context=context, scoped=scoped)
    if short:
        from rimkit.compact import compact, safe_json
        from rimkit.evidence import cache_root, save_report
        report["command_exit_code"] = int(not report["ok"])
        _, key = save_report(cache_root() / "mcp-trace", json.dumps(report))
        view = compact(dict(report, result=report, operation="rimkit.trace", report_id=key))
        print(safe_json(view))
        return report["command_exit_code"]
    return emit(report)


if __name__ == "__main__":
    sys.exit(main())
