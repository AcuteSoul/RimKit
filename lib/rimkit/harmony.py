"""Conservative source-to-PE checks for explicit Harmony 2 bindings."""
from collections import defaultdict
import re

from rimkit import check, typeindex

TARGET = re.compile(r'\[\s*(?:HarmonyLib\.)?HarmonyPatch(?:Attribute)?\s*\((.*?)\)\s*\]', re.S)
TYPE = re.compile(r'typeof\s*\(\s*([\w.]+)\s*\)')
NAME = re.compile(r'"(\w+)"|nameof\s*\(\s*(?:[\w.]+\.)?(\w+)\s*\)')
ENTRY = re.compile(r'\b(Prefix|Postfix)\s*\(([^()]*)\)\s*(?:\{|=>)')
PARAM = re.compile(r'(?:(ref|out|in)\s+)?([\w.]+(?:\[\])?)\s+(\w+)')


def _same(source, metadata):
    return source == metadata or typeindex.pretty(source) == typeindex.pretty(metadata)


def _arguments(region, method, owner, finding, unknown):
    names = method.get("parameter_names", [])
    types = method.get("parameter_types", [])
    expected = dict(zip(names, types))
    expected.update({f"__{i}": value for i, value in enumerate(types)})
    expected.update(__result=method["return_type"], __instance=owner)
    state = {}
    entries = list(ENTRY.finditer(region))
    if not entries:
        unknown("no conventional Prefix/Postfix signature found")
    for entry in entries:
        if not entry[2].strip():
            continue
        for param in entry[2].split(","):
            parsed = PARAM.fullmatch(param.strip())
            if not parsed:
                unknown("complex or attributed parameter requires manual binding")
                continue
            modifier, typ, arg = parsed.groups()
            if arg == "__state":
                state[entry[1]] = typ
                if entry[1] == "Prefix" and modifier not in ("ref", "out"):
                    finding("warning", "state_by_value", "Prefix __state is passed by value")
                continue
            if arg == "__instance" and method.get("static_member"):
                finding("error", "static_instance", "__instance on a static target")
            elif arg == "__result" and method["return_type"] == "System.Void":
                finding("error", "void_result", "__result on a void target")
            elif arg in expected:
                target = expected[arg]
                if not _same(typ, target.rstrip("&")) and typ not in ("object", "System.Object"):
                    finding("warning", "argument_type", f"{arg} expects {target}, patch declares {typ}")
                if modifier == "out" and arg != "__result":
                    finding("warning", "out_argument", f"verify assignment to out {arg}")
            elif arg.startswith("__") or not all(names):
                unknown(f"{arg} requires Harmony injection or unavailable parameter metadata")
            else:
                finding("warning", "argument_name", f"{arg} absent from {names}, check HarmonyArgument")
    if len(set(state.values())) > 1:
        finding("warning", "state_type", "Prefix and Postfix __state types differ")


def inspect_patches(root, paths):
    rows, unknowns = [], []
    targets = defaultdict(list)
    schema = None
    for path in paths:
        body = path.read_text(encoding="utf-8-sig", errors="replace")
        if "Harmony" not in body:
            continue
        body = re.sub(r'//[^\n]*|/\*.*?\*/', lambda m: '\n' * m[0].count('\n'), body, flags=re.S)
        attrs = list(TARGET.finditer(body))
        if not attrs:
            unknowns.append(f"{path}: no explicit HarmonyPatch target resolved")
        for i, attr in enumerate(attrs):
            line = body.count("\n", 0, attr.start()) + 1
            def finding(severity, code, message):
                rows.append(dict(file=str(path), line=line, severity=severity, code=code, message=message))
            def unknown(reason):
                unknowns.append(f"{path}:{line}: {reason}")
            types = TYPE.findall(attr[1])
            name = NAME.search(attr[1])
            if not types or not name or "MethodType." in attr[1]:
                unknown("dynamic, split or special target")
                continue
            owner, member = types[0], name[1] or name[2]
            targets[owner, member, tuple(types[1:])].append(f"{path.name}:{line}")
            if schema is None:
                schema = check.def_schema(path)
            if not schema:
                unknown(f"{owner}.{member}: DLL metadata unavailable")
                continue
            found = schema.index.find(owner)
            if len(found) != 1:
                unknown(f"{owner}: {len(found)} candidate types in indexed DLLs")
                continue
            methods = [m for m in found[0][1].get("methods", []) if m["name"] == member]
            if len(types) > 1 or "Type[]" in attr[1]:
                methods = [m for m in methods if len(m["parameter_types"]) == len(types)-1 and
                           all(_same(a, b.rstrip("&")) for a, b in zip(types[1:], m["parameter_types"]))]
            if len(methods) != 1:
                finding("warning", "target_overload", f"{owner}.{member}: {len(methods)} declared matches")
                unknown("verify declaring type and exact parameter types")
                continue
            method = methods[0]
            finding("info", "target_signature", method["signature"])
            region = body[attr.end():attrs[i+1].start() if i+1 < len(attrs) else len(body)]
            _arguments(region, method, owner, finding, unknown)
    for (owner, member, _), sites in targets.items():
        if len(sites) > 1:
            rows.append(dict(severity="warning", code="shared_target",
                             message=f"{owner}.{member} at {', '.join(sites)}. Check patch order."))
    if not targets:
        unknowns.append("no supported explicit Harmony target found")
    return rows, list(dict.fromkeys(unknowns))
