"""Small, evidence-aware views for MCP text and rimcode patch."""

import json
import os

from rimkit import brief as model_view
from pathlib import Path


def safe_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def reply_limit(operation, *, linked=False, max_bytes=None):
    """Use a declared model window as a hint, enforce limits on UTF-8 bytes."""
    try:
        window = int(os.getenv("RIMKIT_CONTEXT_TOKENS", "32768"))
    except ValueError:
        window = 32768
    tier = 0 if 0 < window <= 8192 else 2 if window >= 65536 else 1
    if operation == "rimkit.trace":
        limits = (2400, 3900, 7800) if linked else (1800, 3000, 4800)
    elif operation in ("rimkit.check", "rimkit.inspect_patch_effect", "rimkit.read_log"):
        limits = (2600, 4800, 9600)
    else:
        limits = (2000, 4000, 6400)
    try:
        ceiling = int(os.getenv("RIMKIT_REPLY_BYTES", "16384"))
    except ValueError:
        ceiling = 16384
    return min(limits[tier], max(1200, ceiling), max_bytes or 16384)


def compact(payload, *, max_bytes=None):
    report = payload.get("result") or {}
    trace = payload["operation"] == "rimkit.trace"
    simple = model_view.enabled()
    template = payload["operation"] == "rimkit.list_templates" and report.get("task")
    rows = report.get("results", [])
    record = rows[0] if trace and rows else {}
    if template:
        rows = [{"task": template, "file": Path(report["template"]).name,
                 "provides": report["provides"], "must_implement": report["must_implement"],
                 "review": report["adaptation_checks"], "slots": report["adaptable"]}]
    linked = any(record.get(k) for k in ("xml_class_links", "il_edges", "mechanics")) or (
        record.get("possible_owner", {}).get("status") == "INFERRED")
    budget = reply_limit(payload["operation"], linked=linked, max_bytes=max_bytes)
    small = budget <= 2600
    detailed = budget > 4800
    out = {k: payload[k] for k in ("ok", "operation", "status", "command_exit_code", "report_id")}
    out.update(truncated=bool(report.get("truncated") or payload.get("truncated")), returned=0)
    brief = out["result"] = {"results": []}

    root = None

    def location(filename):
        path = Path(filename)
        return str(path.relative_to(root)) if root and path.is_relative_to(root) else str(path)

    def clip(text, limit, term=""):
        if len(text) <= limit:
            return text
        out["truncated"] = True
        # On minified XML the hit may be far beyond the first 180 characters.
        pos = text.casefold().find(term.casefold()) if term else -1
        if pos >= 0 and pos + len(term) > limit - 3:
            start = max(0, min(pos - 40, len(text) - limit + 6))
            return "..." + text[start:start + limit - 6] + "..."
        return text[:limit - 3] + "..."

    def shorten(value, field=None):
        if isinstance(value, dict):
            if trace and not detailed and value.get("kind") in ("action", "callback"):
                # The surrounding collection already distinguishes these.
                value = {k: v for k, v in value.items() if k not in ("role", "kind")}
            return {k: shorten(location(v) if root and k == "file" and isinstance(v, str) else v, k)
                    for k, v in value.items() if k not in
                    {"provenance", "evidence", "evidence_id", "evidence_ids", "checked_sources",
                     "assembly_sha256", "input_sha256", "source_report", "file_sha256"}}
        if isinstance(value, list):
            count = 4 if small else 16 if detailed else 8
            # Keep final toils visible after reservation, failures and movement.
            if simple and field == "actions":
                count = max(8, count)
            if len(value) > count:
                out["truncated"] = True
                if simple and field == "actions":
                    return [shorten(row) for row in value[:count-2]] + ["...", shorten(value[-1])]
            return [shorten(row) for row in value[:count]]
        return clip(value, min(1600, budget // 5)) if isinstance(value, str) else value

    def fits():
        return len(safe_json(out).encode()) <= budget

    def include(key, value):
        # Drop trailing items from this section only. A long history or a
        # crowded XML file must not erase the whole answer.
        if isinstance(value, list):
            brief[key] = []
            for item in value:
                brief[key].append(shorten(item))
                if not fits():
                    brief[key].pop()
                    out["truncated"] = True
                    break
            if value and not brief[key]:
                del brief[key]
        else:
            brief[key] = shorten(value)
            if not fits():
                del brief[key]
                out["truncated"] = True

    out["available"] = report.get("available", len(rows))
    if trace and rows:
        snippets = record.get("nearest_example", [])
        out["available"] = sum(record.get("example_sources", {}).values()) or len(snippets)
        context = (report.get("context", {}).get("results") or [{}])[0]
        root = Path(context["root"]) if context.get("root") else None

        term = report.get("scoped", {}).get("query", "")
        count = 1 if small else 6 if detailed else 3
        rows = [dict(file=r["file"], line=r["line"], text=clip(r["text"], 120 if small else 300 if detailed else 180, term))
                for r in snippets[:count]]
    if template:
        out["truncated"] = True
        include("next", "rimkit evidence ID --select content (ID = report_id)")
    if simple:
        step = model_view.next_step(payload, report, record)
        if step:
            include("next", step)
    if "evidence_levels" in report:
        brief["verified"] = [k for k, passed in report["evidence_levels"].items() if passed]
    for key in ("repair", "schema_source", "lookup", "error", "output_tail"):
        if report.get(key):
            include(key, report[key])
    for key in ("warnings", "unknowns"):
        if payload.get(key) and not (key == "warnings" and payload[key] == [report.get("error")]):
            out[key] = []
            for item in payload[key][:(2 if small else 6 if detailed else 4)]:
                if simple and trace and key == "unknowns":
                    item = {"local XML before patches; use --effective for profile replay": "XML before patches",
                            "caller was not established by scoped text search or an available metadata IL graph":
                            "caller unknown"}.get(item, item)
                out[key].append(clip(str(item), 135 if small else 240))
                if not fits():
                    out[key].pop()
                    break
            if len(out[key]) < len(payload[key]):
                out["truncated"] = True
            if not out[key]:
                del out[key]
    if trace and report.get("results"):
        # Keep the mod root once so relative locations remain unambiguous.
        if root:
            include("root", str(root))
            if brief.get("root") != str(root):
                root = None
        for key in ("active", "load_folders"):
            if key in context:
                include(key, context[key])
    def append_hit(row):
        brief["results"].append(shorten(row))
        out["returned"] += 1
        if fits():
            return True
        brief["results"].pop()
        out["returned"] -= 1
        out["truncated"] = True
        return False

    if simple and trace and (record.get("xml_class_links") or record.get("mechanics")):
        xml, groups, refs = model_view.trace_rows(record, location)
        out["truncated"] = True
        if xml:
            include("declared_xml", xml)
        if groups:
            include("inferred", groups)
        if refs:
            include("references", refs)
        if record.get("il_edges"):
            include("il_edges", record["il_edges"][:2])
        if not groups and record.get("possible_owner", {}).get("value"):
            include("possible_owner", record["possible_owner"])
        if rows and (not groups or "inferred" not in brief):
            append_hit(rows[0])
        return out

    # Reserve one example. Spend the next bytes on why it matters before
    # showing more grep hits, review suggestions or duplicate call sites.
    if rows:
        append_hit(rows[0])
    if trace and record:
        links = record.get("xml_class_links", [])
        if links:
            links = sorted(links, key=lambda row: "class" not in row)
            include("xml_class_links", links[:1])
        mechanics = record.get("mechanics", [])
        if mechanics:
            # Show causal leads before scalar modifiers. Put each class's
            # actions together so their file path is paid for just once.
            def order(step):
                actions = step.get("actions", ())
                if any(a.get("job") or a.get("target") for a in actions):
                    return 0
                return 1 if actions else 2
            include("mechanics", sorted(mechanics, key=order))
        owner = record.get("possible_owner", {})
        if owner.get("status") == "INFERRED" and owner.get("value"):
            samples = owner["value"]
            if mechanics:
                samples = [{key: value for key, value in sample.items() if key not in ("type", "review", "end_line", "base_types")}
                           for sample in samples]
            count = 1 if small else 6 if detailed else 2
            if len(samples) > count:
                out["truncated"] = True
            while count and samples:
                include("possible_owner", dict(owner, value=samples[:count]))
                if "possible_owner" in brief:
                    break
                count = min(count - 1, len(samples) - 1)
        for key in ("caller", "exact_api"):
            value = record.get(key)
            if value and value.get("status") != "UNKNOWN":
                include(key, value)
        edges = record.get("il_edges", [])
        if edges:
            incoming = [e for e in edges if e["direction"] == "incoming"]
            outgoing = [e for e in edges if e["direction"] == "outgoing"]
            include("il_edges", incoming[:1] + outgoing[:1] + incoming[1:] + outgoing[1:])
        if len(links) > 1:
            include("xml_class_links", links)
    else:
        for key in ("diagnostics", "alternatives", "unchecked_operations", "hotspots",
                    "patch_history", "suggestions", "output", "levels"):
            if key == "patch_history" and report.get("repair") and not payload["ok"]:
                # The repair already describes the rejected operation.
                if report.get(key):
                    out["truncated"] = True
                continue
            if report.get(key) and not (key == "diagnostics" and report[key] == rows):
                include(key, report[key])
    for row in rows[1:]:
        if not append_hit(row):
            break
    if out["returned"] < out["available"]:
        out["truncated"] = True
    return out


class SessionViews:
    """Bounded, process-local memory of delivered text. Always run the producer first."""

    def __init__(self):
        self.recent = {}

    def update(self, args, current):
        # Exclude display options from the command itself, but never compare
        # views made with different byte caps or across different tools.
        key = (current["operation"], safe_json({k: v for k, v in args.items() if k != "full_view"}))
        previous = self.recent.pop(key, None)
        if current["status"] in {"tool_failure", "source_missing", "stale_index", "profile_missing"}:
            return current
        self.recent[key] = current
        if len(self.recent) > 24:
            del self.recent[next(iter(self.recent))]
        if args.get("full_view") or previous is None:
            return current
        if any(previous[k] != current[k] for k in ("ok", "status", "command_exit_code")):
            return current

        old, new = previous["result"], current["result"]
        if previous == current:
            # Repeated warnings and uncertainty are not claims of success.
            delta = {k: current[k] for k in ("operation", "ok", "status", "command_exit_code",
                                             "report_id", "available")}
            delta.update(delta="unchanged", truncated=True, returned=0, result={"results": []})
        elif model_view.enabled():
            # Never ask a small model to reconstruct a list or merge a diff.
            change = model_view.action_change(old, new)
            if not change:
                return current
            summary = {"inferred_change": change}
            if "next" in new:
                summary["next"] = new["next"]
            if "active" in new:
                summary["active"] = new["active"]
            delta = dict(current, result=summary, delta="changed", returned=0, truncated=True)
        else:
            changed = {k: v for k, v in new.items() if k not in old or old[k] != v}
            removed = sorted(old.keys() - new.keys())
            # Only replace specific rows when their positions are stable.
            # Added or removed items require a replacement of the whole list.
            replace_at = {}
            for key, items in list(changed.items()):
                prior = old.get(key)
                if isinstance(items, list) and isinstance(prior, list) and len(items) == len(prior):
                    changes = {f"{key}.{i}": item for i, item in enumerate(items) if item != prior[i]}
                    if 0 < len(changes) < len(items):
                        replace_at.update(changes)
                        del changed[key]
            # Each changed reply carries the current warnings and unknowns.
            delta = dict(current, delta="changed", based_on=previous["report_id"],
                         result=changed, removed=removed, truncated=True,
                         returned=len(changed.get("results", [])))
            if replace_at:
                delta["replace_at"] = replace_at
                delta["returned"] += sum(k.startswith("results.") for k in replace_at)
            elif not changed and not removed:
                delta["delta"] = "report_changed"
        return delta if len(safe_json(delta).encode()) < len(safe_json(current).encode()) else current
