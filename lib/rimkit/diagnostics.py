"""Small repair hints from the observed XML and compiler diagnostics."""
import json
from pathlib import Path
import re

from lxml import etree

from rimkit import typeindex
from rimkit.defschema import closest


# Never derive a replacement operation for a complex predicate or list index.
CHILD_FIELD = re.compile(
    r"""/?Defs/(\w+)\[defName\s*=\s*(['"])([\w.]+)\2\]/(\w+)$""")


def patch_advice(tree, operation, xpath, inherited):
    """Offer one local repair only when raw selection and inheritance agree."""
    match = CHILD_FIELD.fullmatch(xpath)
    if not match:
        return None
    tag, _, name, field = match.groups()
    raw = xpath.rsplit("/", 1)[0]
    hits = tree.xpath(raw)
    if len(hits) != 1:
        return {"cause": f"{len(hits)} raw {tag} matches for {name}",
                "next": f"rimkit find -d {name}"}
    if not inherited:
        return {"cause": f"{field} absent on raw {name}", "next": f"rimkit find -d {name} --effective --mod DIR"}
    if (operation.get("Class", "").removeprefix("Verse.") != "PatchOperationReplace"
            or operation.findtext("order") is not None):
        return {"cause": "inherited field", "next": f"rimkit find -d {name} --effective --mod DIR"}
    value = operation.find("value")
    if value is None or len(value) != 1 or value[0].tag != field or len(value[0]):
        return None
    parent = hits[0].get("ParentName")
    if not parent:
        return None
    siblings = sum(1 for node in tree if node is not hits[0] and node.get("ParentName") == parent)
    action = {"cause": "inherited field", "parent": parent, "other_direct_children": siblings,
              "for_one_child": "PatchOperationAdd", "xpath": raw,
              "next": f"rimkit find -d {parent} --impact --mod DIR"}
    xml = etree.tostring(value, encoding="unicode", with_tail=False)
    if len(xml) <= 180:
        action["value_xml"] = xml
    return action


def cached_types(hashes):
    """Reuse only entries keyed by the exact compiler references. Never build on failure."""
    indexes = []
    for path, digest in hashes.items():
        try:
            index = json.loads((typeindex.cache_dir() / f"{digest}.json").read_text(encoding="utf-8"))
            if (index.get("type_schema") == typeindex.TYPE_SCHEMA and index.get("assembly_sha256") == digest
                    and isinstance(index.get("types"), list)):
                indexes.append(dict(index, assembly=path))
        except (OSError, ValueError, AttributeError):
            continue
    return typeindex.TypeIndex(indexes)


def compiler_advice(diagnostics, hashes):
    index = None
    for row in [d for d in diagnostics if d["severity"] == "error"][:3]:
        code, message = row["code"], row["message"]
        quoted = re.findall(r"'([^']+)'", message)
        advice = {}
        if code in ("CS1061", "CS0117", "CS0122", "CS0246", "CS0103") and quoted:
            owner = quoted[0]
            member = quoted[1] if code in ("CS1061", "CS0117") and len(quoted) > 1 else ""
            if code == "CS0122":
                owner, _, member = owner.rpartition(".")
            if not re.fullmatch(r"[\w.]+", owner) or (member and not re.fullmatch(r"\w+", member)):
                continue
            advice["next"] = "rimkit find " + owner + ("." + member if member else "")
            if index is None:
                index = cached_types(hashes)
            found = index.find(owner)
            if member and len(found) == 1:
                members = [m for order, record in index.chain(*found[0]) if order is not None
                           for m in typeindex.members(record)]
                names = closest(member, sorted({m["name"] for m in members}))
                if names:
                    advice["candidates"] = [m["signature"] for name in names for m in members
                                            if m["name"] == name][:3]
                    advice["next"] = f"rimkit find {owner}.{names[0]}"
            elif found:
                advice["types"] = [record["name"] for _, record in found[:3]]
            elif not member:
                advice["next"] = "rimkit find -f " + owner
        elif code in ("CS1501", "CS1503", "CS7036", "CS0121"):
            advice["next"] = "Compare argument types and ref/out with rimkit find Type.Method"
            if code in ("CS7036", "CS0121") and quoted:
                signature = quoted[-1].split("(")[0]
                if re.fullmatch(r"[\w.]+\.\w+", signature):
                    advice["next"] = "rimkit find " + signature
        elif code == "CS0012":
            advice["next"] = "Check the missing assembly and its provider with rimkit doctor"
        if advice:
            row["repair"] = advice
