"""Deterministic, bounded fact indexes for RimWorld 1.6.

This module intentionally consumes exact files and reports unknown or inferred
facts explicitly.  It does not perform semantic retrieval or create runtime
claims.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from rimkit.report import envelope, error, file_hash, provenance, with_evidence
from rimkit import env as rwenv

SCHEMA = 1
INDEX_SCHEMA = 1
MAX_FILES = 64
MAX_MATCHES = 128
MAX_EXCERPT_LINES = 12
MAX_BYTES = 128 * 1024
ALLOWED_LOCAL_SUFFIXES = {".cs", ".xml"}


def digest_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def evidence(operation, kind, path, raw, **extra):
    return with_evidence(
        {"source_path": str(Path(path).resolve()), **extra},
        provenance(operation, kind, path, digest_bytes(raw), **extra),
    )


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def manifest(paths):
    rows = []
    for value in paths:
        path = Path(value).expanduser().resolve()
        if path.is_file():
            rows.append({"path": str(path), "sha256": file_hash(path)})
    return rows


def freshness(index, paths=()):
    if not isinstance(index, dict) or index.get("schema") != INDEX_SCHEMA:
        return "stale_index"
    expected = {row["path"]: row["sha256"] for row in index.get("manifest", [])}
    current = {row["path"]: row["sha256"] for row in manifest(paths or expected)}
    return "found" if current == expected else "stale_index"


def method_signature(type_name, row):
    parameters = row.get("parameter_types", row.get("parameters", []))
    if not isinstance(parameters, list):
        parameters = []
    return "{} {}.{}{}({})".format(
        row.get("return_type", "System.Void"), type_name,
        row.get("name", row.get("member", "")),
        "`" + str(row.get("generic_arity", 0)) if row.get("generic_arity", 0) else "",
        ", ".join(parameters),
    )


def exact_index(request):
    paths = list(request.get("assemblies", []))
    dependencies = []
    records = []
    unknowns = []
    for value in paths:
        path = Path(value).expanduser().resolve()
        if not path.is_file():
            unknowns.append("assembly missing: " + str(path))
            continue
        raw = path.read_bytes()
        digest = digest_bytes(raw)
        try:
            scratch = rwenv.scratch_root(create=True)
            with tempfile.NamedTemporaryFile(
                    prefix="rimkit-pe-", suffix=".json",
                    dir=str(scratch),
                    delete=False) as stream:
                temporary = stream.name
            proc = subprocess.run(
                [sys.executable, str((Path(__file__).resolve().parents[2] / "bin" / "rwpeindex.py")),
                 "build", str(path), "--output", temporary],
                capture_output=True, text=True, timeout=120)
            if proc.returncode == 0:
                imported = read_json(temporary)
                if imported.get("assembly_sha256") != digest or file_hash(path) != digest:
                    return error("rimkit.index_build", "stale_index", "assembly changed during indexing")
                records.extend(imported.get("edges", []))
                for typ in imported.get("types", []):
                    for kind, field in (("method", "methods"), ("field", "fields")):
                        for member in typ.get(field, []):
                            if not isinstance(member, dict):
                                continue
                            row = dict(member)
                            row.update({
                                "type": typ.get("name"),
                                "member_kind": kind,
                                "assembly_path": str(path),
                                "assembly_sha256": digest,
                                "signature": method_signature(typ.get("name"), member)
                                if kind == "method" else member.get("name"),
                            })
                            row["provenance"] = {
                                "operation": "rimkit.index_build",
                                "source_kind": "pe_metadata",
                                "assembly_path": str(path),
                                "assembly_sha256": digest,
                            }
                            row["evidence_id"] = "ev-" + digest_bytes(
                                json.dumps(row, sort_keys=True).encode())
                            records.append(row)
            else:
                unknowns.append("rwpeindex failed for " + str(path))
        finally:
            if "temporary" in locals():
                Path(temporary).unlink(missing_ok=True)
    # A supplied metadata JSON is a deterministic fixture/import boundary.
    for value in request.get("metadata_indexes", []):
        path = Path(value).expanduser().resolve()
        if not path.is_file():
            unknowns.append("metadata index missing: " + str(path))
            continue
        raw = path.read_bytes()
        data = json.loads(raw)
        input_hash = digest_bytes(raw)
        if not isinstance(data, dict) or not isinstance(data.get("types"), list):
            unknowns.append("malformed metadata index: " + str(path))
            continue
        assembly = Path(data.get("assembly", "")).resolve()
        assembly_hash = data.get("assembly_sha256")
        if data.get("assembly") and (not assembly.is_file() or file_hash(assembly) != assembly_hash):
            return error("rimkit.index_build", "stale_index",
                         "metadata index assembly hash no longer matches",
                         unknowns=["rebuild the metadata index"])
        if assembly.is_file():
            dependencies.append(str(assembly))
        for typ in data["types"]:
            if not isinstance(typ, dict):
                continue
            type_name = typ.get("name", typ.get("type"))
            if not type_name:
                continue
            for kind, field in (("method", "methods"), ("field", "fields")):
                for member in typ.get(field, []):
                    if not isinstance(member, dict):
                        continue
                    row = {
                        "type": type_name, "member_kind": kind,
                        "member": member.get("name", member.get("member")),
                        "signature": method_signature(type_name, member)
                        if kind == "method" else member.get("name"),
                        "parameter_types": member.get("parameter_types",
                                                       member.get("parameters", [])),
                        "return_type": member.get("return_type"),
                        "generic_arity": member.get("generic_arity", 0),
                        "visibility": member.get("visibility", member.get("access")),
                        "metadata_token": member.get("metadata_token"),
                        "assembly_sha256": assembly_hash,
                        "assembly_path": str(assembly) if assembly else None,
                    }
                    row["evidence_id"] = "ev-" + digest_bytes(
                        json.dumps(row, sort_keys=True).encode())
                    row["provenance"] = {
                        "operation": "rimkit.index_build",
                        "source_kind": "pe_metadata",
                        "assembly_path": str(assembly) if assembly else None,
                        "assembly_sha256": assembly_hash,
                        "input_path": str(path),
                        "input_sha256": input_hash,
                    }
                    records.append(row)
        for edge in data.get("edges", []):
            if isinstance(edge, dict):
                row = dict(edge)
                row.setdefault("assembly_sha256", assembly_hash)
                if row.get("source_kind") != "metadata_il":
                    row["status"] = "unchecked"
                    row.setdefault("unknowns", []).append(
                        "edge was imported without verified metadata IL extraction")
                row.setdefault("unknowns", ["static IL does not establish runtime execution"])
                row.setdefault("evidence_id", "ev-" + digest_bytes(
                    json.dumps(row, sort_keys=True).encode()))
                records.append(row)
    if not records and not unknowns:
        unknowns.append("no exact metadata input was supplied")
    destination = request.get("output")
    result = {
        "schema": INDEX_SCHEMA, "kind": "exact",
        "game_version": "1.6", "tool_schema_version": INDEX_SCHEMA,
        "manifest": manifest(paths + dependencies + request.get("metadata_indexes", [])),
        "records": records,
        "unknowns": unknowns,
    }
    if destination:
        if not records or unknowns:
            return error("rimkit.index_build", "tool_failure" if records else "not_found",
                         "incomplete build; existing index left unchanged", unknowns=unknowns)
        if str(Path(destination).resolve()) in {item["path"] for item in result["manifest"]}:
            return error("rimkit.index_build", "invalid_input", "output must differ from index inputs")
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(mode="w", dir=Path(destination).parent,
                                             encoding="utf-8", delete=False)
        temporary = Path(stream.name)
        try:
            with stream:
                json.dump(result, stream, separators=(",", ":"))
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    visible = records[:4 if destination else MAX_MATCHES]
    return envelope("rimkit.index_build", "found" if records else "not_found",
                    results=visible,
                    evidence=[row["evidence_id"] for row in visible if "evidence_id" in row],
                    available=len(records), truncated=len(records) > len(visible),
                    unknowns=unknowns, **({"index_path": str(destination)} if destination else {"index": result}))


def load_index(request):
    path = Path(request["index"]).expanduser().resolve()
    if not path.is_file():
        return None, error("rimkit.index_status", "not_found", str(path))
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        return None, error("rimkit.index_status", "stale_index", "invalid index structure")
    status = freshness(data, request.get("inputs", []))
    return data, envelope("rimkit.index_status", status, results=[{
        "index": str(path), "schema": data.get("schema"),
        "records": len(data.get("records", [])),
        "profile_hash": data.get("profile_hash"),
    }], unknowns=[] if status == "found" else ["trusted results are unavailable until rebuild"])


def query_records(request, operation="rimkit.graph_query"):
    data, status = load_index(request)
    if data is None or status["status"] != "found":
        return status
    query = str(request.get("query", "")).casefold()
    rows = [row for row in data.get("records", [])
            if (operation != "rimkit.find_il_edges" or row.get("source_kind") == "metadata_il")
            and query in json.dumps(row, ensure_ascii=False).casefold()]
    return envelope(operation, "found" if rows else "not_found",
                    results=rows[:MAX_MATCHES],
                    evidence=[r["evidence_id"] for r in rows if "evidence_id" in r],
                    available=len(rows), truncated=len(rows) > MAX_MATCHES,
                    unknowns=[] if rows else ["no matching fact was indexed"])


def def_links(request):
    from lxml import etree
    roots = [Path(p).expanduser().resolve() for p in request.get("roots", [])]
    query = request.get("def_name")
    known_types = set(request.get("known_types", []))
    known_fields = {(row.get("type"), row.get("member"))
                    for row in request.get("known_members", [])
                    if row.get("member_kind") == "field"}
    for metadata_path in request.get("metadata_indexes", []):
        try:
            metadata = read_json(metadata_path)
            for typ in metadata.get("types", []):
                known_types.add(typ.get("name", typ.get("type")))
                known_fields.update((typ.get("name", typ.get("type")), field.get("name"))
                                    for field in typ.get("fields", []) if field.get("name"))
        except (OSError, ValueError, TypeError):
            continue
    defs = []
    sources = []
    for root in roots:
        candidates = [root] if root.is_file() else sorted(root.rglob("*"))
        for path in candidates:
            if not path.is_file() or path.suffix.casefold() not in ALLOWED_LOCAL_SUFFIXES:
                continue
            if path.suffix.casefold() == ".xml":
                try:
                    tree = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True))
                except (OSError, etree.XMLSyntaxError):
                    continue
                for node in tree.getroot():
                    if not isinstance(node.tag, str):
                        continue
                    name = (node.findtext("defName") or node.get("Name") or "").strip()
                    if name:
                        defs.append((path, node, name))
            else:
                try:
                    sources.append((path, path.read_bytes()))
                except OSError:
                    pass
    counts = {}
    for _, _, name in defs:
        counts[name] = counts.get(name, 0) + 1
    rows = []
    for path, node, name in defs:
        if query and name != query:
            continue
        raw = path.read_bytes()
        line = node.sourceline or 1
        parent = node.get("ParentName")
        explicit = (node.findtext("class") or "").strip() or None
        target = explicit
        inherited = False
        if target is None and parent:
            parent_rows = [item for item in defs if item[2] == parent or item[1].get("Name") == parent]
            if len(parent_rows) == 1:
                target = (parent_rows[0][1].findtext("class") or "").strip() or None
                inherited = target is not None
        if explicit and target in known_types:
            status = "exact"
        elif explicit:
            status = "inferred"
        elif inherited:
            status = "inferred"
        else:
            status = "unchecked"
        if counts.get(name, 0) > 1:
            status = "ambiguous"
        origin = provenance("rimkit.find_def_links", "def_xml", path,
                            file_hash(path), line_range=[line, line])
        row = with_evidence({
            "kind": "declares_class", "from": {"defName": name, "file": str(path),
                                               "abstract": node.get("Abstract") == "True",
                                               "ParentName": parent},
            "to": {"type": target}, "status": status,
            "line_range": [line, line], "source_path": str(path),
            "unknowns": (["Def has no explicit or resolvable inherited class"]
                         if target is None else
                         ([] if status == "exact" else ["C# type was not verified in PE metadata"])),
        }, origin)
        rows.append(row)
        if target:
            for child in node:
                if child.tag in {"defName", "class"}:
                    continue
                field_line = child.sourceline or line
                field_status = "exact" if (target, child.tag) in known_fields else "unchecked"
                rows.append(with_evidence({
                    "kind": "declares_field",
                    "from": {"defName": name, "field": child.tag, "file": str(path)},
                    "to": {"type": target, "field": child.tag},
                    "status": field_status, "source_path": str(path),
                    "line_range": [field_line, field_line],
                    "unknowns": [] if field_status == "exact" else ["C# field was not verified"],
                }, provenance("rimkit.find_def_links", "def_xml", path,
                              file_hash(path), line_range=[field_line, field_line])))
    names = {name for _, _, name in defs}
    for path, raw in sources:
        text = raw.decode(errors="replace")
        for name in sorted(names):
            for match in re.finditer(r"\b" + re.escape(name) + r"\b", text):
                line = text.count("\n", 0, match.start()) + 1
                rows.append(with_evidence({
                    "kind": "references_def",
                    "from": {"source_path": str(path), "text": name},
                    "to": {"defName": name}, "status": "inferred",
                    "source_path": str(path), "line_range": [line, line],
                    "unknowns": ["text reference requires symbol verification"],
                }, provenance("rimkit.find_def_links", "csharp_source", path,
                              digest_bytes(raw), line_range=[line, line])))
    rows.sort(key=lambda row: (row.get("source_path", ""), row.get("line_range", [0])[0],
                               row.get("kind", ""), json.dumps(row.get("from", {}), sort_keys=True)))
    unknowns = [] if rows else ["checked XML roots contain no matching Def"]
    if any(row["status"] == "ambiguous" for row in rows):
        unknowns.append("duplicate defName requires package-qualified selection")
    return envelope("rimkit.find_def_links", "found" if rows else "not_found",
                     results=rows[:MAX_MATCHES],
                     evidence=[r["evidence_id"] for r in rows[:MAX_MATCHES]],
                     available=len(rows), truncated=len(rows) > MAX_MATCHES,
                     unknowns=unknowns)


def patch_history(request):
    path = Path(request["path"]).expanduser().resolve()
    if not path.is_file():
        return error("rimkit.patch_history", "not_found", str(path))
    argv = [sys.executable, str((Path(__file__).resolve().parents[2] / "bin" / "rwcheck")),
            "--json", "patch", str(path)]
    if request.get("profile"):
        argv[1:1] = ["--profile", str(Path(request["profile"]).resolve())]
    if request.get("history", True):
        argv.insert(2, "--history")
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return error("rimkit.patch_history", "tool_failure", proc.stderr or "invalid rimkit check output")
    history_rows = report.get("patch_history", [])
    relations = [{
        "kind": "patches",
        "from": {"package": row.get("package"), "source_path": row.get("source_file"),
                 "operation": row.get("operation_type")},
        "to": {"xpath": row.get("xpath"), "selected_nodes": row.get("selected_nodes", [])},
        "status": row.get("status", "unchecked"),
        "source_path": row.get("source_file"),
        "line_range": [row.get("source_line", 1), row.get("source_line", 1)],
        "evidence_id": row.get("evidence_id"),
    } for row in history_rows if row.get("evidence_id")]
    return envelope("rimkit.patch_history", report.get("status", "unchecked"),
                    results=history_rows,
                    evidence=report.get("evidence", []),
                    truncated=report.get("truncated", False),
                    unknowns=report.get("unknowns", []),
                    history=report, relations=relations)


def local_examples(request):
    query = str(request.get("query", ""))
    roots = [Path(p).expanduser().resolve() for p in request.get("roots", [])]
    max_files = min(int(request.get("max_files", MAX_FILES)), MAX_FILES)
    max_matches = min(int(request.get("max_matches", MAX_MATCHES)), MAX_MATCHES)
    rows = []
    files = 0
    missing_roots = [str(root) for root in roots if not root.exists()]
    active_packages = set()
    profile_path = request.get("profile")
    if profile_path:
        try:
            from lxml import etree
            profile_root = etree.parse(str(Path(profile_path))).getroot()
            active_packages = {value.strip().casefold()
                               for value in profile_root.xpath("./activeMods/li/text()")}
        except (OSError, etree.XMLSyntaxError):
            pass
    manifests = []
    for root in roots:
        file_rows = []
        candidates = [root] if root.is_file() else sorted(
            p for p in root.rglob("*")
            if p.is_file() and (p.suffix in ALLOWED_LOCAL_SUFFIXES or p.name in {"About.xml", "LoadFolders.xml"}))
        for candidate in candidates:
            try:
                file_rows.append({"path": str(candidate), "sha256": file_hash(candidate)})
            except OSError:
                continue
        root_hash = digest_bytes(json.dumps(file_rows, sort_keys=True).encode())
        manifests.append({"root": str(root), "files": file_rows, "root_sha256": root_hash,
                          "profile_hash": file_hash(profile_path) if profile_path and Path(profile_path).is_file() else None})
    for root in roots:
        candidates = [root] if root.is_file() else sorted(
            p for p in root.rglob("*")
            if p.suffix in ALLOWED_LOCAL_SUFFIXES or p.name in {"About.xml", "LoadFolders.xml"})
        for path in candidates:
            if files >= max_files:
                break
            files += 1
            try:
                raw = path.read_bytes()
                lines = raw.decode(errors="replace").splitlines()
            except OSError:
                continue
            for number, line in enumerate(lines, 1):
                if query.casefold() not in line.casefold():
                    continue
                excerpt = lines[max(0, number - 1):number + MAX_EXCERPT_LINES - 1]
                package = None
                for parent in [path.parent, *path.parents]:
                    about = parent / "About/About.xml"
                    if about.is_file():
                        try:
                            package = re.search(r"<packageId>\s*([^<]+)", about.read_text(encoding="utf-8", errors="replace")).group(1).strip()
                        except (OSError, AttributeError):
                            pass
                        break
                rows.append(with_evidence({
                    "file_path": str(path), "line_range": [number, number],
                    "match_kind": "exact_text", "matched_text": line,
                    "excerpt": excerpt, "package": package,
                    "active": (("active" if package and package.casefold() in active_packages else "inactive")
                               if active_packages else request.get("active", "unknown")),
                    "source_kind": "csharp_source" if path.suffix == ".cs" else "def_xml",
                    "file_sha256": digest_bytes(raw),
                }, provenance("rimkit.search_local_examples", "csharp_source" if path.suffix == ".cs" else "def_xml",
                               path, digest_bytes(raw), line_range=[number, number])))
                if len(rows) >= max_matches:
                    break
            if len(rows) >= max_matches:
                break
    return envelope("rimkit.search_local_examples", "found" if rows else "not_found",
                    results=rows, evidence=[r["evidence_id"] for r in rows],
                    available=len(rows), truncated=files >= max_files or len(rows) >= max_matches,
                     unknowns=([] if rows else ["absence of a match does not establish absence of implementation"])
                     + ([f"missing root: {root}" for root in missing_roots]),
                     manifests=manifests)


def context_pack(request):
    query = request.get("query", "")
    packs = []
    for item in request.get("items", []):
        if isinstance(item, dict):
            packs.append(item)
    unique = {}
    for row in sorted(packs, key=lambda item: item.get("priority", 99)):
        identity = json.dumps({
            "evidence_id": row.get("evidence_id"),
            "source_path": row.get("source_path"),
            "file_path": row.get("file_path"),
            "line_range": row.get("line_range"),
        }, sort_keys=True)
        if not row.get("evidence_id") and not row.get("line_range"):
            identity = json.dumps(row, sort_keys=True)
        unique.setdefault(identity, row)
    packs = sorted(unique.values(), key=lambda row: (row.get("priority", 99),
                                                     row.get("evidence_id", ""),
                                                     row.get("source_path", row.get("file_path", ""))))
    default_limit = MAX_BYTES
    if "RIMKIT_CONTEXT_TOKENS" in os.environ or "RIMKIT_REPLY_BYTES" in os.environ:
        from rimkit.compact import reply_limit
        default_limit = reply_limit("rimkit.trace", linked=bool(request.get("relations")))
    limit = min(MAX_BYTES, max(1, int(request.get("max_bytes", default_limit))))
    selected, relations = [], []
    unknowns = list(request.get("unknowns", []))
    truncated = False
    omitted = 0
    dropped_relations = 0
    candidates = [("item", row) for row in packs]
    for relation in request.get("relations", []):
        if not isinstance(relation, dict) or not relation.get("evidence_id"):
            dropped_relations += 1
            continue
        candidates.append(("relation", relation))
    candidates[len(packs):] = sorted(candidates[len(packs):], key=lambda pair: json.dumps(pair[1], sort_keys=True))
    if dropped_relations:
        unknowns.append(f"{dropped_relations} relation(s) omitted because provenance was missing")

    def make_pack(items, rels, was_truncated, omitted_count):
        final_unknowns = list(unknowns)
        if omitted_count:
            final_unknowns.append(f"{omitted_count} context row(s) omitted by the byte budget")
        pack = {"schema": 1, "query": query,
                "profile": request.get("profile", {"game_version": "1.6", "path": "", "sha256": ""}),
                "items": items, "relations": rels, "warnings": [], "unknowns": final_unknowns,
                "returned": len(items), "available": len(packs), "truncated": was_truncated,
                "budget": {"max_bytes": limit, "used_bytes": 0},
                "evidence": list(dict.fromkeys(r.get("evidence_id") for r in items if r.get("evidence_id")))}
        # Include the complete serialized pack and iterate for the byte-count digits.
        for _ in range(4):
            used = len(json.dumps(pack, ensure_ascii=False, sort_keys=True).encode("utf-8"))
            if pack["budget"]["used_bytes"] == used:
                break
            pack["budget"]["used_bytes"] = used
        return pack

    for kind, row in candidates:
        trial_items = selected + ([row] if kind == "item" else [])
        trial_relations = relations + ([row] if kind == "relation" else [])
        trial = make_pack(trial_items, trial_relations, truncated, omitted)
        if trial["budget"]["used_bytes"] <= limit:
            selected, relations = trial_items, trial_relations
        else:
            truncated = True
            omitted += 1
    result = make_pack(selected, relations, truncated, omitted)
    # Omission metadata itself counts against the same budget.
    while result["budget"]["used_bytes"] > limit and (selected or relations):
        (relations or selected).pop()
        omitted += 1
        result = make_pack(selected, relations, True, omitted)
    if result["budget"]["used_bytes"] > limit:
        raise ValueError("max_bytes cannot fit query, profile and required uncertainty metadata")
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("index_build", "index_status", "graph_query", "find_il_edges",
                                        "find_def_links", "patch_history",
                                        "search_local_examples", "build_context_pack"))
    ap.add_argument("--request", required=True)
    args = ap.parse_args()
    try:
        request = json.loads(args.request)
        functions = {
            "index_build": exact_index, "index_status": load_index,
            "graph_query": query_records,
            "find_il_edges": lambda req: query_records(req, "rimkit.find_il_edges"),
            "find_def_links": def_links,
            "patch_history": patch_history, "search_local_examples": local_examples,
            "build_context_pack": context_pack,
        }
        result = functions[args.command](request)
        if args.command == "index_status":
            result = result[1]
        if args.command == "build_context_pack":
            result = envelope("rimkit.build_context_pack", "found" if result["items"] else "not_found",
                              results=result["items"], evidence=result["evidence"],
                              available=result["available"], truncated=result["truncated"],
                              pack=result)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return int(result.get("status") in {"not_found", "stale_index", "tool_failure", "invalid_input"})
    except (OSError, ValueError, KeyError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        print(json.dumps(error("rimkit." + args.command, "tool_failure", str(exc))))
        return 1


if __name__ == "__main__":
    sys.exit(main())
