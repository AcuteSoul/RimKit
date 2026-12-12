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
import math
import re
from copy import deepcopy

from lxml import etree

from rimkit import typeindex as rwtypeindex
from rimkit.typeindex import plain, short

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
INTEGER_RANGES = {
    "System.Byte": (0, 255), "System.SByte": (-128, 127),
    "System.Int16": (-32768, 32767), "System.UInt16": (0, 65535),
    "System.Int32": (-(2**31), 2**31 - 1), "System.UInt32": (0, 2**32 - 1),
    "System.Int64": (-(2**63), 2**63 - 1), "System.UInt64": (0, 2**64 - 1),
}
FLOAT_TYPES = {"System.Single", "System.Double", "System.Decimal"}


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

    def incomplete(self, found):
        """External base type name when the chain leaves the indexed assemblies, else None."""
        order, last = self.index.chain(*found)[-1]
        if order is None and plain(last) not in ("System.Object", "System.ValueType", "System.Enum"):
            return plain(last)
        return None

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
    def check(self, def_el, corpus_fields=frozenset(), corpus_tags=frozenset(), partial=False,
              references=None):
        """(errors, unknown subtree notes) for one top-level Def element.

        CORPUS_FIELDS holds (Def tag, child tag) pairs that loaded game data
        uses; a missing field that is in it is reported as unknown (likely a
        [LoadAlias] name, which metadata without attributes cannot see).
        CORPUS_TAGS and PARTIAL (some assembly could not be indexed) turn an
        unresolved Def class into an unknown instead of an error.
        """
        self._corpus = corpus_fields
        self._references = references or {}
        errors, unknowns = [], []
        name = def_el.get("Class") or def_el.tag
        found = self.resolve(name)
        label = describe(def_el, line=False)
        if found is not None and not self.is_def(found) and self.incomplete(found):
            unknowns.append(f"{label}: base {self.incomplete(found)} of {name!r} is not indexed; fields unknown")
            return errors, unknowns
        if found is None and (partial or def_el.tag in corpus_tags):
            unknowns.append(f"{label}: Def class {name!r} is not in the indexed assemblies")
            return errors, unknowns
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
        if self.custom_loaded(found):
            unknowns.append(f"{path}: {short(found[1]['name'])} uses {CUSTOM_LOADER}; its XML values are not schema-checked")
            return
        if found[1].get("kind") == "enum":
            return
        table = self.fields(found)
        folded = {key.casefold(): key for key in table}
        type_short = short(found[1]["name"])
        external = self.incomplete(found)
        for child in el:
            if not isinstance(child.tag, str):
                continue
            where = f"{path}/{child.tag}"
            field = table.get(child.tag)
            if field is None and child.tag.casefold() in folded:
                real = folded[child.tag.casefold()]
                errors.append(f"line {child.sourceline}: {where}: {type_short} field is spelled {real!r}")
                field = table[real]
            if field is None and external:
                unknowns.append(f"{where}: {type_short} derives from {external}, which is not indexed")
                continue
            if field is None and (el.get("Class") or el.tag, child.tag) in getattr(self, "_corpus", ()):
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
        if not children and not el.get("Class"):
            self._scalar(el, type_name, path, errors, unknowns)
            return
        if el.get("Class"):
            found = self.resolve(el.get("Class"))
            if found is None:
                unknowns.append(f"{path}: Class {el.get('Class')!r} is not in the indexed assemblies")
                return
            expected = self.resolve(type_name)
            compatible = self._compatible(found, expected) if expected is not None else None
            if compatible is False:
                errors.append(f"line {el.sourceline}: {path}: Class {el.get('Class')!r} is not compatible "
                              f"with {rwtypeindex.pretty(type_name)}")
            elif compatible is None:
                unknowns.append(f"{path}: Class compatibility with {rwtypeindex.pretty(type_name)} is unknown")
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
            self._scalar(el, type_name, path, errors, unknowns)
            return  # Def reference or inline Def: resolved by the game's cross-reference loader
        self._object(el, found, path, errors, unknowns)

    def _compatible(self, actual, expected):
        expected_name = plain(expected[1]["name"])
        chain = self.chain_names(actual)
        if expected_name in chain:
            return True
        return None if self.incomplete(actual) else False

    def _scalar(self, el, type_name, path, errors, unknowns):
        """Check scalar encodings when metadata gives us a closed, known type."""
        text = (el.text or "").strip()
        if not text:
            return
        base = plain(type_name)
        line = f"line {el.sourceline}: {path}: "
        if base == "System.Boolean":
            if text.casefold() not in {"true", "false", "1", "0"}:
                errors.append(line + f"invalid Boolean value {text!r}; expected true, false, 1 or 0")
            return
        if base in INTEGER_RANGES:
            low, high = INTEGER_RANGES[base]
            if not re.fullmatch(r"[+-]?\d+", text):
                errors.append(line + f"invalid integer value {text!r}")
            else:
                value = int(text)
                if not low <= value <= high:
                    errors.append(line + f"integer value {value} is outside {base} range [{low}, {high}]")
            return
        if base in FLOAT_TYPES:
            try:
                value = float(text)
                if not math.isfinite(value):
                    raise ValueError
                if base == "System.Single" and abs(value) > 3.4028235e38:
                    raise ValueError
            except ValueError:
                errors.append(line + f"invalid {short(base)} value {text!r}")
            return
        found = self.resolve(type_name)
        if found is not None and found[1].get("kind") == "enum":
            choices = {field.get("name") for field in found[1].get("fields", [])
                       if field.get("is_const") and field.get("static_member")}
            if choices and ("," in text or text.lstrip("-").isdigit()):
                unknowns.append(f"{path}: numeric or composite enum requires loader verification")
            elif choices and text not in choices:
                errors.append(line + f"unknown {short(base)} value {text!r}; expected one of "
                              + ", ".join(sorted(choices)))
            elif not choices:
                unknowns.append(f"{path}: enum values for {rwtypeindex.pretty(type_name)} are unavailable")
            return
        if found is not None and self.is_def(found):
            # Def references are checked only when the caller supplied a complete active corpus.
            keys = (plain(found[1]["name"]), short(found[1]["name"]))
            names = next((self._references[k] for k in keys if k in self._references), None)
            if any(n.get("MayRequire") or n.get("MayRequireAnyOf") for n in (el, *el.iterancestors())):
                unknowns.append(f"{path}: conditional Def reference not checked ({text!r})")
            elif names is None:
                unknowns.append(f"{path}: Def reference {text!r} not checked; no active Def corpus supplied")
            elif text not in names:
                errors.append(line + f"{short(base)} reference {text!r} was not found in the active Defs")


def describe(def_el, line=True):
    key = def_el.findtext("defName") or def_el.get("Name")
    text = f"<{def_el.tag}{' ' + key.strip() if key else ''}>"
    return f"{text} line {def_el.sourceline}" if line else text


# -- inheritance (P6) -------------------------------------------------------------
def _forget(element, origin):
    for node in element.iter():
        origin.pop(node, None)


def _merge(current, child, origin):
    """Overlay CHILD onto CURRENT (a parent copy) the way XmlInheritance does it."""
    if (child.get("Inherit") or "").casefold() == "false":
        _forget(current, origin)
        for old in list(current):
            current.remove(old)
        current.text = child.text
        current.extend(deepcopy(c) for c in child)
        return
    current.attrib.clear()
    current.attrib.update(child.attrib)
    elements = [c for c in child if isinstance(c.tag, str)]
    if not elements:
        if (child.text or "").strip():
            _forget(current, origin)
            for old in list(current):
                current.remove(old)
            current.text = child.text
        return
    for c in elements:
        if c.tag == "li":
            current.append(deepcopy(c))
            continue
        existing = next((e for e in current if e.tag == c.tag), None)
        if existing is None:
            current.append(deepcopy(c))
        else:
            _merge(existing, c, origin)
            origin.pop(existing, None)  # the child declares this node itself


class Inheritance:
    """Resolved (ParentName-merged) copies of a Def tree, built lazily per Def."""

    def __init__(self, tree):
        self.named = {el.get("Name"): el for el in tree if isinstance(el.tag, str) and el.get("Name")}
        self.resolved = {}
        self.origin = {}

    def get(self, el, stack=frozenset()):
        if el in self.resolved:
            return self.resolved[el]
        name = el.get("ParentName")
        parent = self.named.get(name) if name else None
        if parent is None or name in stack or parent is el:
            copy = deepcopy(el)
        else:
            source = self.get(parent, stack | {name, el.get("Name")})
            copy = deepcopy(source)
            for a, b in zip(source.iter(), copy.iter()):
                self.origin[b] = self.origin.get(a, name)
            _merge(copy, el, self.origin)
            self.origin.pop(copy, None)
        self.resolved[el] = copy
        return copy


def resolve_inheritance(tree):
    """(resolved copy of TREE, {resolved element: Name of the parent it was inherited from})."""
    inheritance = Inheritance(tree)
    out = etree.Element(tree.tag)
    for el in tree:
        if isinstance(el.tag, str):
            out.append(deepcopy(inheritance.get(el)))
    # deepcopy above loses identity; rebuild the map against the copies.
    origin = {}
    for el, copy in zip([e for e in tree if isinstance(e.tag, str)], out):
        for a, b in zip(inheritance.get(el).iter(), copy.iter()):
            if a in inheritance.origin:
                origin[b] = inheritance.origin[a]
    return out, origin


TOP_STEP = re.compile(r"^/?/?(?:Defs/)?([A-Za-z_][\w.]*)")


def inherited_hint(tree, xpath, *, replacing=True):
    """Message when XPATH matches only after ParentName inheritance, else None.

    Only Defs with the XPath's first element name (or all, if that cannot be
    read) and a ParentName are resolved, so a miss stays cheap.
    """
    step = TOP_STEP.match(xpath.strip())
    tag = step.group(1) if step and step.group(1) not in ("Defs", "node", "text") else None
    candidates = [el for el in tree if isinstance(el.tag, str) and el.get("ParentName")
                  and (tag is None or el.tag == tag)]
    if not candidates:
        return None
    inheritance = Inheritance(tree)
    out = etree.Element(tree.tag)
    origin = {}
    for el in candidates:
        resolved = inheritance.get(el)
        copy = deepcopy(resolved)
        for a, b in zip(resolved.iter(), copy.iter()):
            if a in inheritance.origin:
                origin[b] = inheritance.origin[a]
        out.append(copy)
    try:
        nodes = out.xpath(xpath)
    except etree.XPathError:
        return None
    if not isinstance(nodes, list) or not nodes:
        return None
    owners = {}
    for node in nodes:
        if not isinstance(node, etree._Element) or node not in origin:
            continue
        top, steps = node, []
        while top.getparent() is not None and top.getparent() is not out:
            steps.append(top.tag)
            top = top.getparent()
        owners.setdefault(origin[node], (top.tag, list(reversed(steps))))
    if not owners:
        return None
    parent, (top_tag, steps) = next(iter(owners.items()))
    target = f'Defs/{top_tag}[@Name="{parent}"]' + "".join(f"/{s}" for s in steps)
    others = [name for name in owners if name != parent]
    advice = ("for one child use PatchOperationAdd on the raw child with the named field inside value. "
              if replacing and len(steps) == 1 and len(nodes) == 1 else "")
    return (f"after ParentName inheritance it matches {len(nodes)} node(s) inherited from "
            f"{parent!r}{' (also ' + ', '.join(map(repr, others)) + ')' if others else ''}; "
            f"{advice}"
            f"Only patch the parent ({target}) if all affected children should change")
