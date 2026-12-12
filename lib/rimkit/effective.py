"""Static Def replay, inheritance provenance, impact and patch conflict reports."""
from __future__ import annotations

import os
import sys
from collections import defaultdict
from pathlib import Path

from lxml import etree

from rimkit import check as rwcheck
from rimkit.defschema import Inheritance
from rimkit.modprofile import Mod, Profile


def _label(element):
    return (element.findtext("defName") or element.get("Name") or "").strip()


def _configure(profile_path=None, mod_path=None, *, replay_profile=None, apply_patches=True):
    """Set check.py's read-only profile context and replay raw patch operations."""
    profile = replay_profile
    if profile is None:
        profile_path = profile_path or os.environ.get("RIMWORLD_MODSCONFIG")
        if not profile_path and rwcheck.ENV.mods_config.is_file():
            profile_path = rwcheck.ENV.mods_config
        profile = Profile(profile_path) if profile_path else None
    mod = Mod.read(Path(mod_path).resolve()) if mod_path else None
    if profile:
        if mod and mod.id in profile.active:
            profile = profile.with_order(profile.order, local=mod)
        profile.assert_complete()
        if profile.version != "1.6":
            raise ValueError(f"unsupported profile version {profile.version}")
    rwcheck.profile = profile
    rwcheck.source_config = str(profile.config) if profile else None
    rwcheck.selected_profile = None
    rwcheck.history_replay = bool(profile)
    rwcheck.expected_patch_matches = None
    rwcheck.json_output = False
    rwcheck._data.clear()
    rwcheck._schema.clear()
    rwcheck.def_unknowns.clear()
    rwcheck.def_partial = False

    input_path = str(mod.path / "About" / "About.xml") if mod else None
    data = rwcheck.game_data(input_path, replay_only=True)
    history = rwcheck.PatchHistory(data["merged"], 10000)
    if not apply_patches:
        return profile, mod, data, history
    sources = []
    if profile:
        for order, package in enumerate(profile.order, 1):
            active_mod = mod if mod and package == mod.id else profile.resolve(package)
            sources.extend((path.resolve(), package, order) for path in
                           active_mod.files("Patches", "*.xml", profile.release, data["active"]))
        # A local worktree is useful even before it is enabled in the user's
        # profile. Model its patches after the selected profile as a candidate.
        if mod and mod.id not in profile.active:
            sources.extend((path.resolve(), mod.id, len(profile.order) + 1) for path in
                           mod.files("Patches", "*.xml", profile.release, profile.active | {mod.id}))
    elif mod:
        # Game corpus plus the explicitly selected mod, replayed in that order.
        sources.extend((path.resolve(), mod.id, 1) for path in
                       mod.files("Patches", "*.xml", "1.6", {mod.id}))
    for path, package, order in sources:
        source = rwcheck.PatchSource(path, rwcheck.file_hash(path), package, order, False)
        try:
            root = rwcheck.read_xml(path)
            ops = rwcheck.patch_operations(root)
            for operation in ops:
                try:
                    rwcheck.check_operation(operation, data, history, source)
                except (ValueError, etree.XPathError):
                    # check_operation records the failed/unsupported operation and marks
                    # subsequent state uncertain. Continue to report a partial replay.
                    continue
        except (OSError, ValueError, etree.XMLSyntaxError) as exc:
            state = history.begin(etree.Element("Operation"), source, "file", None, None)
            history.finish(source, state, {}, rwcheck.CheckIncomplete(str(exc)))
    return profile, mod, data, history


def _lookup(tree, name):
    return [el for el in tree if isinstance(el.tag, str) and
            ((el.findtext("defName") or "").strip() == name or el.get("Name") == name)]


def _descendants(tree, names):
    found = set(names)
    affected = []
    selected = set()
    changed = True
    while changed:
        changed = False
        for el in tree:
            parent = el.get("ParentName")
            if parent in found and el not in selected:
                selected.add(el)
                affected.append(el)
                if el.get("Name") and el.get("Name") not in found:
                    found.add(el.get("Name"))
                    changed = True
    return affected


def _ancestor_names(tree, raw):
    """Only claim effective values if this particular chain resolves uniquely."""
    parents = defaultdict(list)
    for el in tree:
        if isinstance(el.tag, str) and el.get("Name"):
            parents[el.get("Name")].append(el)
    names = []
    node = raw
    while node.get("ParentName"):
        name = node.get("ParentName")
        if name in names:
            raise ValueError(f"ParentName cycle: {' -> '.join([*names, name])}")
        if not parents[name]:
            raise ValueError(f"ParentName {name!r} missing for {_label(node)!r}")
        if len(parents[name]) != 1:
            raise ValueError(f"Ambiguous ParentName {name!r}: {len(parents[name])} definitions")
        names.append(name)
        node = parents[name][0]
    return names


def _scope(profile, mod):
    if not profile:
        print("No selected profile: game corpus and local input only. Active load order unknown.")
    elif mod and mod.id not in profile.active:
        print(f"Candidate: {mod.id} is inactive. Simulating it after the selected profile.")


def reverse_matches(tree, targets, exclude=None):
    for top in tree:
        if not isinstance(top.tag, str):
            continue
        label = _label(top)
        if top is exclude or (exclude is None and label in targets):
            continue
        hits = []
        for node in top.iter():
            if not isinstance(node.tag, str):
                continue
            for attr, value in node.attrib.items():
                if value.strip() in targets:
                    hits.append(f"@{attr}={value}")
            value = (node.text or "").strip()
            if value in targets:
                hits.append(f"{node.tag}={value}")
        if hits:
            yield top, hits[:5]


def _reverse_links(tree, targets):
    return [(top.tag, _label(top), hits) for top, hits in reverse_matches(tree, targets)]


def _field_origins(resolved, origin, top):
    # Show each effective XML node's owner. Direct fields are attributed to the
    # selected Def; inherited nodes carry the ParentName source from defschema.
    rows = []
    for node in resolved.iter():
        if not isinstance(node.tag, str) or node is resolved:
            continue
        path = []
        cur = node
        while cur is not resolved and cur is not None:
            path.append(cur.tag)
            cur = cur.getparent()
        owner = origin.get(node)
        value = (node.text or "").strip()
        if value:
            desc = f"{ '/'.join(reversed(path)) } = {value[:100]}"
        else:
            desc = "/".join(reversed(path))
        rows.append((desc, f"inherited from {owner}" if owner else f"defined on {_label(top) or top.tag}"))
    return rows


def _matching_history(history, names):
    report = history.report()
    rows = []
    if report["truncated"]:
        print("Partial patch history: some selections, operations or XML values were clipped.")
    for entry in report["patch_history"]:
        selected = entry.get("selected_nodes", [])
        if any(node.get("def_name_or_abstract") in names for node in selected):
            rows.append(entry)
    return rows


def _print_history(rows):
    if not rows:
        print("Patch history: no recorded operation selected this Def.")
        return
    print("Patch history:")
    for row in rows:
        order = f" load#{row['load_order']}" if row.get("load_order") is not None else ""
        print(f"  {row.get('package') or '?'}{order}: {row.get('operation_type')} "
              f"{row.get('xpath') or ''} [{row.get('status')}; changed={row.get('changed')}]")


def _effective(name, profile_path=None, mod_path=None, impact=False):
    profile, mod, data, history = _configure(profile_path, mod_path)
    _scope(profile, mod)
    tree = data["merged"]
    if data["active"] is not None:
        from rimkit.modprofile import project_guards
        project_guards(tree, data["active"])
    matches = _lookup(tree, name)
    if not matches:
        raise ValueError(f"Def or abstract parent {name!r} was not found in the selected corpus")
    if impact:
        roots = {el.get("Name") for el in matches if el.get("Name")}
        affected = _descendants(tree, roots)
        links = _reverse_links(tree, {name, *roots})
        print(f"Impact of {name}:")
        print(f"  ParentName descendants ({len(affected)}):")
        for el in affected:
            print(f"    <{el.tag}> {_label(el) or el.get('Name')}")
        print(f"  Direct reverse links ({len(links)}):")
        for tag, label, hits in links:
            print(f"    <{tag}> {label}: {', '.join(hits)}")
        rows = _matching_history(history, {name, *roots})
        _print_history(rows)
        if history.uncertain:
            print("UNCERTAIN: patch replay was partial; impact may omit later effects.")
        print("Reverse links use exact Def-name text/attribute matches; dynamic references are not inferred.")
        return

    if len(matches) > 1:
        tags = ", ".join(sorted({el.tag for el in matches}))
        raise ValueError(f"Ambiguous Def {name!r}: {len(matches)} matches ({tags}) in the selected corpus")
    raw = matches[0]
    ancestors = _ancestor_names(tree, raw)
    inheritance = Inheritance(tree)
    result = inheritance.get(raw)
    origin_map = {node: inheritance.origin[node] for node in result.iter()
                  if node in inheritance.origin}
    print(f"Effective Def: <{result.tag}> {name}")
    print(etree.tostring(result, encoding="unicode", pretty_print=True).strip())
    print("Field provenance:")
    for field, owner in _field_origins(result, origin_map, raw):
        print(f"  {field}: {owner}")
    rows = _matching_history(history, {name, *ancestors, raw.get("Name") or name})
    _print_history(rows)
    if history.uncertain:
        print("UNCERTAIN: patch replay was partial; effective values after an unsupported or failed operation may be incomplete.")
    else:
        print("Patch replay: supported static operations in selected load order; no game loader was run.")


def _conflicts(profile_path=None, mod_path=None):
    profile, mod, data, history = _configure(profile_path, mod_path)
    _scope(profile, mod)
    report = history.report()
    if report["truncated"]:
        print("Partial patch history: some selections, operations or XML values were clipped.")
    rows = report["hotspots"]
    categories = defaultdict(list)
    for row in rows:
        categories[row["kind"]].append(row)
    # Repeated selected-node edits, removals and parent-level edits are surfaced
    # from history even if the existing cross-mod hotspot detector has no pair.
    by_node = defaultdict(list)
    for row in report["patch_history"]:
        for node in row.get("selected_nodes", []):
            by_node[node.get("id")].append((row, node))
    repeated = []
    for node_id, events in by_node.items():
        mutations = [(row, node) for row, node in events
                     if row.get("operation_type") not in ("PatchOperationTest", "PatchOperationConditional")
                     and node.get("changed")]
        if len(mutations) > 1:
            repeated.append((node_id, mutations))
    print("Patch conflict review:")
    if not rows and not repeated and not history.uncertain and not report["truncated"]:
        print("  No repeated changes or cross-mod hotspots were detected.")
    for category, entries in sorted(categories.items()):
        print(f"  {category} ({len(entries)}):")
        for row in entries:
            print(f"    {', '.join(row.get('packages') or [])}: operations {', '.join(map(str, row.get('operations', [])))}; "
                  f"nodes {', '.join(row.get('node_ids') or [])}")
    if repeated:
        print(f"  repeated edits to a selected node ({len(repeated)}):")
        for node_id, events in repeated:
            trail = " -> ".join(
                f"{row.get('package')}:{_xml_summary(node.get('before'))}"
                f"->{_xml_summary(node.get('after'))}"
                for row, node in events)
            print(f"    {node_id}: {trail}")
    if history.uncertain:
        print("UNCERTAIN: replay includes unsupported or failed patch operations; later conflict results may be incomplete.")
    print("Review includes static XML patch targets only; game loader branches and dynamic behavior remain unknown.")


def _xml_summary(value):
    """Compact history XML into a simple tag=value label for transitions."""
    if not isinstance(value, dict) or not value.get("xml"):
        return "?"
    try:
        node = etree.fromstring(value["xml"].encode())
    except etree.XMLSyntaxError:
        return "?"
    text = (node.text or "").strip()
    return f"{node.tag}={text}" if text else node.tag


def main(args=None):
    args = list(sys.argv[1:] if args is None else args)
    if args and args[0] == "conflicts":
        args.pop(0)
        action = "conflicts"
    elif len(args) >= 3 and args[0] == "-d" and args[2] in ("--effective", "--impact"):
        name, mode = args[1], args[2]
        args = [args[0], args[1], *args[3:]]
        action = mode[2:]
    else:
        raise ValueError("use rimkit find -d NAME --effective|--impact or rimkit check conflicts")
    profile_path = mod_path = None
    while args:
        option = args.pop(0)
        if option == "-d":
            if not args: raise ValueError("-d requires a Def name")
            args.pop(0)
        elif option in ("--profile", "--mod"):
            if not args: raise ValueError(f"{option} requires a path")
            value = args.pop(0)
            if option == "--profile": profile_path = value
            else: mod_path = value
        else:
            raise ValueError(f"unknown effective option: {option}")
    if action == "conflicts":
        _conflicts(profile_path, mod_path)
    else:
        _effective(name, profile_path, mod_path, action == "impact")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, etree.XMLSyntaxError) as exc:
        sys.exit(f"FAIL {exc}")
