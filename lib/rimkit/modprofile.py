"""Read-only view of a RimWorld 1.6 mod profile and its source files."""

import re
from copy import copy
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from rimkit import env as rwenv


# Paths come from rwenv; these names stay for the tools that import them.
ENV = rwenv.environment()
GAME = ENV.game
WORKSHOP = ENV.workshop
DEFAULT_CONFIG = ENV.default_mods_config
CONFIG = ENV.mods_config


def read_xml(path):
    return etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True)).getroot()


def package_id(value):
    return (value or "").strip().lower()


def package_ids(values):
    return tuple(dict.fromkeys(p for value in values if (p := package_id(value))))


def xml_requirements(element):
    """Return the all-of and any-of package IDs on a conditional XML node."""
    return (set(package_ids(element.get("MayRequire", "").split(","))),
            set(package_ids(element.get("MayRequireAnyOf", "").split(","))))


def project_guards(tree, active):
    """Project supported Def and list-item guards after raw XPath replay."""
    if active is None:
        return
    conditional = tree.xpath(".//*[@MayRequire or @MayRequireAnyOf]")
    for node in conditional:
        if node.getparent() is not tree and node.tag != "li":
            continue
        all_of, any_of = xml_requirements(node)
        if not all_of <= active or any_of and not any_of & active:
            node.getparent().remove(node)


def version_key(value):
    return tuple(map(int, value.split("."))) if re.fullmatch(r"\d+\.\d+(?:\.\d+)?", value) else ()


@dataclass(frozen=True)
class Mod:
    path: Path
    about: etree._Element

    @property
    def id(self):
        return package_id(self.about.findtext("packageId"))

    @classmethod
    def read(cls, path):
        mod = cls(path, read_xml(path / "About/About.xml"))
        if not re.fullmatch(r"[a-z0-9_.-]+", mod.id) or mod.id in (".", ".."):
            raise ValueError(f"missing or invalid packageId at {path}")
        return mod

    def metadata(self, field, version, suffix):
        block = self.about.find(f"{field}ByVersion/v{version}")
        if block is None:
            block = self.about.find(field)
        return package_ids(block.xpath(suffix)) if block is not None else ()

    def folders(self, version, active):
        config = next((p for p in self.path.iterdir() if p.name.lower() == "loadfolders.xml"), None)
        if config:
            versions = {n.tag.lower().removeprefix("v"): n for n in read_xml(config) if isinstance(n.tag, str)}
            block = versions.get(version)
            if block is None:
                keys = [k for k in versions if version_key(k) and version_key(k) <= version_key(version)]
                block = versions[max(keys, key=version_key)] if keys else versions.get("default")
            if block is not None:
                folders = []
                for entry in reversed(block.findall("li")):
                    any_of = set(package_ids(entry.get("IfModActive", "").split(",")))
                    all_of = set(package_ids(entry.get("IfModActiveAll", "").split(",")))
                    excluded = set(package_ids(entry.get("IfModNotActive", "").split(",")))
                    if (any_of and not any_of & active) or not all_of <= active or excluded & active:
                        continue
                    rel = (entry.text or "").strip().strip("/\\")
                    folder = self.path / rel
                    if not folder.resolve().is_relative_to(self.path.resolve()):
                        raise ValueError(f"LoadFolders entry outside {self.path}: {rel}")
                    folders.append(folder)
                return folders
        folders = [p for p in self.path.iterdir() if p.is_dir() and version_key(p.name)]
        compatible = [p for p in folders if version_key(p.name) <= version_key(version)]
        exact = self.path / ".".join(version.split(".")[:2])
        chosen = exact if exact.is_dir() else max(compatible, key=lambda p: version_key(p.name), default=None)
        if chosen is None and folders:
            chosen = min(folders, key=lambda p: version_key(p.name))
        return [p for p in (chosen, self.path / "Common", self.path) if p and p.is_dir()]

    def files(self, category, pattern, version, active):
        # Verse walks load folders in descending priority and takes the first
        # occurrence of each relative file. Equal names in other mods stay separate.
        selected = {}
        for folder in self.folders(version, active):
            base = folder / category
            for path in sorted(base.rglob(pattern)):
                if path.is_file() and not path.name.startswith("."):
                    selected.setdefault(path.relative_to(base), path)
        return list(selected.values())


def installed_mods(env=None):
    """packageId -> installed copies under the game's Data, Mods and Workshop."""
    installed = {}
    for base in (env or ENV).mod_roots:
        for folder in sorted(base.glob("*")):
            if folder.name.startswith("_rwtest_") or not (folder / "About/About.xml").is_file():
                continue
            try:
                mod = Mod.read(folder)
            except (OSError, ValueError, etree.XMLSyntaxError):
                continue
            copies = installed.setdefault(mod.id, [])
            if all(m.path.resolve() != folder.resolve() for m in copies):
                copies.append(mod)
    return installed


def mod_assembly(package, filename, version=rwenv.GAME_VERSION, profile=None, env=None, strict=False):
    """Path of FILENAME in the Assemblies of the installed mod PACKAGE, or None.

    The mod is found by packageId wherever it is installed (Mods/ or Workshop),
    and its load folders are evaluated for VERSION. With a profile, its
    installed copies and active mods decide. Several copies that ship the file
    are an error with ``strict``; otherwise the first in Data, Mods, Workshop
    order wins.
    """
    package = package_id(package)
    installed = profile.installed if profile is not None else installed_mods(env)
    active = profile.active if profile is not None else {package}
    found = []
    for mod in installed.get(package, ()):
        for folder in mod.folders(version, active):
            candidate = folder / "Assemblies" / filename
            if candidate.is_file():
                found.append(candidate)
                break
    if strict and len(found) > 1:
        raise ValueError(f"{package}: several installed copies ship {filename}: "
                         + ", ".join(str(path) for path in found))
    return found[0] if found else None


class Profile:
    def __init__(self, config=CONFIG):
        self.config = Path(config)
        doc = read_xml(self.config)
        self.order = package_ids(doc.xpath("./activeMods/li/text()"))
        self.build = doc.findtext("version", "").strip()
        if not self.order or not self.build or not version_key(self.build.split()[0]):
            raise ValueError(f"missing activeMods or invalid version in {self.config}")
        self.release = self.build.split()[0]
        self.version = ".".join(self.release.split(".")[:2])
        self.active = set(self.order)
        self.installed = installed_mods()

    def with_order(self, order, local=None):
        """Return a read-only variant with a different order and optional local copy."""
        variant = copy(self)
        variant.order = tuple(order)
        variant.active = set(variant.order)
        if local is not None:
            variant.installed = {**self.installed, local.id: [local]}
        return variant

    def resolve(self, target):
        path = Path(target).expanduser()
        if path.is_dir():
            return Mod.read(path.resolve())
        copies = self.installed.get(package_id(target), [])
        if len(copies) != 1:
            paths = ", ".join(str(m.path) for m in copies)
            raise ValueError(f"{target}: " + (f"ambiguous install ({paths}); pass the mod folder" if copies else "package not found"))
        return copies[0]

    def assert_complete(self):
        missing = [pid for pid in self.order if not self.installed.get(pid)]
        ambiguous = [pid for pid in self.order if len(self.installed.get(pid, ())) > 1]
        if missing or ambiguous:
            raise ValueError(f"incomplete profile {self.config}: missing={missing}, ambiguous={ambiguous}")
