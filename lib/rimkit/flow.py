"""Small, source-backed paths through local RimWorld definitions and lifecycle code."""
import re

# Only connect typed fields. Free text and labels are not references.
FIELDS = {"workType": "WorkTypeDef", "job": "JobDef", "jobDef": "JobDef",
          "hediff": "HediffDef", "hediffDef": "HediffDef", "addsHediff": "HediffDef",
          "stat": "StatDef", "ability": "AbilityDef", "gene": "GeneDef",
          "thinkTreeMain": "ThinkTreeDef", "thinkTreeConstant": "ThinkTreeDef",
          "race": "ThingDef", "projectile": "ThingDef", "defaultProjectile": "ThingDef",
          "effecterDef": "EffecterDef", "body": "BodyDef", "recipe": "RecipeDef"}
LISTS = {"abilities": "AbilityDef", "genes": "GeneDef", "recipes": "RecipeDef",
         "recipeUsers": "ThingDef", "requiredCapacities": "PawnCapacityDef",
         "prerequisites": "ResearchProjectDef", "researchPrerequisites": "ResearchProjectDef"}
STATS = {"statBases", "statOffsets", "statFactors", "equippedStatOffsets"}
CALL = re.compile(r"\b(JobMaker\s*\.\s*MakeJob|CanReserveAndReach|CanReserve|Reserve|FailOn\w*|"
                  r"Toils_\w+\.\w+|EndJobWith|EndCurrentJob|AddHediff|RemoveHediff|"
                  r"GetStatValue|GainAbility|RemoveAbility|AddGene|Scribe_\w+\.Look)\s*\(")
JOB = re.compile(r'\s*(?:DefDatabase\s*<\s*JobDef\s*>\s*\.\s*GetNamed\s*\(\s*"([\w.]+)"\s*[,)]'
                 r'|(?:[\w.]+\.)?(\w*DefOf)\.(\w+)\s*[,)])')
COMP = re.compile(r"\bcompClass\s*=\s*typeof\s*\(\s*([\w.]+)\s*\)")
NESTED = re.compile(r"\b(?:class|struct|interface|record)\s+\w+[^{};]*\{")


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
            row = {"action": action, "line": body.count("\n", 0, hit.start()) + 1}
            for a, b, method in scopes:
                if a < hit.start() < b:
                    row["in"] = method
                    break
            if pattern is COMP:
                row["target"] = hit[1]
            elif action == "JobMaker.MakeJob":
                target = JOB.match(body, hit.end(), end)
                if target:
                    row["job"] = target[1] or target[3]
                    row["via"] = "GetNamed" if target[1] else "DefOf"
            elif action.startswith("Scribe_"):
                key = re.match(r'\s*ref\s+[^,;]+,\s*"([^"\n]+)"', body[hit.end():hit.end()+240])
                if key:
                    row["key"] = key[1]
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
        modifier = parent in STATS and el.tag != "li"
        if not value or len(el) or not (kind or modifier):
            continue
        owner = inheritance.origin.get(el)
        source = inheritance.named[owner] if owner else original
        raw = next((x for x in source.iter(el.tag) if x.getparent() is not None
                    and x.getparent().tag == parent and (x.text or "").strip() == value), None)
        yield {"from": f"{original.tag}/{name}", "field": parent if modifier or el.tag == "li" else el.tag,
               "to": f"StatDef/{el.tag}" if modifier else f"{kind}/{value}",
               **({"value": value} if modifier else {}),
               "file": sources[source], "line": raw.sourceline if raw is not None else None,
               "status": "inherited_xml" if owner else "exact_xml",
               **({"inherited_from": owner} if owner else {})}
