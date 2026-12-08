"""Def XML checked against the classes that load it (P5) and XML inheritance (P6).

Field names come from the PE type index (bin/rwtypeindex.py): the Def class is
the tag or its ``Class=`` attribute, its fields are looked up through the whole
base chain, and nested values are followed through field types (``List<T>`` and
``<li Class=...>``, ``comps``, ``modExtensions``, plain nested classes). Types
that load themselves (``LoadDataFromXmlCustom``), dictionaries and types missing
from the indexed assemblies are reported as unknown, not as errors.

``resolve_inheritance`` mirrors the game's ParentName merge closely enough to
tell whether an XPath would match after inheritance and which parent owns the
inherited node.
"""

import difflib
import re
from copy import deepcopy

from lxml import etree

import rwtypeindex
from rwtypeindex import plain, short

DEF_ROOT = "Verse.Def"
LEAF = {
    "System.Boolean", "System.Byte", "System.SByte", "System.Char", "System.Int16", "System.UInt16",
    "System.Int32", "System.UInt32", "System.Int64", "System.UInt64", "System.Single", "System.Double",
    "System.Decimal", "System.String", "System.Type", "System.Object",
}
LISTS = {"System.Collections.Generic.List", "System.Collections.Generic.HashSet",
         "System.Collections.Generic.IEnumerable", "System.Collections.Generic.IList"}
DICTIONARIES = {"System.Collections.Generic.Dictionary", "System.Collections.Generic.SortedDictionary"}
CUSTOM_LOADER = "LoadDataFromXmlCustom"
NAMESPACES = ("Verse.", "RimWorld.")


def generic_args(name):
    """'List`1<Verse.ThingDef>' -> ['Verse.ThingDef']; nested generics kept whole."""
    if "<" not in (name or ""):
        return []
    inner = name[name.index("<") + 1:name.rindex(">")]
    args, depth, start = [], 0, 0
    for i, ch in enumerate(inner):
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(inner[start:i].strip())
            start = i + 1
    args.append(inner[start:].strip())
    return args


def closest(name, choices, n=3):
    found = difflib.get_close_matches(name, choices, n=n, cutoff=0.6)
    if not found:
        folded = name.casefold()
        found = sorted(c for c in choices if folded in c.casefold() or c.casefold() in folded)[:n]
    return found


class DefSchema:
    """Field lookup for Def XML over a rwtypeindex.TypeIndex."""

    def __init__(self, index):
        self.index = index
        self._fields = {}

    # -- types -----------------------------------------------------------
    def resolve(self, name):
        """(order, record) for a type name as XML or metadata spells it, or None."""
        name = (name or "").strip()
        if not name or name.startswith("!"):
            return None
        found = self.index.find(name)
        if not found:
            return None
        # GenTypes prefers Verse/RimWorld for short names; then assembly order.
        return sorted(found, key=lambda item: (not plain(item[1]["name"]).startswith(NAMESPACES), item[0]))[0]

    def chain_names(self, found):
        return [plain(item) if order is None else plain(item["name"])
                for order, item in self.index.chain(*found)]

    def is_def(self, found):
        return DEF_ROOT in self.chain_names(found)

    def custom_loaded(self, found):
        return any(m.get("name") == CUSTOM_LOADER for order, record in self.index.chain(*found)
                   if order is not None for m in record.get("methods", []))

    def fields(self, found):
        """{field name: (field_type, declaring type)} over the base chain; nearest wins."""
        key = (found[0], plain(found[1]["name"]))
        if key not in self._fields:
            table = {}
            for order, record in self.index.chain(*found):
                if order is None:
                    continue
                for field in record.get("fields", []):
                    name = field.get("name", "")
                    if not name or "<" in name or field.get("static_member") or field.get("is_const"):
                        continue
                    table.setdefault(name, (field.get("field_type"), plain(record["name"])))
            self._fields[key] = table
        return self._fields[key]

    # -- checking --------------------------------------------------------
    def check(self, def_el, corpus_fields=frozenset()):
        """(errors, unknown subtree notes) for one top-level Def element.

        CORPUS_FIELDS holds (Def tag, child tag) pairs that loaded game data
        uses; a missing field that is in it is reported as unknown (likely a
        [LoadAlias] name, which metadata without attributes cannot see).
        """
        self._corpus = corpus_fields
        errors, unknowns = [], []
        name = def_el.get("Class") or def_el.tag
        found = self.resolve(name)
        label = describe(def_el, line=False)
        if found is None or not self.is_def(found):
            names = sorted({short(r["name"]) for _, r in self.index.records
                            if r.get("base_type") and "Def" in short(r["name"])})
            hint = closest(short(name), names)
            errors.append(f"line {def_el.sourceline}: {label}: no Def class {name!r} in the indexed assemblies"
                          + (f"; closest: {', '.join(hint)}" if hint else ""))
            return errors, unknowns
        self._object(def_el, found, label, errors, unknowns)
        return errors, unknowns

    def _object(self, el, found, path, errors, unknowns):
        if self.custom_loaded(found) or found[1].get("kind") == "enum":
            return
        table = self.fields(found)
        folded = {key.casefold(): key for key in table}
        type_short = short(found[1]["name"])
        for child in el:
            if not isinstance(child.tag, str):
                continue
            where = f"{path}/{child.tag}"
            field = table.get(child.tag)
            if field is None and child.tag.casefold() in folded:
                real = folded[child.tag.casefold()]
                errors.append(f"line {child.sourceline}: {where}: {type_short} field is spelled {real!r}")
                field = table[real]
            if field is None and (el.getparent() is None or el.getparent().getparent() is None) \
                    and (el.tag, child.tag) in getattr(self, "_corpus", ()):
                unknowns.append(f"{where}: not a field of {type_short} in metadata but used by game Defs "
                                "(LoadAlias?)")
                continue
            if field is None:
                hint = closest(child.tag, list(table))
                errors.append(f"line {child.sourceline}: {where}: {type_short} has no field {child.tag!r}"
                              + (f"; closest: {', '.join(hint)}" if hint else ""))
                continue
            self._value(child, field[0], where, errors, unknowns)

    def _value(self, el, type_name, path, errors, unknowns):
        children = [c for c in el if isinstance(c.tag, str)]
        if not children:
            return  # text value: parsed by the game, not by the schema
        if el.get("Class"):
            found = self.resolve(el.get("Class"))
            if found is None:
                unknowns.append(f"{path}: Class {el.get('Class')!r} is not in the indexed assemblies")
                return
            return self._object(el, found, path, errors, unknowns)
        type_name = type_name or ""
        base = plain(type_name)
        if type_name.endswith("[]"):
            base, args = "System.Collections.Generic.List", [type_name[:-2]]
        else:
            args = generic_args(type_name)
        if base in DICTIONARIES or base.startswith("!") or base in LEAF:
            if base.startswith("!"):
                unknowns.append(f"{path}: generic field type {type_name!r}")
            return
        if base in LISTS:
            item = args[0] if args else ""
            found = self.resolve(item)
            known = found is not None or plain(item) in LEAF
            shorthand = found is not None and self.custom_loaded(found)
            for child in children:
                if child.tag != "li":
                    if known and not shorthand:
                        errors.append(f"line {child.sourceline}: {path}/{child.tag}: "
                                      f"list items of {rwtypeindex.pretty(type_name)} must be <li>")
                    continue
                self._value(child, item, f"{path}/li", errors, unknowns)
            return
        found = self.resolve(type_name)
        if found is None:
            unknowns.append(f"{path}: type {rwtypeindex.pretty(type_name)} is not in the indexed assemblies")
            return
        if self.is_def(found):
            return  # Def reference or inline Def: resolved by the game's cross-reference loader
        self._object(el, found, path, errors, unknowns)


def describe(def_el, line=True):
    key = def_el.findtext("defName") or def_el.get("Name")
    text = f"<{def_el.tag}{' ' + key.strip() if key else ''}>"
    return f"{text} line {def_el.sourceline}" if line else text


# -- inheritance (P6) -------------------------------------------------------------
NOT_INHERITED = ("Name", "Abstract")


def _merge(parent, child, origin, owner):
    """Copy of PARENT overlaid with CHILD the way XmlInheritance does it."""
    if (child.get("Inherit") or "").casefold() == "false":
        return deepcopy(child)
    result = parent
    for key, value in child.attrib.items():
        result.set(key, value)
    elements = [c for c in child if isinstance(c.tag, str)]
    if not elements:
        if (child.text or "").strip():
            for old in list(result):
                result.remove(old)
            result.text = child.text
        return result
    if all(c.tag == "li" for c in elements):
        result.extend(deepcopy(c) for c in elements)
        return result
    for c in elements:
        existing = next((e for e in result if e.tag == c.tag), None)
        if existing is None:
            result.append(deepcopy(c))
        else:
            result.replace(existing, _merge(existing, c, origin, owner))
    return result


def resolve_inheritance(tree):
    """(resolved copy of TREE, {resolved element: parent Name it was inherited from}).

    Every top-level Def with ParentName is replaced by the merge of its resolved
    parent and itself. Elements that came from a parent and were not overridden
    are mapped to the Name of the nearest parent that declares them.
    """
    named = {}
    for el in tree:
        if isinstance(el.tag, str) and el.get("Name"):
            named[el.get("Name")] = el
    resolved = {}
    origin = {}

    def build(el, stack):
        if el in resolved:
            return resolved[el]
        parent_name = el.get("ParentName")
        parent = named.get(parent_name) if parent_name else None
        if parent is None or parent_name in stack:
            copy = deepcopy(el)
        else:
            base = deepcopy(build(parent, stack | {parent_name}))
            # Nodes of the parent copy: remember the parent that owns them.
            for source, target in zip(build(parent, stack | {parent_name}).iter(), base.iter()):
                origin[target] = origin.get(source, parent_name)
            for key in NOT_INHERITED:
                base.attrib.pop(key, None)
            copy = _merge(base, el, origin, parent_name)
            for key in NOT_INHERITED:
                if el.get(key) is not None:
                    copy.set(key, el.get(key))
            origin.pop(copy, None)
        resolved[el] = copy
        return copy

    out = etree.Element(tree.tag)
    for el in tree:
        if isinstance(el.tag, str):
            out.append(build(el, frozenset([el.get("Name")]) if el.get("Name") else frozenset()))
    return out, origin


def inherited_hint(tree, xpath):
    """Message when XPATH matches only after ParentName inheritance, else None."""
    resolved, origin = resolve_inheritance(tree)
    try:
        nodes = resolved.xpath(xpath)
    except etree.XPathError:
        return None
    if not isinstance(nodes, list) or not nodes:
        return None
    owners = {}
    for node in nodes:
        if not isinstance(node, etree._Element):
            continue
        current = node
        while current is not None and current not in origin and current.getparent() is not resolved:
            current = current.getparent()
        if current is None or current not in origin:
            continue
        top = node
        steps = []
        while top.getparent() is not None and top.getparent() is not resolved:
            steps.append(top.tag)
            top = top.getparent()
        owners.setdefault(origin[current], (top.tag, list(reversed(steps))))
    if not owners:
        return None
    parent, (tag, steps) = next(iter(owners.items()))
    target = f'Defs/{tag}[@Name="{parent}"]' + "".join(f"/{s}" for s in steps)
    others = [name for name in owners if name != parent]
    return (f"after ParentName inheritance it matches {len(nodes)} node(s) inherited from "
            f"{parent!r}{' (also ' + ', '.join(map(repr, others)) + ')' if others else ''}; "
            f"patch the parent ({target}) or add the field to the child")
