"""Build a read-only, evidence-backed task trace for a mod search."""

import json
import os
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


def xml_class_links(context, mod, term):
    """Return Def implementation links from active load folders only."""
    context_rows = context.get("results", [])
    details = context_rows[0] if context_rows and isinstance(context_rows[0], dict) else {}
    root = Path(details.get("root", mod)).expanduser()
    folders = details.get("load_folders", [])
    scopes = [root / folder for folder in folders] if folders else [root]
    if not any(scope.is_dir() for scope in scopes):
        return []
    links = []
    implementation_fields = {"class", "thingClass", "workerClass", "driverClass",
                             "jobDriverClass", "hediffClass", "compClass", "giverClass", "recipeWorkerClass"}
    paths = {}
    for scope in scopes:
        folder = scope / "Defs"
        for path in folder.rglob("*.xml"):
            paths.setdefault(path.relative_to(folder), path)
    for path in sorted(paths.values()):
        try:
            tree = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True))
        except (OSError, etree.XMLSyntaxError):
            continue
        for node in tree.getroot():
            name = (node.findtext("defName") or "").strip()
            if name != term:
                continue
            def_name_node = node.find("defName")
            links.append({"defName": name, "def_type": node.tag,
                          "file": str(path),
                          "line": def_name_node.sourceline if def_name_node is not None else node.sourceline,
                          "status": "exact_xml"})
            impls = []
            if node.get("Class"):
                impls.append(("/@Class", node.get("Class"), node.sourceline))
            for child in node.iter():
                if child is node:
                    continue
                if child.tag in implementation_fields and (child.text or "").strip():
                    impls.append((child.tag, (child.text or "").strip(), child.sourceline))
                if child.tag == "li" and child.get("Class"):
                    impls.append(("li/@Class", child.get("Class"), child.sourceline))
            for field, cls, line in impls:
                links.append({"defName": name, "def_type": node.tag,
                              "xml_field": field, "class": cls, "file": str(path),
                              "line": line, "status": "exact_xml"})
    return links


def source_bindings(context, links, term):
    """Match XML implementation names to local declarations; short names can collide."""
    from rimkit.mechanics import TYPE_DECL, LIFECYCLE, files, text
    wanted = {link["class"].split(".")[-1] for link in links if "class" in link}
    wanted.add(term.split(".")[0])
    candidates = []
    roots = context["results"][0].get("sources", []) if context["results"] else []
    for path in sorted({p for root in roots for p in files(Path(root), {".cs"})}):
        body = text(path)
        for match in TYPE_DECL.finditer(body):
            name, bases = match.groups()
            if name not in wanted:
                continue
            base = bases.split(",")[0].strip().split(".")[-1]
            candidates.append({"type": name, "base": base, "file": str(path),
                               "line": body.count("\n", 0, match.start()) + 1,
                               "review": list(LIFECYCLE.get(base, ()))})
    return candidates


def il_callers(context, mod, term):
    """Only incoming call edges from a fresh local index qualify as callers."""
    from rimkit.index import load_index
    rows = context.get("results", [])
    root = Path(rows[0]["root"]) if rows else Path(mod)
    path = Path(os.environ.get("RIMKIT_INDEX_FILE") or root / ".rimkit/index.json")
    if not path.is_file():
        return []
    try:
        index, status = load_index({"index": str(path)})
        if not index or status["status"] != "found":
            return []
        hits = []
        for edge in index.get("records", []):
            if (edge.get("source_kind") != "metadata_il" or edge.get("status") != "exact"
                    or edge.get("kind") != "calls"):
                continue
            target = edge["to"]
            name = target.get("type", "")
            member = target.get("member")
            if term in (member, name, f"{name}.{member}", f"{name.split('.')[-1]}.{member}"):
                hits.append({"from": edge["from"]["signature"], "to": target["signature"], "type": name,
                             "evidence_id": edge["evidence_id"]})
        return hits
    except (OSError, ValueError, KeyError, TypeError):
        return []


def main():
    args = [arg for arg in sys.argv[1:] if arg != "--json"]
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
    links = xml_class_links(context, mod, term)
    bindings = source_bindings(context, links, term)
    edges = il_callers(context, mod, term)
    unknowns = [
        "behavior owner was not established by an exact API lookup",
        "nearest working patch was not established",
        "invariant requires task-specific evidence",
        *context["unknowns"], *scoped["unknowns"],
    ]
    if not edges:
        unknowns.append("caller was not established by scoped text search or an available metadata IL graph")
    if edges:
        unknowns = [u for u in unknowns if not u.startswith(("caller ", "IL owner"))]
        unknowns.append("static IL calls do not establish execution in the game")
    checked = list(dict.fromkeys(context.get("checked_sources", []) + scoped.get("checked_sources", [])))
    ids = list(dict.fromkeys(context["evidence"] + scoped["evidence"]))
    ids.extend(e["evidence_id"] for e in edges)
    result = {
        "task": f"trace {mod} {term}",
        **{field: {"status": "UNKNOWN", "value": None} for field in
           ("possible_owner", "caller", "exact_api", "source_def_xml", "proposed_file")},
        **({"source_def_xml": {"status": "EXACT", "value": links}} if links else {}),
        **({"possible_owner": {"status": "STATIC_IL", "value": list(dict.fromkeys(
               edge["type"] for edge in edges if edge["type"]))},
            "caller": {"status": "STATIC_IL", "value": [edge.get("from") for edge in edges]}} if edges else {}),
        **({"possible_owner": {"status": "INFERRED", "value": bindings}} if bindings and not edges else {}),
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
    if "--json" not in sys.argv and sys.argv[0] == "rimkit trace":
        from rimkit.cli import print_trace
        print_trace(result, status, context["warnings"] + scoped["warnings"])
        return 1
    return emit(envelope(
        operation, status, results=[result], evidence=ids, unknowns=unknowns,
        warnings=context["warnings"] + scoped["warnings"], checked_sources=checked,
        truncated=context["truncated"] or scoped["truncated"] or len(matches) > len(examples),
        context=context, scoped=scoped))


if __name__ == "__main__":
    sys.exit(main())
