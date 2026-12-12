"""Compare supported XML replay across read-only RimWorld profile variants."""

import os
import sys
from collections import Counter, defaultdict
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from lxml import etree

from rimkit import check, effective
from rimkit.defschema import Inheritance
from rimkit.modprofile import (
    Mod, Profile, package_id, package_ids, project_guards, read_xml, xml_requirements,
)
from rimkit.report import JsonArgumentParser, emit, envelope, error, sha256, with_levels


OPERATION = "rimkit.check.compatibility"
CORE = "ludeon.rimworld"
LIMITATIONS = (
    "Static XML only. Game-loader behavior, C# patches and gameplay are unchecked.",
    "Effective comparison covers the target mod's Defs, patch targets and their ParentName descendants.",
    "Declared dependencies and load order are checked for the target mod and its required dependencies.",
)


def _loads(mod, version, field):
    return mod.metadata(field, version, "li/text()")


def _dependencies(mod, version):
    return mod.metadata("modDependencies", version, "li/packageId/text()")


def _required(profile, mod):
    graph = {}
    pending = [CORE, mod.id]
    for package in pending:
        if package in graph:
            continue
        copies = profile.installed.get(package, ())
        required = _dependencies(copies[0], profile.version) if len(copies) == 1 else ()
        graph[package] = required
        pending.extend(required)
    ranked = [package for package in profile.order if package in graph]
    ranked.extend(package for package in graph if package not in profile.active)
    sorter = TopologicalSorter()
    for package in ranked:
        sorter.add(package, *graph[package])
    try:
        ordered = tuple(sorter.static_order())
    except CycleError as exc:
        return tuple(ranked), f"Declared dependency cycle: {' -> '.join(exc.args[1])}"
    return ordered, None


def _optional(profile, mod, required):
    """Find active DLC and packages named by the target's conditional inputs."""
    data_dir = check.ENV.content_dir("Data").resolve()
    optional = {package for package in profile.order
                if profile.resolve(package).path.parent.resolve() == data_dir}
    for field in ("loadAfter", "loadBefore", "forceLoadAfter", "forceLoadBefore"):
        optional.update(_loads(mod, profile.version, field))
    names = defaultdict(set)
    for package in profile.order:
        mod_name = profile.resolve(package).about.findtext("name", "").strip().casefold()
        if mod_name:
            names[mod_name].add(package)
    paths = [path for path in mod.path.iterdir() if path.name.casefold() == "loadfolders.xml"]
    for category in ("Defs", "Patches"):
        paths.extend(mod.files(category, "*.xml", profile.release, profile.active))
    for path in paths:
        try:
            root = read_xml(path)
        except (OSError, etree.XMLSyntaxError):
            continue  # Replay surfaces unreadable XML in the relevant scenario.
        for node in root.iter():
            if not isinstance(node.tag, str):
                continue
            all_of, any_of = xml_requirements(node)
            optional.update(all_of | any_of)
            for attribute in ("IfModActive", "IfModActiveAll", "IfModNotActive"):
                optional.update(package_ids(node.get(attribute, "").split(",")))
            if node.get("Class", "").removeprefix("Verse.") == "PatchOperationFindMod":
                for name in node.xpath("./mods/li/text()"):
                    optional.update(names[name.strip().casefold()])
    return tuple(package for package in profile.order if package in optional and package not in required)


def _orders(profile, mod, required, without, alternatives):
    yield "selected", profile.order
    yield "required_only", tuple(package for package in required
                                  if len(profile.installed.get(package, ())) == 1)
    if optional := _optional(profile, mod, required):
        yield "without_optional", tuple(package for package in profile.order if package not in optional)
    if without:
        removed = set(without)
        if invalid := (removed - profile.active) | (removed & {CORE, mod.id}):
            raise ValueError(f"--without requires removable active package IDs: {', '.join(sorted(invalid))}")
        yield "without_requested", tuple(package for package in profile.order if package not in removed)
    for index, values in enumerate(alternatives, 1):
        specified = [package_id(package) for value in values for package in value.split(",")]
        if len(specified) < 2 or len(set(specified)) != len(specified) or set(specified) - profile.active:
            raise ValueError("--order requires at least two distinct active package IDs")
        # Reorder just the named slots so an order experiment keeps the same active mods.
        replacement = iter(specified)
        reordered = tuple(next(replacement) if package in specified else package for package in profile.order)
        yield f"alternative_order_{index}", reordered


def _metadata_issues(profile, required):
    issues = []
    positions = {package: index for index, package in enumerate(profile.order)}
    for package in required:
        if package not in positions:
            issues.append(f"Required package {package} is inactive or its installation is unavailable")
            continue
        mod = profile.resolve(package)
        before = set(_dependencies(mod, profile.version))
        after = set()
        for field in ("loadAfter", "forceLoadAfter"):
            before.update(_loads(mod, profile.version, field))
        for field in ("loadBefore", "forceLoadBefore"):
            after.update(_loads(mod, profile.version, field))
        for other in sorted(before & positions.keys()):
            if positions[other] >= positions[package]:
                issues.append(f"{package} declares it should load after {other}")
        for other in sorted(after & positions.keys()):
            if positions[other] <= positions[package]:
                issues.append(f"{package} declares it should load before {other}")
        for other in sorted(set(_loads(mod, profile.version, "incompatibleWith")) & profile.active):
            issues.append(f"{package} declares an incompatibility with {other}")
    return issues


def _scenario(profile, mod, label, order, required, cycle):
    variant = profile.with_order(order)
    issues = _metadata_issues(variant, required)
    if cycle:
        issues.append(cycle)
    row = {
        "scenario": label, "load_order": list(order),
        "removed": [package for package in profile.order if package not in variant.active],
        "added": [package for package in order if package not in profile.active],
        "issues": issues, "unknowns": [], "warnings": [], "operation_counts": {},
        "operations": [], "changes": [], "comparison_status": "unchecked",
    }
    try:
        _, _, data, history = effective._configure(mod_path=mod.path, replay_profile=variant)
    except (OSError, ValueError, etree.XMLSyntaxError) as exc:
        row["unknowns"].append(str(exc))
        return row, None, set()
    target_rows = [entry for entry in history.rows if entry["package"] == mod.id]
    row["operation_counts"] = dict(Counter(entry["status"] for entry in target_rows))
    first_issue = next((entry for entry in history.rows if entry["status"] in {"failed", "unchecked"}), None)
    if first_issue:
        location = f'{first_issue["source_file"]}:{first_issue["source_line"] or "?"}'
        diagnostic = f'{location} {first_issue["warnings"][-1]}'
        if first_issue["package"] == mod.id and first_issue["status"] == "failed":
            issues.append(diagnostic)
        else:
            row["unknowns"].append(diagnostic)
    row["operations"] = [
        {key: entry[key] for key in ("source_file", "source_line", "operation_type", "xpath", "status",
                                     "actual_matches", "warnings", "unknowns", "evidence_id")}
        for entry in target_rows
    ]
    row["warnings"] = [warning for entry in target_rows for warning in entry["warnings"]
                       if " ignored on <" in warning]
    tree = data["merged"]
    keys = data["own_defs"] | history.def_targets.get(mod.id, set())
    parents = {node.get("Name") for node in tree if check.def_key(node) in keys and node.get("Name")}
    parents.update(name for _, name in keys if name)
    project_guards(tree, variant.active)
    keys.update(check.def_key(node) for node in effective._descendants(tree, parents))
    return row, tree, {key for key in keys if key[1]}


def _snapshot(tree, focus, row):
    defs = defaultdict(list)
    parents = Counter()
    for node in tree:
        key = check.def_key(node)
        if key in focus:
            defs[key].append(node)
        if name := node.get("Name"):
            parents[name] += 1
    inheritance = Inheritance(tree)
    snapshot = {}
    diagnostics = row["unknowns"] if row["unknowns"] else row["issues"]
    for key, nodes in sorted(defs.items()):
        label = f"<{key[0]}> {key[1]}"
        if len(nodes) > 1:
            diagnostics.append(f"{label} occurs {len(nodes)} times")
            snapshot[key] = None
            continue
        node = nodes[0]
        ancestor = node
        seen = set()
        while parent := ancestor.get("ParentName"):
            if parents[parent] != 1 or parent in seen:
                reason = "cyclic" if parent in seen else "ambiguous" if parents[parent] else "missing"
                diagnostics.append(f"{label} has {reason} ParentName {parent!r}")
                snapshot[key] = None
                break
            seen.add(parent)
            ancestor = inheritance.named[parent]
        else:
            resolved = inheritance.get(node)
            for field in resolved.xpath(".//*[@MayRequire or @MayRequireAnyOf][not(self::li)]"):
                row["unknowns"].append(f"{label} has an unchecked XML guard on <{field.tag}>")
            xml = etree.tostring(resolved, method="c14n2", with_comments=False, strip_text=True)
            snapshot[key] = sha256(xml)
    return snapshot


def _compare(current, baseline):
    changes = []
    for tag, name in sorted(current.keys() | baseline.keys()):
        key = (tag, name)
        if key in current and current[key] is None or key in baseline and baseline[key] is None:
            continue
        if current.get(key) == baseline.get(key):
            continue
        change = "added" if key not in baseline else "removed" if key not in current else "changed"
        changes.append({"def_type": tag, "name": name, "change": change, "selected_sha256": baseline.get(key),
                        "scenario_sha256": current.get(key)})
    return changes


def _run(profile, mod, without, alternatives):
    required, cycle = _required(profile, mod)
    scenarios = [_scenario(profile, mod, label, order, required, cycle)
                 for label, order in list(_orders(profile, mod, required, without, alternatives))]
    focus = set().union(*(keys for _, _, keys in scenarios))
    baseline = None
    rows = []
    for row, tree, _ in scenarios:
        if tree is not None:
            snapshot = _snapshot(tree, focus, row)
            if row["scenario"] == "selected":
                baseline = snapshot
            elif baseline is not None:
                row["changes"] = _compare(snapshot, baseline)
        row["status"] = "invalid_input" if row["issues"] else "unchecked" if row["unknowns"] else "checked"
        if row["status"] == "checked" and (not rows or rows[0]["status"] == "checked"):
            row["comparison_status"] = "checked"
        rows.append(row)
    return rows, required


def main(args=None):
    parser = JsonArgumentParser(OPERATION, prog="rimkit check compatibility")
    parser.add_argument("mod", type=Path)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--without", action="append", default=[], metavar="PACKAGE")
    parser.add_argument("--order", action="append", nargs="+", default=[], metavar="PACKAGE")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args(args)
    profile_path = options.profile or os.environ.get("RIMWORLD_MODSCONFIG") or check.ENV.mods_config
    try:
        mod = Mod.read(options.mod.resolve())
    except (OSError, ValueError, etree.XMLSyntaxError) as exc:
        return _failure(options.json, "invalid_input", str(exc))
    try:
        profile = Profile(profile_path)
        if profile.version != "1.6":
            raise ValueError(f"unsupported profile version {profile.version}")
        added = mod.id not in profile.active
        order = profile.order + ((mod.id,) if added else ())
        profile = profile.with_order(order, local=mod)
        profile.assert_complete()
    except (OSError, ValueError, etree.XMLSyntaxError) as exc:
        return _failure(options.json, "profile_missing", str(exc))
    try:
        rows, required = _run(profile, mod, package_ids(options.without), options.order)
    except (OSError, ValueError, etree.XMLSyntaxError) as exc:
        return _failure(options.json, "invalid_input", str(exc))
    status = next((status for status in ("invalid_input", "unchecked")
                   if any(row["status"] == status for row in rows)), "checked")
    code = {"checked": 0, "invalid_input": 1, "unchecked": 2}[status]
    warnings = [f"Candidate package {mod.id} was appended to the selected profile"] if added else []
    if options.json:
        evidence = [entry["evidence_id"] for row in rows for entry in row["operations"]]
        return emit(with_levels(envelope(
            OPERATION, status, results=rows, evidence=list(dict.fromkeys(evidence)),
            warnings=warnings, unknowns=list(LIMITATIONS), profile=str(profile.config), package=mod.id,
            required=list(required))), code)
    print(f"Compatibility for {mod.id} using {profile.config}")
    for warning in warnings:
        print(f"  {warning}")
    for row in rows:
        print(f"  {row['scenario']} [{row['status']}]")
        for key in ("removed", "added"):
            if row[key]:
                print(f"    {key} {', '.join(row[key])}")
        if row["scenario"].startswith("alternative_order_"):
            print(f"    {' -> '.join(row['load_order'])}")
        if row["operation_counts"]:
            print("    Patch operations " + ", ".join(f"{key}={value}" for key, value in row["operation_counts"].items()))
        for issue in (*row["issues"], *row["unknowns"], *row["warnings"]):
            print(f"    {issue}")
        for change in row["changes"]:
            print(f"    {change['change']} <{change['def_type']}> {change['name']}")
    for limitation in LIMITATIONS:
        print(limitation)
    return code


def _failure(json_output, status, message):
    if json_output:
        return emit(with_levels(error(OPERATION, status, message)), 2)
    print(f"FAIL {message}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
