#!/usr/bin/env python3
"""Route a mod task to a local template and return its evidence and validation commands."""

import argparse
import json
import re
import sys
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from lxml.etree import XMLSyntaxError

from rwbuild import CATALOG, pinned_dlls, read_json
from rwprofile import Profile


CORE = "ludeon.rimworld"


def adapt_text(source, template, settings):
    slots = template["adapt"]
    replacements = {}
    seen = set()
    for setting in settings:
        key, sep, value = setting.partition("=")
        if not sep or key not in slots or key in seen:
            raise ValueError(f"invalid or duplicate adaptation {setting!r}; available: {', '.join(slots)}")
        seen.add(key)
        if key == "label":
            if not value.strip() or any(ord(char) < 32 for char in value):
                raise ValueError("label must be nonempty text on one line")
            value = escape(value)
        else:
            pattern = {
                "package_id": r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)+",
                "market_value": r"[0-9]+(?:\.[0-9]+)?",
                "stack_limit": r"[1-9][0-9]*",
            }.get(key, r"[A-Z][A-Za-z0-9_]*")
            if not re.fullmatch(pattern, value):
                raise ValueError(f"invalid value for {key}: {value!r} (expected {pattern})")
        token = slots[key]
        if token not in source:
            raise ValueError(f"template no longer contains its adaptation token: {token}")
        replacements[token] = value
    if not replacements:
        return source
    tokens = sorted(replacements, key=len, reverse=True)
    pattern = "|".join(map(re.escape, tokens))
    return re.sub(pattern, lambda match: replacements[match[0]], source)


def select_profile(config, version, mods):
    profile = Profile(config)
    if profile.version != version:
        raise ValueError(f"ModsConfig version must be {version}, got {profile.version}")
    profile.assert_complete()
    if missing := set(mods) - profile.active:
        raise ValueError(f"inactive required mods: {', '.join(sorted(missing))}")
    return profile


def xml_route(template, version, config, mods):
    if config is None:
        raise ValueError("XML routing requires --mods-config")
    config = config.resolve(strict=True)
    profile = select_profile(config, version, mods)
    commands = [
        {"argv": ["rwfind", "--in", CORE, "-d", name],
         "env": {"RIMWORLD_MODSCONFIG": str(config)}}
        for name in template.get("core_defs", [])
    ]
    dependencies = {"mods": mods, "mods_config": str(config), "game_build": profile.build}
    if "author.extra" in mods:
        selected = {}
        for package, filename in (("author.extra", "Extra.dll"), ("brrainz.harmony", "0Harmony.dll")):
            mod = profile.resolve(package)
            matches = [
                str(path) for path in mod.files("Assemblies", filename, profile.release, profile.active)
                if path.name == filename
            ]
            if len(matches) != 1:
                raise ValueError(f"{package}: expected one selected {filename}, found {len(matches)}")
            selected[filename] = matches[0]
        dependencies["selected_dlls"] = selected
        commands.extend([
            {"argv": ["rwfind", "--in", "author.extra", "-s", "class RaceGroupDef"],
             "env": {"RIMWORLD_MODSCONFIG": str(config)}},
            {"argv": ["rwfind", "--in", "ludeon.rimworld.anomaly", "-d", "Gorehulk"],
             "env": {"RIMWORLD_MODSCONFIG": str(config)}},
        ])
    commands.append({"argv": ["rwcheck", "--profile", str(config), template["xml"], "{source}"]})
    return dependencies, commands


def csharp_route(template, version, profiles, references, config, mods):
    if references is None:
        raise ValueError("C# routing requires --references with pinned profile DLLs")
    lock = references.resolve(strict=True)
    pins = pinned_dlls(lock, version, profiles)
    game = pins["Assembly-CSharp.dll"]["path"]
    dependencies = {
        "mods": mods, "reference_lock": str(lock), "dlls": pins,
        "harmony_major": profiles[version]["harmony_major"],
    }
    if config is not None:
        config = config.resolve(strict=True)
        profile = select_profile(config, version, mods)
        dependencies.update(mods_config=str(config), game_build=profile.build)
    commands = [{"argv": ["rwfind", "--dll", game, name]} for name in template.get("lookup", [])]
    if "brrainz.harmony" in mods:
        commands.extend([
            {"argv": ["rwfind", "--signature", game, "Verse.Pawn", "Kill"]},
            {"argv": ["rwfind", "--dll", game, "Verse.Pawn", "Kill"]},
            {"argv": ["rwfind", "--dll", pins["0Harmony.dll"]["path"], "HarmonyLib.Harmony"]},
        ])
    commands.append({"argv": ["rwbuild.py", "{project}", "--version", version,
                               "--references", str(lock), "--stage", "{stage}"]})
    return dependencies, commands


def route(task, version, references=None, config=None, settings=()):
    catalog = read_json(CATALOG)
    profiles = catalog["profiles"]
    if version not in profiles:
        raise ValueError(f"unknown RimWorld version: {version}")
    entries = catalog["templates"]
    matches = [(key, template) for key, template in entries.items() if task in (key, template["file"])]
    if not matches:
        raise ValueError(f"unknown task {task!r}; available: {', '.join(entries)}")
    (key, template), = matches
    if version not in template.get("versions", profiles):
        raise ValueError(f"{template['file']} has no verified template shape for RimWorld {version}")
    mods = [CORE, *template.get("mods", [])]
    path = CATALOG.parent / template["file"]
    content = adapt_text(path.read_text(encoding="utf-8"), template, settings)
    if "xml" in template:
        ElementTree.fromstring(content)
        dependencies, commands = xml_route(template, version, config, mods)
    else:
        dependencies, commands = csharp_route(template, version, profiles, references, config, mods)
    checks = template["checks"]
    if version == "1.7" and "xml" not in template:
        checks = ["Check the 1.6 sample APIs against the pinned 1.7 DLLs before using the source.", *checks]
        if key == "harmony-postfix":
            content = content.replace("// Harmony 2.x Postfix.", "// Harmony postfix example.", 1)
    return {
        "schema": 1, "task": key, "template": str(path),
        "game_version": version, "target_framework": profiles[version]["target_framework"],
        "dependencies": dependencies, "required_checks": commands, "adaptation_checks": checks,
        "adaptable": list(template["adapt"]), "content": content,
    }


def main():
    catalog = read_json(CATALOG)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", help="task or exact template filename. Tasks: " + ", ".join(catalog["templates"]))
    parser.add_argument("--version", required=True, choices=catalog["profiles"])
    parser.add_argument("--references", type=Path, help="pinned DLL lock from rwbuild.py")
    parser.add_argument("--mods-config", type=Path, help="selected ModsConfig.xml (required for XML)")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="adapt a listed template slot")
    args = parser.parse_args()
    try:
        print(json.dumps(route(args.task, args.version, args.references, args.mods_config, args.set),
                         ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, XMLSyntaxError, ElementTree.ParseError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
