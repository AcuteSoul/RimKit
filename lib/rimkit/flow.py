"""Small, source-backed paths through local RimWorld definitions and lifecycle code."""
import re

# Only connect typed fields. Free text and labels are not references.
FIELDS = {"workType": "WorkTypeDef", "job": "JobDef", "jobDef": "JobDef",
          "hediff": "HediffDef", "hediffDef": "HediffDef", "addsHediff": "HediffDef",
          "stat": "StatDef", "ability": "AbilityDef", "gene": "GeneDef", "need": "NeedDef",
          "thinkTreeMain": "ThinkTreeDef", "thinkTreeConstant": "ThinkTreeDef",
          "treeDef": "ThinkTreeDef", "researchPrerequisite": "ResearchProjectDef",
          "race": "ThingDef", "projectile": "ThingDef", "defaultProjectile": "ThingDef",
          "effecterDef": "EffecterDef", "body": "BodyDef", "recipe": "RecipeDef",
          "incidentDef": "IncidentDef", "workSkill": "SkillDef", "workSpeedStat": "StatDef",
          "efficiencyStat": "StatDef"}
LISTS = {"abilities": "AbilityDef", "genes": "GeneDef", "recipes": "RecipeDef",
         "recipeUsers": "ThingDef", "requiredCapacities": "PawnCapacityDef",
         "prerequisites": "ResearchProjectDef", "researchPrerequisites": "ResearchProjectDef"}
STATS = {"statBases", "statOffsets", "statFactors", "equippedStatOffsets"}
ACTION_ROLES = {
    "CanReserveAndReach": "reservation_probe", "CanReserve": "reservation_probe",
    "Reserve": "reservation_attempt",
    "JobMaker.MakeJob": "job_creation", "TryTakeOrderedJob": "job_submission",
    "EndJobWith": "job_end", "EndCurrentJob": "job_end", "ReadyForNextToil": "toil_advance",
    "AddEndCondition": "failure_condition", "AddFinishAction": "toil_finish_action",
    "SetTarget": "target_selection", "AddHediff": "hediff_add", "RemoveHediff": "hediff_remove",
    "GetStatValue": "stat_read", "GainAbility": "ability_add", "RemoveAbility": "ability_remove",
    "AddGene": "gene_add", "RemoveGene": "gene_remove", "TryGetNeed": "need_lookup",
    "TryStartCastOn": "cast_attempt", "GenSpawn.Spawn": "thing_spawn",
    "GenPlace.TryPlaceThing": "thing_placement", "GenRecipe.MakeRecipeProducts": "recipe_products",
    "GenRecipe.PostProcessProduct": "recipe_product_processing", "Rand.Chance": "chance_check",
    "IsHashIntervalTick": "tick_interval_probe", "PatchAll": "harmony_registration",
    "AccessTools.Method": "harmony_target_lookup", "base.ExposeData": "base_save_call",
    "base.PostExposeData": "base_save_call", "base.CompExposeData": "base_save_call",
}
ACTION_FAMILIES = {
    r"FailOn\w*": "failure_condition", r"Toils_\w+\.\w+": "toil_creation",
    r"Scribe_\w+\.Look": "save_binding",
    r"(?:reservationManager|physicalInteractionReservationManager)\.Release": "reservation_release",
}
CALL = re.compile(r"\b(" + "|".join(
    pattern.replace(r"\.", r"\s*\.\s*")
    for pattern in [*map(re.escape, ACTION_ROLES), *ACTION_FAMILIES]
) + r")(?:\s*<[^<>;{}()]+>)?\s*\(")
JOB = re.compile(r'\s*(?:DefDatabase\s*<\s*JobDef\s*>\s*\.\s*GetNamed\s*\(\s*"([\w.]+)"\s*[,)]'
                 r'|(?:[\w.]+\.)?(\w*DefOf)\.(\w+)\s*[,)])')
COMP = re.compile(r"\bcompClass\s*=\s*typeof\s*\(\s*([\w.]+)\s*\)")
NESTED = re.compile(r"\b(?:class|struct|interface|record)\s+\w+[^{};]*\{")
SCRIBE_ARGS = re.compile(r'\s*ref\s+((?:this\s*\.\s*)?\w+(?:\s*\.\s*\w+)*)\s*,\s*"([^"\n]+)"')


def action_role(action):
    if action in ACTION_ROLES:
        return ACTION_ROLES[action]
    return next((role for pattern, role in ACTION_FAMILIES.items() if re.fullmatch(pattern, action)), None)


def source_steps(body, masked, start, end, scopes):
    """Recognize source expressions, not execution order. Exclude nested classes."""
    spans = []
    for nested in NESTED.finditer(masked, start, end):
        depth = 1
        for brace in re.finditer(r"[{}]", masked[nested.end():end]):
            depth += 1 if brace[0] == "{" else -1
            if depth == 0:
                spans.append((nested.start(), nested.end() + brace.end()))
                break
    steps = []
    for pattern in (CALL, COMP):
        for hit in pattern.finditer(masked, start, end):
            if any(a <= hit.start() < b for a, b in spans):
                continue
            action = "compClass" if pattern is COMP else re.sub(r"\s", "", hit[1])
            role = "component_binding" if pattern is COMP else action_role(action)
            row = {"kind": "action", "role": role, "action": action,
                   "line": body.count("\n", 0, hit.start()) + 1}
            for a, b, method in scopes:
                if a < hit.start() < b:
                    row["in"] = method
                    break
            if pattern is CALL and "in" not in row:
                continue
            if pattern is COMP:
                row["target"] = hit[1]
            elif action == "JobMaker.MakeJob":
                target = JOB.match(body, hit.end(), end)
                if target:
                    row["job"] = target[1] or target[3]
                    row["via"] = "GetNamed" if target[1] else "DefOf"
            elif action.startswith("Scribe_"):
                binding = SCRIBE_ARGS.match(body, hit.end(), min(end, hit.end() + 240))
                if binding:
                    row["field"] = re.sub(r"\s", "", binding[1])
                    row["key"] = binding[2]
            steps.append(row)
    return sorted(steps, key=lambda row: row["line"])


def xml_steps(node, name, inheritance, sources, original):
    """Typed XML references and modifiers on the selected raw/inherited Def."""
    for el in node.iterdescendants():
        if not isinstance(el.tag, str):
            continue
        parent = el.getparent().tag
        value = (el.text or "").strip()
        kind = LISTS.get(parent) if el.tag == "li" else FIELDS.get(el.tag)
        named_entry = el.tag != "li" and (parent in STATS or parent == "products" and node.tag == "RecipeDef")
        if not value or len(el) or not (kind or named_entry):
            continue
        owner = inheritance.origin.get(el)
        source = inheritance.named[owner] if owner else original
        raw = next((x for x in source.iter(el.tag) if x.getparent() is not None
                    and x.getparent().tag == parent and (x.text or "").strip() == value), None)
        if named_entry:
            kind = "ThingDef" if parent == "products" else "StatDef"
        yield {"from": f"{original.tag}/{name}", "field": parent if named_entry or el.tag == "li" else el.tag,
               "to": f"{kind}/{el.tag if named_entry else value}",
               **({"value": value} if named_entry else {}),
               "file": sources[source], "line": raw.sourceline if raw is not None else None,
               "status": "inherited_xml" if owner else "exact_xml",
               **({"inherited_from": owner} if owner else {})}
