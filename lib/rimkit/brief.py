"""Small-model text projections. Producer JSON and evidence IDs stay intact."""
import os


def enabled():
    style = os.getenv("RIMKIT_REPLY_STYLE")
    if style:
        return style == "brief"
    try:
        return 0 < int(os.getenv("RIMKIT_CONTEXT_TOKENS", "32768")) <= 8192
    except ValueError:
        return False


def next_step(payload, report, record):
    """Offer one relevant action, without claiming a suggested check ran."""
    status = payload["status"]
    if status in {"profile_missing", "source_missing", "stale_index"}:
        return "rimkit doctor"
    if status == "not_found":
        return "Check spelling and scope before retrying."
    if payload["operation"] == "rimkit.list_templates" and not payload["ok"]:
        if any("requires --references" in warning for warning in payload.get("warnings", [])):
            return "Pass the mod's references-1.6.json or create a lock with rimkit lock --output LOCK."
        return "Check the task name and prerequisites in the diagnostic."
    if report.get("repair"):
        return None  # The repair supplies its own next step.
    if payload["operation"] == "rimkit.check":
        if not payload["ok"]:
            return "Fix the first diagnostic and recheck the changed file."
        return None
    if payload["operation"] != "rimkit.trace" or not record:
        return None
    for group in record.get("mechanics", []):
        if any(a.get("in") in ("HasJobOnThing", "JobOnThing", "MakeNewToils") for a in group.get("actions", [])):
            return "Check eligibility, cancellation and the success effect in the giver and driver."
    if record.get("xml_class_links"):
        return "Check the effective Def in the selected profile."
    return "Inspect the closest source hit and its caller." if record.get("nearest_example") else None


def trace_rows(record, location):
    """Keep distinct declaration, reference and action evidence, with locations."""
    def at(row):
        return f"{location(row['file'])}:{row.get('line') or '?'}"

    links = record.get("xml_class_links", [])
    bound = {(r["def_type"], r["defName"]) for r in links if "class" in r}
    declarations = []
    for row in links:
        name = (row["def_type"], row["defName"])
        if name in bound and "class" not in row:
            continue
        text = "/".join(name)
        if "class" in row:
            text += f" {row['xml_field']}={row['class']}"
        if row.get("inherited_from"):
            text += " via " + row["inherited_from"]
        declarations.append(f"{text} ({at(row)})")

    groups, refs = [], []
    for row in record.get("mechanics", []):
        if "actions" not in row:
            suffix = " (outside local Defs)" if row.get("local") is False else ""
            if "value" in row:
                suffix += " = " + row["value"]
            if row.get("inherited_from"):
                suffix += " via " + row["inherited_from"]
            refs.append(f"{row['from']} {row['field']} -> {row['to']}{suffix} ({at(row)})")
            continue
        actions = []
        for action in row["actions"]:
            step = f"{action['line']} {action.get('in', '?')} -> {action['action']}"
            for field in ("job", "key", "target"):
                if field in action:
                    step += f" {field}={action[field]}"
            if action.get("local") is False:
                step += " (outside local Defs)"
            actions.append(step)
        groups.append({"class": row["from"], "file": location(row["file"]), "actions": actions})
    groups.sort(key=lambda group: not any(" -> JobMaker.MakeJob" in call for call in group["actions"]))
    return declarations, groups, refs


def action_change(old, new):
    """Only compare a single changed call with matching class, file, line and method."""
    before, after = old.get("inferred", []), new.get("inferred", [])
    if len(before) != len(after) or not before:
        return None
    if any(old.get(k) != new.get(k) for k in old.keys() | new.keys() if k != "inferred"):
        return None
    change = None
    for a, b in zip(before, after):
        if a["class"] != b["class"] or a["file"] != b["file"] or len(a["actions"]) != len(b["actions"]):
            return None
        for left, right in zip(a["actions"], b["actions"]):
            if left == right:
                continue
            site, sep, was = left.partition(" -> ")
            now, _, current = right.partition(" -> ")
            if change or not sep or site != now or "..." in left + right:
                return None
            change = {"file": b["file"], "class": b["class"], "site": site,
                      "previous": was, "current": current}
    return change
