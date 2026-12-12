"""Review one mod's translations and texture references without starting the game."""
from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from lxml import etree

from rimkit import check, effective, sources
from rimkit.defschema import Inheritance
from rimkit.mechanics import strip_comments
from rimkit.modprofile import project_guards, read_xml
from rimkit.report import JsonArgumentParser, emit, envelope, error, file_hash, with_evidence, with_levels

OPERATION = "rimkit.check.resources"
PLACEHOLDER = re.compile(r"(?<!\{)\{([\w.]+)(?:[,:][^{}]*)?\}(?!\})")
TRANSLATE = re.compile(r'(?<![\w$])"([\w.-]+)"\s*\.\s*Translate\s*\(')
DIRECTION = re.compile(r"_(north|south|east|west)$", re.I)


def resource_files(mod, category, version, active):
    seen = set()
    for folder in mod.folders(version, active):
        base = folder / category
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            key = path.relative_to(base).as_posix()
            if key not in seen and path.is_file() and not path.name.startswith("."):
                seen.add(key)
                yield key, path


def textures(mods, version, active):
    paths = defaultdict(set)
    for mod in mods:
        for relative, _ in resource_files(mod, "Textures", version, active):
            path = Path(relative)
            if path.suffix.lower() not in {".png", ".dds", ".jpg", ".jpeg", ".tga"}:
                continue
            stem = path.with_suffix("").as_posix()
            for name in {stem, DIRECTION.sub("", stem), stem.rpartition("/")[0]} - {""}:
                paths[name.casefold()].add(name)
    return paths


def injected_value(tree, definitions, inheritance, tag, key):
    """Only unambiguous Def and XML paths are usable as a translation baseline."""
    name, *steps = key.split(".")
    targets = definitions[tag, name]
    if len(targets) != 1 or not steps:
        return None
    raw = targets[0]
    if raw.get("ParentName"):
        effective._ancestor_names(tree, raw)
    node = inheritance.get(raw)
    for step in steps:
        if step.isdecimal():
            children = node.findall("li")
            if int(step) >= len(children):
                return None
            node = children[int(step)]
        else:
            children = [child for child in node if child.tag == step]
            if len(children) != 1:
                return None
            node = children[0]
    return (node.text or "").strip() if not len(node) else None


def audit(args):
    profile, mod, data, history = effective._configure(args.profile, args.mod)
    tree = data["merged"]
    project_guards(tree, data["active"])
    active = data["active"] or {mod.id}
    version = profile.release if profile else "1.6"
    mods = [mod] + ([profile.resolve(pid) for pid in profile.order if pid != mod.id] if profile else [])
    warnings, unknowns = [], []
    if not profile:
        warnings.append("No profile. Optional packages and external resources may be missing.")
    elif mod.id not in profile.active:
        warnings.append(f"{mod.id} is inactive. Checking the local candidate after this profile.")
    if history.uncertain:
        unknowns.append("Incomplete patch replay. Injected values and texture references may differ in game.")
    inventory = textures(mods, version, active)
    definitions = defaultdict(list)
    inheritance = Inheritance(tree)
    findings, counts = {"error": [], "review": []}, Counter()
    digest = lru_cache(maxsize=256)(file_hash)

    def finding(kind, path, line, key, detail, severity="review"):
        counts[severity] += 1
        if len(findings[severity]) < args.limit:
            row = {"kind": kind, "severity": severity, "key": key, "file": str(path),
                   "line": line, "detail": detail}
            findings[severity].append(with_evidence(row, {"source_kind": "mod_resource", "input_sha256": digest(path)}))

    for top in tree:
        definitions[top.tag, (top.findtext("defName") or "").strip()].append(top)
        source = data["origins"].get(top)
        if not source or not Path(source).is_relative_to(mod.path):
            continue
        for node in top.iter("texPath", "uiIconPath"):
            path = (node.text or "").strip().replace("\\", "/")
            if not path:
                continue
            names = inventory.get(path.casefold(), set())
            if path in names or check.vanilla_texture(path):
                continue
            if names:
                finding("texture_case", source, top.sourceline, path, "Check case against " + ", ".join(sorted(names)))
            else:
                finding("texture_unresolved", source, top.sourceline, path,
                        "No matching loose texture or known vanilla path. Check dependencies and bundles.")

    entries, languages = {}, set()
    for key, path in resource_files(mod, "Languages", version, active):
        parts = key.split("/")
        if len(parts) < 3 or not key.lower().endswith(".xml"):
            continue
        lang, category = parts[:2]
        if category == "Keyed":
            tag = ""
        elif category == "DefInjected" and len(parts) >= 4:
            tag = parts[2]
        else:
            continue
        root = read_xml(path)
        if root.tag != "LanguageData":
            finding("language_root", path, root.sourceline, lang, "Expected <LanguageData>.", "error")
            continue
        languages.add(lang)
        for node in root:
            if not isinstance(node.tag, str):
                continue
            identity = lang, tag, node.tag
            if identity in entries:
                first, previous = entries[identity]
                finding("duplicate_key", path, node.sourceline, node.tag,
                        f"Also defined at {first}:{previous.sourceline}", "error")
            else:
                entries[identity] = path, node

    for (lang, tag, key), (path, node) in entries.items():
        value = "".join(node.itertext()).strip()
        if not value:
            finding("empty_translation", path, node.sourceline, key, "Empty translation.")
        if tag:
            baseline = injected_value(tree, definitions, inheritance, tag, key)
            if baseline is None:
                finding("unresolved_injection", path, node.sourceline, key,
                        f"Cannot resolve {tag} XML path. Verify generated fields and list keys in game.")
                continue
        elif lang == "English":
            missing = sorted(other for other in languages if (other, "", key) not in entries)
            if missing:
                finding("missing_translation", path, node.sourceline, key, "Missing from " + ", ".join(missing))
            continue
        elif ("English", "", key) not in entries:
            finding("missing_baseline", path, node.sourceline, key, "No local English Keyed entry.")
            continue
        else:
            baseline = "".join(entries["English", "", key][1].itertext())
        expected, actual = set(PLACEHOLDER.findall(baseline)), set(PLACEHOLDER.findall(value))
        if expected != actual:
            finding("placeholder_difference", path, node.sourceline, key,
                    f"Expected {sorted(expected)}, found {sorted(actual)}. Verify grammar and argument names.")

    for folder in sources.source_dirs(mod.path, mod.folders(version, active)):
        for path in sorted(folder.rglob("*.cs")):
            if set(path.relative_to(folder).parts) & {"obj", "bin"}:
                continue
            body = strip_comments(path.read_text(encoding="utf-8-sig", errors="replace"))
            for match in TRANSLATE.finditer(body):
                key = match[1]
                if ("English", "", key) not in entries:
                    finding("external_key", path, body.count("\n", 0, match.start()) + 1, key,
                            "Literal Translate call has no local English key. Check game and dependency keys.")
    rows = (findings["error"] + findings["review"])[:args.limit]
    status = "invalid_input" if counts["error"] else "unchecked" if unknowns else "found" if rows else "clean"
    return envelope(OPERATION, status, results=rows, truncated=sum(counts.values()) > len(rows),
                    evidence=[row["evidence_id"] for row in rows], warnings=warnings, unknowns=unknowns,
                    counts=dict(counts), package=mod.id, languages=sorted(languages), entries=len(entries),
                    profile=str(profile.config) if profile else None)


def main():
    ap = JsonArgumentParser(OPERATION, description=__doc__)
    ap.add_argument("mod", metavar="DIR")
    ap.add_argument("--profile", metavar="PATH")
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not 1 <= args.limit <= 500:
        ap.error("--limit must be between 1 and 500")
    try:
        report = audit(args)
    except (OSError, ValueError, etree.LxmlError) as exc:
        report = error(OPERATION, "source_missing" if isinstance(exc, OSError) else "invalid_input", str(exc))
    if args.json:
        return emit(with_levels(report))
    for warning in report["warnings"] + report["unknowns"]:
        print("? " + warning, file=sys.stderr)
    if "package" in report:
        counts = report["counts"]
        print(f"{report['package']} · {report['entries']} translation entries · "
              f"{counts.get('error', 0)} errors · {counts.get('review', 0)} to review")
    for row in report["results"]:
        print(f"{row['file']}:{row['line']} [{row['severity']}/{row['kind']}] {row['key']}  {row['detail']}")
    if report["truncated"]:
        print("More findings available. Raise --limit.")
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
