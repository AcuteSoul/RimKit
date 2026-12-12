"""Focused source checks for Harmony patch bindings and save key continuity.

These are static diagnostics. They deliberately report UNKNOWN when source
syntax, metadata, or the prior save implementation is not available.
"""
import re
import sys
from pathlib import Path

from rimkit.report import emit, envelope, error


LIFECYCLE = {
    "Def": ("PostLoad", "ResolveReferences", "ConfigErrors"),
    "MapComponent": ("MapComponentTick", "ExposeData", "FinalizeInit"),
    "JobDriver": ("TryMakePreToilReservations", "MakeNewToils", "Notify_Starting", "Notify_Ended"),
    "WorkGiver": ("ShouldSkip", "NonScanJob", "HasJobOnThing", "JobOnThing", "PotentialWorkThingsGlobal"),
    "WorkGiver_Scanner": ("ShouldSkip", "PotentialWorkThingsGlobal", "HasJobOnThing",
                          "HasJobOnCell", "JobOnThing", "JobOnCell"),
    "ThinkNode_JobGiver": ("TryGiveJob",),
    "ThinkNode_Conditional": ("Satisfied",),
    "StatWorker": ("GetValueUnfinalized", "FinalizeValue", "ShouldShowFor", "GetExplanationUnfinalized"),
    "StatPart": ("TransformValue", "ExplanationPart"),
    "Gene": ("PostAdd", "PostRemove", "Tick", "TickInterval", "ExposeData"),
    "Ability": ("Activate", "AbilityTick", "ExposeData"),
    "CompAbilityEffect": ("Apply", "Valid", "CanApplyOn"),
    "HediffWithComps": ("PostAdd", "Tick", "TickInterval", "PostRemoved", "ExposeData"),
    "HediffCompProperties": (),
    "CompProperties": (),
    "HediffComp": ("CompPostTick", "CompPostTickInterval", "CompExposeData", "CompShouldRemove", "CompPostPostAdd", "CompPostPostRemoved"),
    "ThingWithComps": ("SpawnSetup", "Tick", "TickInterval", "TickRare", "TickLong", "ExposeData", "PostMake", "DeSpawn", "Destroy"),
    "Building": ("SpawnSetup", "Tick", "TickInterval", "TickRare", "TickLong", "ExposeData", "DeSpawn", "Destroy", "GetGizmos"),
    "ThingComp": ("CompTick", "CompTickInterval", "CompTickRare", "CompTickLong", "PostExposeData", "PostSpawnSetup",
                  "PostDeSpawn", "PostDestroy", "PostPostMake", "CompGetGizmosExtra"),
    "GameComponent": ("GameComponentTick", "GameComponentOnGUI", "ExposeData"),
    "IncidentWorker": ("CanFireNowSub", "TryExecuteWorker"),
    "ModSettings": ("ExposeData", "DoSettingsWindowContents"),
    "ThinkNode": ("TryIssueJobPackage",),
    "Hediff": ("Tick", "TickInterval", "ExposeData", "PostAdd", "PostRemoved", "ShouldRemove"),
    "Need": ("NeedInterval", "ExposeData", "SetInitialLevel", "DrawOnGUI"),
    "RecipeWorker": ("ApplyOnPawn", "AvailableOnNow", "GetPartsToApplyOn", "ConsumeIngredient"),
    "Recipe_Surgery": ("ApplyOnPawn", "AvailableOnNow", "GetPartsToApplyOn", "ConsumeIngredient"),
    "ThinkTree": ("TryGiveJob", "TryIssueJobPackage"),
}

CALLBACK_GROUPS = {
    "save_callback": ("ExposeData", "PostExposeData", "CompExposeData"),
    "reservation_callback": ("TryMakePreToilReservations",),
    "toil_callback": ("MakeNewToils",),
    "work_filter_callback": ("ShouldSkip", "HasJobOnThing", "HasJobOnCell", "PotentialWorkThingsGlobal"),
    "job_selection_callback": ("NonScanJob", "JobOnThing", "JobOnCell", "TryGiveJob", "TryIssueJobPackage"),
    "think_condition_callback": ("Satisfied",),
    "tick_callback": ("Tick", "TickInterval", "TickRare", "TickLong", "CompTick", "CompTickInterval",
                      "CompTickRare", "CompTickLong", "GameComponentTick", "MapComponentTick",
                      "CompPostTick", "CompPostTickInterval", "AbilityTick", "NeedInterval"),
    "spawn_callback": ("SpawnSetup", "PostSpawnSetup"),
    "cleanup_callback": ("DeSpawn", "Destroy", "PostDeSpawn", "PostDestroy", "Notify_Ended",
                         "PostRemoved", "PostRemove", "CompPostPostRemoved"),
    "stat_value_callback": ("TransformValue", "GetValueUnfinalized", "FinalizeValue"),
    "stat_explanation_callback": ("ExplanationPart", "GetExplanationUnfinalized"),
    "ability_effect_callback": ("Activate", "Apply"),
    "recipe_effect_callback": ("ApplyOnPawn", "ConsumeIngredient"),
    "incident_check_callback": ("CanFireNowSub",),
    "incident_execution_callback": ("TryExecuteWorker",),
}
CALLBACK_ROLES = {name: role for role, names in CALLBACK_GROUPS.items() for name in names}
INTERFACE_CALLBACKS = {"IExposable": ("ExposeData",)}
HARMONY_CALLBACKS = ("Prefix", "Postfix", "Finalizer", "Transpiler", "Prepare", "Cleanup", "TargetMethod", "TargetMethods")
_MODIFIERS = r"(?:(?:public|private|internal|protected|partial|new|sealed|abstract|static|override|virtual|unsafe|async|extern)\s+)*"
_DECL = re.compile(r"\b" + _MODIFIERS + r"class\s+(\w+)\s*(?:<[^>{}]+>)?\s*(?::\s*([^{};]+))?\s*\{")
_NAMESPACE = re.compile(r"\bnamespace\s+([\w.]+)\s*([;{])")
_MEMBER = re.compile(r"\b" + _MODIFIERS + r"[\w.<>,?\[\]]+\s+(?:IExposable\.)?(\w+)\s*\([^;{}]*?\)\s*(?:;|\{|=>)")
_PROPERTY = re.compile(r"\b" + _MODIFIERS + r"[\w.<>,?\[\]]+\s+(CompShouldRemove|ShouldRemove)\s*(?:\{|=>)")
_HARMONY_MARKER = re.compile(r"(?:\[|,)\s*(?:HarmonyLib\s*\.\s*)?Harmony(Patch|Prefix|Postfix|Finalizer|Transpiler)\b")


def _declared_bases(clause):
    """Split at the commas between base types, including qualified generic types."""
    clause = re.split(r"\bwhere\b", clause or "", maxsplit=1)[0]
    parts, depth, start = [], 0, 0
    for token in re.finditer(r"[<>,]", clause):
        if token[0] == "<":
            depth += 1
        elif token[0] == ">":
            depth -= 1
        elif depth == 0:
            parts.append(clause[start:token.start()].strip())
            start = token.end()
    parts.append(clause[start:].strip())
    return [re.sub(r"\s+", "", name.split("<", 1)[0]).removeprefix("global::") for name in parts if name]


def _harmony_markers(code, start, brackets):
    markers = set()
    while start:
        start -= 1
        if code[start].isspace():
            continue
        if start not in brackets:
            break
        opening = brackets[start]
        markers.update(_HARMONY_MARKER.findall(code, opening, start + 1))
        start = opening
    return markers


def source_classes(body, *, signals=False, field=None):
    """Match class-level declarations only. Offsets refer to the unmasked source."""
    code = _TOKENS.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), body)
    stack, ends, squares, brackets = [], {}, [], {}
    for token in re.finditer(r"[{}\[\]]", code):
        if token[0] == "{":
            stack.append(token.start())
        elif token[0] == "}" and stack:
            ends[stack.pop()] = token.start()
        elif token[0] == "[":
            squares.append(token.start())
        elif token[0] == "]" and squares:
            brackets[token.start()] = squares.pop()
    namespaces = [(m.end(), len(code) if m[2] == ";" else ends.get(m.end()-1, 0), m[1])
                  for m in _NAMESPACE.finditer(code)]
    class_stack = []
    for decl in _DECL.finditer(code):
        end = ends.get(decl.end()-1)
        if end is None:
            continue
        name = decl[1]
        while class_stack and class_stack[-1][0] <= decl.start():
            class_stack.pop()
        qualified = ".".join([ns for a, b, ns in namespaces if a <= decl.start() < b]
                             + [owner for _, owner in class_stack] + [name])
        class_stack.append((end, name))
        bases = _declared_bases(decl[2])
        base = bases[0].split(".")[-1] if bases else ""
        review = dict.fromkeys(LIFECYCLE.get(base, ()))
        for item in bases:
            review.update(dict.fromkeys(INTERFACE_CALLBACKS.get(item.split(".")[-1], ())))
        harmony = bool(_harmony_markers(code, decl.start(), brackets))
        if harmony:
            review.update(dict.fromkeys(HARMONY_CALLBACKS))
        callbacks, scopes, fields = [], [], []
        # Skip method bodies, properties and nested types in one jump.
        pos = decl.end()
        inspect_members = signals or review or code.find("Harmony", pos, end) >= 0
        while inspect_members and pos < end:
            brace = code.find("{", pos, end)
            stop = end if brace < 0 else brace + 1
            for member in sorted([*_MEMBER.finditer(code, pos, stop), *_PROPERTY.finditer(code, pos, stop)],
                                 key=lambda entry: entry.start()):
                if member[0].startswith(("new ", "return ")):
                    continue
                opening = member.end() - 1
                closing = ends.get(opening, opening) if code[opening] == "{" else (
                    code.find(";", opening, end) if code[opening] == ">" else opening)
                method = member[1]
                if signals and closing > opening:
                    scopes.append((opening, closing, method))
                markers = _harmony_markers(code, member.start(), brackets)
                patch_role = next((role for role in HARMONY_CALLBACKS if role in markers), None)
                if not patch_role and (harmony or "Patch" in markers) and method in HARMONY_CALLBACKS:
                    patch_role = method
                if not patch_role and method not in review:
                    continue
                role = "harmony_" + patch_role.lower() if patch_role else CALLBACK_ROLES.get(method, "lifecycle_callback")
                callbacks.append({"member": method, "line": code.count("\n", 0, member.start(1)) + 1,
                                  "kind": "callback", "role": role})
                if field and closing > opening:
                    match = field.search(code, opening + 1, closing)
                    if match:
                        fields.append({"in": method, "line": code.count("\n", 0, match.start()) + 1})
            pos = ends.get(brace, end) + 1
        extra = {}
        if signals:
            from rimkit.flow import source_steps
            extra["steps"] = source_steps(body, code, decl.end(), end, scopes)
        yield {"type": name, "qualified": qualified, "base": base, **extra,
               **({"base_types": bases} if bases else {}),
               **({"field_sites": fields} if field else {}),
               "line": code.count("\n", 0, decl.start()) + 1,
               "end_line": code.count("\n", 0, end) + 1,
               "review": list(review), "callbacks": callbacks}


def files(root, suffixes):
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in suffixes
                  and not ({"obj", "bin", ".git"} & set(p.relative_to(root).parts)))


# Keep quoted values (including URLs and Scribe keys) and line numbers.
_TOKENS = re.compile(r"""@"(?:""|[^"])*"|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//[^\n]*|/\*.*?\*/""", re.S)


def strip_comments(body):
    return _TOKENS.sub(lambda m: " " + "\n" * m[0].count("\n") if m[0].startswith("/") else m[0], body)


def text(path):
    try:
        return strip_comments(path.read_text(encoding="utf-8-sig", errors="replace"))
    except OSError:
        return ""


def mechanic_clues(root):
    """Report lifecycle entry points to review, without treating absence as failure."""
    rows = []
    for path in files(root, {".cs"}):
        body = text(path)
        for cls in source_classes(body):
            name, base = cls["type"], cls["base"]
            if base not in LIFECYCLE and not cls["callbacks"]:
                continue
            rows.append({"severity": "info", "code": "mechanic_lifecycle", "file": str(path),
                         "line": cls["line"],
                         "type": name, "qualified": cls["qualified"], "base": base,
                         "callbacks_found": [item["member"] for item in cls["callbacks"]],
                         "callback_declarations": cls["callbacks"],
                         "review_callbacks": cls["review"],
                         "message": f"Review the listed lifecycle methods on {name} against its intended behavior."})
    return rows


def harmony(root):
    from rimkit.harmony import inspect_patches
    rows, unknowns = inspect_patches(root, files(root, {".cs"}))
    rows.extend(mechanic_clues(root))
    return rows, unknowns


SCRIBE = re.compile(r"Scribe_[A-Za-z]+\s*\.\s*Look\s*\(\s*ref\s+([^,]+),\s*\"([^\"]+)\"")


def save_keys(root):
    keys, risks, unknowns = {}, [], []
    cs_files = files(root, {".cs"})
    for path in cs_files:
        body = text(path)
        for match in SCRIBE.finditer(body):
            key = match.group(2)
            line = body.count("\n", 0, match.start()) + 1
            keys.setdefault(key, []).append({"file": str(path), "line": line,
                                              "field": match.group(1).strip()})
        for match in re.finditer(r"\boverride\s+void\s+(ExposeData|PostExposeData)\s*\(\s*\)\s*\{", body):
            start = match.end()
            # Only inspect a small source window. This is a conservative textual
            # signal, not a C# parser or proof of the complete method body.
            window = body[start:start + 5000]
            if "Scribe_" not in window:
                continue
            if not re.search(r"\bbase\s*\.\s*" + match[1] + r"\s*\(", window):
                risks.append({"severity": "warning", "code": "base_expose_data_missing", "file": str(path),
                              "line": body.count("\n", 0, match.start()) + 1,
                              "message": "Scribe calls found near ExposeData/PostExposeData without a nearby base call; verify inherited state is saved."})
    if not cs_files:
        unknowns.append("no C# files found")
    return keys, risks, unknowns


def saves(root, old_root=None):
    keys, rows, unknowns = save_keys(root)
    if old_root:
        old, _, prior_unknowns = save_keys(old_root)
        unknowns.extend("prior source: " + issue for issue in prior_unknowns)
    if old_root and not unknowns:
        for key in sorted(set(old) & set(keys)):
            old_fields = {Path(item["field"].replace(".", "/")).name for item in old[key]}
            new_fields = {Path(item["field"].replace(".", "/")).name for item in keys[key]}
            if old_fields != new_fields:
                rows.append({"severity": "info", "code": "save_field_binding_changed", "key": key,
                             "old_locations": old[key], "locations": keys[key],
                             "message": f"Save key {key!r} now binds to a different source field; verify this is an intentional migration."})
        for key in sorted(set(old) - set(keys)):
            rows.append({"severity": "warning", "code": "removed_save_key", "key": key,
                         "old_locations": old[key], "message": f"Save key {key!r} is absent from the current source; existing saves may stop restoring it."})
        for key in sorted(set(keys) - set(old)):
            rows.append({"severity": "info", "code": "added_save_key", "key": key,
                         "locations": keys[key], "message": f"New save key {key!r}; confirm its default and migration behavior."})
    elif old_root:
        unknowns.append("save key comparison skipped because a source tree is unavailable")
    else:
        unknowns.append("prior source was not supplied; changed/renamed save keys cannot be compared")
    for key, locations in keys.items():
        if len(locations) > 1:
            rows.append({"severity": "warning", "code": "duplicate_save_key", "key": key,
                         "locations": locations, "message": f"Save key {key!r} appears at multiple Scribe sites; verify intended shared storage."})
    rows.extend(mechanic_clues(root))
    unknowns.append("static scan only: conditional calls, helper wrappers, generated code, and semantic field migrations may not be detected")
    return rows, unknowns, keys


def run(args):
    json_mode = "--json" in args
    args = [arg for arg in args if arg != "--json"]
    if len(args) < 2 or args[0] not in ("harmony", "saves") or len(args) > (3 if args[0] == "saves" else 2):
        message = "usage: rimkit check harmony DIR | rimkit check saves DIR [OLD_DIR]"
        if json_mode:
            return emit(error("rimkit.check.mechanics", "invalid_input", message), 2)
        print(message, file=sys.stderr)
        return 2
    mode, raw_root, *extra = args
    root = Path(raw_root).expanduser().resolve()
    if not root.is_dir():
        payload = error("rimkit.check." + mode, "not_found", f"directory not found: {root}")
        return emit(payload, 2) if json_mode else (print(payload["warnings"][0], file=sys.stderr) or 2)
    if mode == "harmony":
        rows, unknowns = harmony(root)
        operation = "rimkit.check.harmony"
    else:
        old = Path(extra[0]).expanduser().resolve() if extra else None
        if old is not None and not old.is_dir():
            payload = error("rimkit.check.saves", "not_found", f"prior source directory not found: {old}")
            return emit(payload, 2) if json_mode else (print(payload["warnings"][0], file=sys.stderr) or 2)
        rows, unknowns, keys = saves(root, old)
        operation = "rimkit.check.saves"
    has_errors = any(row.get("severity") == "error" for row in rows)
    status = "invalid_input" if has_errors else ("found" if rows else "checked")
    if json_mode:
        extra = {"save_keys": keys} if mode == "saves" else {}
        payload = envelope(operation, status, results=rows, unknowns=unknowns,
                           checked_directory=str(root), **extra)
        return emit(payload, int(has_errors))
    for row in rows:
        where = f"{row.get('file', '')}:{row.get('line', '')}".rstrip(":")
        print(f"{row.get('severity', 'info').upper()} {where} {row.get('code')}: {row.get('message')}")
    print(f"checked {mode}: {len(rows)} finding(s), {len(unknowns)} limitation(s)")
    for note in unknowns:
        print("UNKNOWN " + note)
    return int(any(row.get("severity") == "error" for row in rows))


def main(args=None):
    return run(list(sys.argv[1:] if args is None else args))


if __name__ == "__main__":
    sys.exit(main())
