"""Compare DLL APIs, raw Def XML, or two RimWorld mod folders."""
from collections import defaultdict
from pathlib import Path
import subprocess
import sys

from lxml import etree

from rimkit import mechanics, typeindex
from rimkit.report import JsonArgumentParser, emit, envelope, error, provenance, sha256, with_evidence


OPERATION = "rimkit.diff"
VISIBLE = typeindex.VISIBLE
API_FIELDS = {
    "type": ("name", "kind", "access", "base_type", "interfaces", "generic_parameters",
             "is_abstract", "is_sealed", "is_static"),
    "method": ("name", "access", "return_type", "parameter_names", "parameter_types",
               "generic_arity", "static_member", "is_abstract", "is_virtual", "is_override", "is_final"),
    "field": ("name", "access", "field_type", "static_member", "is_const", "is_readonly"),
    "property": ("name", "getter", "setter", "property_type", "parameter_types",
                 "static_member", "is_abstract", "is_virtual"),
    "event": ("name", "access", "event_type"),
}


def source(path, digest, line=None):
    return {"path": str(path), "sha256": digest, **({"line": line} if line else {})}


def row(kind, change, key, old, new, *, before=None, after=None, risk=None):
    location = new or old
    origin = provenance(OPERATION, kind, location["path"], location.get("sha256"))
    return with_evidence({
        "kind": kind, "change": change, "key": key,
        "before": before, "after": after, "old_source": old, "new_source": new,
        **({"migration_risk": risk} if risk else {}),
    }, origin)


def api_symbols(index):
    visible_types = {}
    groups = defaultdict(list)

    def exposed(typ):
        owner = typ.get("declaring_type")
        return typ["access"] in VISIBLE and (owner is None or visible_types.get(owner, False))

    # Process enclosing types before their nested declarations.
    for typ in sorted(index["types"], key=lambda typ: typ["name"].count("+")):
        name = typ["name"]
        visible_types[name] = exposed(typ)
        if not visible_types[name]:
            continue
        groups["type", name].append({field: typ.get(field) for field in API_FIELDS["type"]})
        for kind, plural in (("method", "methods"), ("field", "fields"),
                             ("property", "properties"), ("event", "events")):
            for member in typ.get(plural, []):
                if not any(member.get(field) in VISIBLE for field in ("access", "getter", "setter")):
                    continue
                params = ", ".join(member.get("parameter_types", []))
                arity = member.get("generic_arity", 0)
                qualified = f"{name}.{member['name']}"
                if arity:
                    qualified += f"`{arity}"
                if kind in {"method", "property"}:
                    qualified += f"({params})"
                groups[kind, qualified].append({field: member.get(field) for field in API_FIELDS[kind]})
    return groups


def api_diff(old, new):
    before, after = typeindex.load(old), typeindex.load(new)
    left, right = api_symbols(before), api_symbols(after)
    old_src = source(old, before["assembly_sha256"])
    new_src = source(new, after["assembly_sha256"])
    changes = []
    for kind, key in sorted(left.keys() | right.keys()):
        old_values, new_values = left.get((kind, key)), right.get((kind, key))
        if old_values == new_values:
            continue
        change = "added" if old_values is None else "removed" if new_values is None else "changed"
        changes.append(row("pe_api", change, key, old_src if old_values else None,
                           new_src if new_values else None,
                           before=old_values, after=new_values,
                           risk="Review consumers and Harmony patches targeting this API."
                           if old_values else None) | {"symbol_kind": kind})
    return changes


def read_tree(path):
    raw = path.read_bytes()
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True,
                             remove_pis=True, remove_blank_text=True)
    return etree.fromstring(raw, parser), sha256(raw)


def node_value(node):
    if node is None:
        return None
    return etree.tostring(node, encoding="unicode", with_tail=False)


def node_children(node):
    occurrences = defaultdict(int)
    for child in node:
        identity = (child.findtext("defName") or child.get("Name")) if isinstance(child.tag, str) else None
        name = child.tag if isinstance(child.tag, str) else "entity"
        if identity:
            name += f"[{identity.strip()}]"
        occurrences[name] += 1
        yield f"{name}[{occurrences[name]}]", child


def xml_risk(key):
    if any(field in key for field in ("packageId", "ParentName", "Class", "defName", "/class[", "LoadFolders")):
        return "Review save references, class bindings, or active content selection."
    if key.startswith("Patch") or key.startswith("Patches/"):
        return "Verify patch matches and operation order in the target mod profile."
    return None


def xml_diff(old_item, new_item, key, *, def_root=False):
    old, old_path, old_hash = old_item if old_item else (None, None, None)
    new, new_path, new_hash = new_item if new_item else (None, None, None)
    old_src = source(old_path, old_hash, old.sourceline) if old is not None else None
    new_src = source(new_path, new_hash, new.sourceline) if new is not None else None

    def change_row(change, location, before, after, risk=None):
        return row("def_xml", change, location, old_src, new_src, before=before, after=after,
                   risk=risk or xml_risk(location))

    if old is None or new is None or old.tag != new.tag:
        change = "added" if old is None else "removed" if new is None else "changed"
        risk = "Existing saves and patches may still refer to the prior Def." if def_root and old is not None else None
        yield change_row(change, key, node_value(old), node_value(new), risk)
        return
    for attr in sorted(set(old.attrib) | set(new.attrib)):
        left, right = old.get(attr), new.get(attr)
        if left != right:
            yield change_row("changed", f"{key}/@{attr}", left, right)
    left, right = (old.text or "").strip(), (new.text or "").strip()
    if left != right:
        yield change_row("changed", f"{key}/text()", left, right)
    if (old.tail or "").strip() != (new.tail or "").strip():
        yield change_row("changed", f"{key}/following-text()", old.tail, new.tail)
    a, b = dict(node_children(old)), dict(node_children(new))
    shared = a.keys() & b.keys()
    left_order, right_order = [x for x in a if x in shared], [x for x in b if x in shared]
    # Def ordering across uniquely named top-level declarations carries no field values.
    if left_order != right_order and old.tag != "Defs":
        yield change_row("changed", f"{key}/child-order", left_order, right_order)
    for label in sorted(a.keys() | b.keys()):
        yield from xml_diff((a[label], old_path, old_hash) if label in a else None,
                            (b[label], new_path, new_hash) if label in b else None,
                            f"{key}/{label}", def_root=old.tag == "Defs"
                            and (a[label] if label in a else b[label]).find("defName") is not None)


def mod_xml(root):
    found, unknowns = defaultdict(list), []
    for path in mechanics.files(root, {".xml"}):
        rel = path.relative_to(root)
        in_defs = "Defs" in rel.parts
        if not in_defs and "Patches" not in rel.parts and rel.as_posix() != "About/About.xml" and rel.name != "LoadFolders.xml":
            continue
        try:
            tree, digest = read_tree(path)
        except (OSError, etree.XMLSyntaxError) as exc:
            unknowns.append(f"{path}: {exc}")
            continue
        if in_defs and tree.tag == "Defs":
            folder = rel.parts[:rel.parts.index("Defs")]
            for label, node in node_children(tree):
                # Compare named Defs across file renames in each version's Defs folder.
                if node.find("defName") is not None or node.get("Name"):
                    key = "/".join((*folder, "Defs", label.rsplit("[", 1)[0]))
                else:
                    key = f"{rel.as_posix()}/{label}"
                found[key].append((node, path, digest))
        else:
            found[rel.as_posix()].append((tree, path, digest))
    return found, unknowns


def mod_diff(old, new):
    rows = []
    left, a = mod_xml(old)
    right, b = mod_xml(new)
    unknowns = a + b
    if not unknowns:
        for key in sorted(left.keys() | right.keys()):
            prior, current = left.get(key, []), right.get(key, [])
            if len(prior) > 1 or len(current) > 1:
                unknowns.append(f"ambiguous Def identity: {key}")
                continue
            old_item, new_item = (prior or [None])[0], (current or [None])[0]
            declaration = (old_item or new_item)[0]
            rows.extend(xml_diff(old_item, new_item, key, def_root="Defs" in key.split("/")
                                 and declaration.find("defName") is not None))
    else:
        unknowns.append("XML comparison skipped because an input could not be parsed")
    a = {path.relative_to(old): path for path in mechanics.files(old, {".dll"}) if "Assemblies" in path.relative_to(old).parts}
    b = {path.relative_to(new): path for path in mechanics.files(new, {".dll"}) if "Assemblies" in path.relative_to(new).parts}
    for path in sorted(a.keys() | b.keys()):
        prior, current = a.get(path), b.get(path)
        old_src = source(prior, typeindex.file_sha256(prior)) if prior else None
        new_src = source(current, typeindex.file_sha256(current)) if current else None
        if old_src and new_src and old_src["sha256"] == new_src["sha256"]:
            continue
        change = "added" if not prior else "removed" if not current else "changed"
        rows.append(row("assembly", change, path.as_posix(), old_src, new_src,
                        risk="Review persisted classes and dependent mods." if not current else None))
        if prior and current:
            try:
                rows.extend(api_diff(prior, current))
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                unknowns.append(f"API comparison unavailable for {path}: {exc}")
    saves, save_unknowns, _ = mechanics.saves(new, old)
    for signal in saves:
        if signal.get("code") in {"removed_save_key", "added_save_key", "save_field_binding_changed",
                                  "base_expose_data_missing", "duplicate_save_key"}:
            prior, current = signal.get("old_locations"), signal.get("locations")
            old_loc = prior[0] if prior else None
            new_loc = current[0] if current else signal if signal.get("file") else None
            rows.append(row("scribe_source", signal["code"], signal.get("key", "ExposeData"),
                            {**old_loc, "path": old_loc["file"]} if old_loc else None,
                            {**new_loc, "path": new_loc["file"]} if new_loc else None,
                            before=prior, after=current, risk=signal["message"]))
    return rows, unknowns + save_unknowns


def compare(mode, old, new):
    operation = f"{OPERATION}.{mode}"
    old, new = (Path(path).expanduser().resolve() for path in (old, new))
    for path in (old, new):
        if not (path.is_dir() if mode == "mod" else path.is_file()):
            return error(operation, "not_found", f"input does not exist: {path}")
    if mode == "api":
        rows, unknowns = api_diff(old, new), ["Method bodies and runtime behavior are unverified."]
    elif mode == "def":
        a, old_hash = read_tree(old)
        b, new_hash = read_tree(new)
        rows = list(xml_diff((a, old, old_hash), (b, new, new_hash), str(a.tag)))
        unknowns = ["Raw XML comparison leaves inheritance, patch effects and runtime behavior unverified."]
    else:
        rows, unknowns = mod_diff(old, new)
        unknowns.append("Raw XML and DLL discovery covers both trees, including version folders. Active content and save reload remain unverified.")
    return envelope(operation, "found" if rows else "unchanged", results=rows,
                    old=str(old), new=str(new), unknowns=unknowns,
                    evidence=[item["evidence_id"] for item in rows],
                    migration_risks=[item["evidence_id"] for item in rows if "migration_risk" in item])


def main():
    parser = JsonArgumentParser(OPERATION, description=__doc__)
    parser.add_argument("mode", choices=("api", "def", "mod"))
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = compare(args.mode, args.old, args.new)
    except (OSError, ValueError, RuntimeError, etree.XMLSyntaxError, subprocess.TimeoutExpired) as exc:
        report = error(f"{OPERATION}.{args.mode}", "tool_failure", str(exc))
    if args.json:
        return emit(report)
    for item in report["results"]:
        print(f"{item['change']} {item['kind']} {item['key']}")
        if item["before"] is not None or item["after"] is not None:
            print(f"  {item['before']} → {item['after']}")
        if item.get("migration_risk"):
            print(f"  {item['migration_risk']}")
    if report["status"] == "unchanged":
        print("No changes found in the compared inputs.")
    for message in (*report["warnings"], *report["unknowns"]):
        print(f"? {message}")
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
