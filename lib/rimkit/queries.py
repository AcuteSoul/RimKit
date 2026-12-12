"""Small, read-only views over the same Def corpus as effective and impact."""
from __future__ import annotations

import re
import sys
from copy import deepcopy
from functools import lru_cache

from lxml import etree

from rimkit import effective
from rimkit.defschema import Inheritance
from rimkit.report import (JsonArgumentParser, emit, envelope, error, file_hash,
                           with_evidence, with_levels)


def parser(command):
    ap = JsonArgumentParser("rimkit." + command, description={
        "find": "Query one effective Def. Use --type to distinguish identical names.",
        "xpath": "Select elements in patched Def XML before ParentName inheritance.",
        "blueprint": "Print editable XML to stdout. Diagnostics go to stderr. No files are changed.",
    }[command])
    ap.add_argument("--mod", metavar="DIR", help="include this checkout as a local candidate")
    ap.add_argument("--profile", metavar="PATH", help="select ModsConfig.xml")
    ap.add_argument("--json", action="store_true")
    if command != "blueprint":
        ap.add_argument("--limit", type=int, default=15, help="maximum results (1–200)")
    if command != "xpath":
        ap.add_argument("--type", help="Def tag, e.g. ThingDef")
    if command == "xpath":
        ap.add_argument("expression", help="XPath returning XML elements")
    elif command == "find":
        ap.add_argument("-d", dest="name", required=True, metavar="NAME")
        mode = ap.add_mutually_exclusive_group(required=True)
        mode.add_argument("--field", help="field path, e.g. statBases.MarketValue")
        mode.add_argument("--parents", action="store_true", help="nearest parent first")
        mode.add_argument("--children", action="store_true", help="all ParentName descendants")
        mode.add_argument("--references", action="store_true", help="exact XML text or attribute links")
        ap.add_argument("--compare-runtime", metavar="FILE", help="compare one field to a captured snapshot")
    else:
        ap.add_argument("name", metavar="EXISTING_DEF")
        mode = ap.add_mutually_exclusive_group()
        mode.add_argument("--minimal", action="store_true", help="keep identity, parent, label and selected field")
        mode.add_argument("--patch", action="store_true", help="generate one Add or Replace for --field")
        ap.add_argument("--field", help="single field path for --minimal or --patch")
        ap.add_argument("--name", dest="new_name", help="new defName (default: MyMod_ + original name)")
    return ap


def field_path(value):
    parts = re.split(r"[./]", value)
    if not all(re.fullmatch(r"[a-zA-Z_][\w-]*", part) for part in parts):
        raise ValueError("expected a field path such as statBases.MarketValue, without XPath predicates")
    return "/".join(parts)


def one(nodes, what):
    if not nodes:
        raise LookupError(f"{what} was not found in the selected corpus")
    if len(nodes) > 1:
        raise ValueError(f"ambiguous {what} ({len(nodes)} matches). Narrow the selection first.")
    return nodes[0]


def xml(node):
    return etree.tostring(node, encoding="unicode", pretty_print=True, with_tail=False).strip()


def blueprint(args, tree, raw, warnings):
    name = (raw.findtext("defName") or "").strip()
    if not name or not re.fullmatch(r"[\w.-]+", name):
        raise ValueError("select a concrete Def with a simple defName")
    if args.patch:
        path = field_path(args.field)
        if "li" in path.split("/") or path == "defName":
            raise ValueError("select one named field, not defName or a list item")
        base = f'/Defs/{raw.tag}[defName="{name}"]'
        one(tree.xpath(base), "raw patch target")
        # RimWorld applies patch operations before resolving ParentName.
        existing = raw.findall(path)
        if existing:
            target = one(existing, path)
            kind, xpath = "Replace", base + "/" + path
        else:
            effective._ancestor_names(tree, raw)
            target = one(Inheritance(tree).get(raw).findall(path), f"inherited field {path}")
            parent, _, _ = path.rpartition("/")
            xpath = base + ("/" + parent if parent else "")
            one(tree.xpath(xpath), "raw container for Add")
            kind = "Add"
        if len(target):
            raise ValueError("select a leaf field to avoid copying inherited lists or entire branches")
        root = etree.Element("Patch")
        op = etree.SubElement(root, "Operation", Class="PatchOperation" + kind)
        etree.SubElement(op, "xpath").text = xpath
        value = deepcopy(target)
        value.tail = None
        etree.SubElement(op, "value").append(value)
        warnings.append("Starter only. Edit the value and check patch order and match count before use.")
        return root
    new_name = args.new_name or "MyMod_" + name
    if not re.fullmatch(r"[A-Za-z_][\w.-]*", new_name) or effective._lookup(tree, new_name):
        raise ValueError("choose a new unique --name beginning with a letter or underscore")
    item = deepcopy(raw)
    item.tail = None
    item.attrib.pop("Name", None)
    item.attrib.pop("Abstract", None)
    one(item.findall("defName"), "defName").text = new_name
    if args.minimal:
        keep = {"defName", "label"}
        if args.field:
            path = field_path(args.field)
            one(item.findall(path), f"declared field {path}")
            keep.add(path.split("/")[0])
        for child in list(item):
            if child.tag not in keep:
                item.remove(child)
        warnings.append("Minimal skeleton. Add all missing required fields before loading.")
    warnings.append("Unpatched declaration. Review dependency guards, ParentName and references to the original.")
    root = etree.Element("Defs")
    root.append(item)
    return root


def select(args, tree, warnings, unknowns, *, has_profile):
    """Yield (owning top-level declaration, small result) pairs in corpus order."""
    if args.command == "xpath":
        nodes = tree.xpath(args.expression, smart_strings=False)
        if not isinstance(nodes, list) or any(not isinstance(node, etree._Element)
                                               or not isinstance(node.tag, str) for node in nodes):
            raise ValueError("XPath must return elements. Select their containing element for attributes or text.")
        for node in nodes:
            top = node
            while top.getparent() is not None and top.getparent() is not tree:
                top = top.getparent()
            text = (node.text or "").strip()
            yield top, {"path": tree.getroottree().getpath(node), "value": text[:250],
                        "value_clipped": len(text) > 250, "children": len(node)}
        return
    matches = [node for node in effective._lookup(tree, args.name) if not args.type or node.tag == args.type]
    raw = one(matches, f"Def {args.name!r}" + (" (try --type)" if len(matches) > 1 else ""))
    if args.command == "blueprint":
        yield raw, {"xml": xml(blueprint(args, tree, raw, warnings))}
        return
    if args.references:
        warnings.append("Exact XML text and attribute matches only. Dynamic links are outside this search.")
        for top, hits in effective.reverse_matches(tree, {args.name}, exclude=raw):
            yield top, {"references": hits}
    elif args.children:
        if raw.get("Name"):
            for node in effective._descendants(tree, {raw.get("Name")}):
                yield node, {"parent": node.get("ParentName")}
    else:
        parents = effective._ancestor_names(tree, raw)
        inheritance = Inheritance(tree)
        if args.parents:
            for depth, name in enumerate(parents, 1):
                yield inheritance.named[name], {"depth": depth}
            return
        path = field_path(args.field)
        values = inheritance.get(raw).findall(path)
        if args.compare_runtime and not values:
            unknowns.append("The static XML has no such field. A game default may supply it.")
            yield raw, {"target_type": raw.tag, "field": path, "value": None, "children": 0,
                        "inherited_from": None, "parents": parents, "absent": True}
            return
        if args.compare_runtime and (len(values) != 1 or len(values[0])):
            raise ValueError("--compare-runtime requires one scalar field")
        for value in values:
            inherited = inheritance.origin.get(value)
            owner = inheritance.named[inherited] if inherited else raw
            chain = (value, *value.iterancestors())
            if any((n.get("MayRequire") or n.get("MayRequireAnyOf"))
                   and (not has_profile or (n.tag != "li" and n.getparent() is not None))
                   for n in chain):
                unknowns.append("Conditional field outside supported guard projection. Verify the loaded Def.")
            row = {"target_type": raw.tag, "field": path, "value": (value.text or "").strip() if not len(value) else None,
                   "children": len(value), "inherited_from": inherited, "parents": parents}
            yield owner, row


def query(args):
    from rimkit.modprofile import project_guards
    declaration = args.command == "blueprint" and not args.patch
    profile, mod, data, history = effective._configure(args.profile, args.mod, apply_patches=not declaration)
    tree = data["merged"]
    warnings, unknowns = [], []
    candidate = bool(profile and mod and mod.id not in profile.active)
    if not profile:
        warnings.append("No profile. Active load order and optional packages are unknown.")
    elif candidate:
        warnings.append(f"{mod.id} is inactive. Simulating this candidate after the selected profile.")
    if history.uncertain:
        unknowns.append("Patch replay was incomplete. Values may change after an unsupported or failed operation.")
    if args.command == "find":
        project_guards(tree, data["active"])
    if args.command == "blueprint" and history.uncertain:
        raise ValueError("partial patch replay. Inspect --effective before drafting this patch")
    scope = {"profile": str(profile.config) if profile else None, "mod": str(mod.path) if mod else None,
             "candidate": candidate, "stage": "declaration" if declaration else
             "effective" if args.command == "find" else "patched_xml"}
    origin_hash = lru_cache(maxsize=200)(file_hash)
    rows, truncated = [], False
    if not data["checked_sources"] and not len(tree):
        raise FileNotFoundError("No Def XML sources. Check the profile, --mod and rimkit doctor.")
    patch_cache = {}
    for top, result in select(args, tree, warnings, unknowns, has_profile=bool(profile)):
        if len(rows) >= args.limit:
            truncated = True
            break
        if result.get("value_clipped"):
            truncated = True
            warnings.append("XPath text clipped to 250 characters. Inspect the declaration for the full value.")
        source = data["origins"].get(top)
        origin = {**scope, "declaration_file": source, "declaration_line": top.sourceline if source else None}
        if source:
            origin["input_sha256"] = origin_hash(source)
        name = effective._label(top)
        result.update(def_name=name, type=top.tag)
        if args.command == "find" and args.field:
            result["target"] = args.name
            names = {args.name, name, *result["parents"]}
            if args.name not in patch_cache:
                patches = [op for op in history.rows if any(n["def_name_or_abstract"] in names
                                                             for n in op["selected_nodes"])]
                patch_cache[args.name] = [
                    {k: op[k] for k in ("source_file", "source_line", "operation_type", "status", "evidence_id")}
                    for op in patches[-5:]]
                if len(patches) > 5 or any("selection_truncation" in op for op in history.rows):
                    truncated = True
                    warnings.append("Related patch selections are clipped. Check the full patch history.")
            result["related_patches"] = patch_cache[args.name]
            if args.compare_runtime:
                from rimkit.runtime import compare_field
                if candidate or unknowns or not profile:
                    comparison = {"status": "unknown", "reason": "requires a complete active profile and static value"}
                else:
                    comparison = compare_field(args.compare_runtime, args.name, result["field"],
                                               result["value"], profile, def_type=result["target_type"])
                result["runtime"] = comparison
                if comparison["status"] == "unknown":
                    unknowns.append(comparison.get("reason") or "Runtime field unavailable")
        rows.append(with_evidence(result, origin))
    status = "unchecked" if unknowns else "found" if rows else "not_found"
    if not rows:
        warnings.append("No matching elements in the selected corpus.")
    return envelope("rimkit." + args.command, status, results=rows, truncated=truncated, scope=scope,
                    checked_source_count=len(data["checked_sources"]), warnings=list(dict.fromkeys(warnings)),
                    unknowns=list(dict.fromkeys(unknowns)), evidence=[row["evidence_id"] for row in rows])


def display(report):
    for message in report["warnings"] + report["unknowns"]:
        print("? " + message, file=sys.stderr)
    for row in report["results"]:
        if "xml" in row:
            print(row["xml"])
            continue
        label = f"<{row['type']}> {row['def_name']}"
        if row.get("absent"):
            label = f"{row['target']}.{row['field']}  [absent from XML]"
        elif "field" in row:
            label = f"{row['target']}.{row['field']}"
            label += " = " + (row["value"] if row["value"] is not None else f"({row['children']} children)")
            label += f"  [inherited from {row['inherited_from']}]" if row["inherited_from"] else "  [declared]"
        elif "path" in row:
            label += f"  {row['path']} {row['value']}"
        elif "references" in row:
            label += "  " + ", ".join(row["references"])
        elif row.get("parent"):
            label += "  via " + row["parent"]
        source = row["provenance"]
        if source["declaration_file"]:
            label += f"  ({source['declaration_file']}:{source['declaration_line']})"
        print(label)
        for patch in row.get("related_patches", []):
            print(f"  related {patch['operation_type']}  {patch['source_file']}:{patch['source_line']}")
        if "runtime" in row:
            runtime = row["runtime"]
            print(f"  runtime [{runtime['status']}] {runtime.get('observed_value', '')}")
    if report["truncated"]:
        print("Partial results. Check warnings, narrow the query or raise --limit.", file=sys.stderr)


def main():
    command = sys.argv[0].split()[-1]
    ap = parser(command)
    args = ap.parse_args()
    args.command = command
    if command == "blueprint":
        args.limit = 1
        if args.patch and (not args.field or args.new_name):
            ap.error("--patch requires --field and cannot rename the Def")
        if args.field and not (args.patch or args.minimal):
            ap.error("--field requires --patch or --minimal")
    elif not 1 <= args.limit <= 200:
        ap.error("--limit must be between 1 and 200")
    if command == "find" and args.compare_runtime and not args.field:
        ap.error("--compare-runtime requires --field")
    try:
        report = query(args)
    except (ValueError, OSError, LookupError, etree.LxmlError) as exc:
        status = "source_missing" if isinstance(exc, OSError) else "not_found" if isinstance(exc, LookupError) else "invalid_input"
        report = error("rimkit." + command, status, str(exc))
    if args.json:
        return emit(with_levels(report))
    display(report)
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
