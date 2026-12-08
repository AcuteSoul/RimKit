"""Source packages: mods whose C# source, Defs and DLLs RimKit reads like the game's.

``rwfind`` searches their ``Source/`` folders and Defs next to the decompiled
game, and ``rimkit check cs`` compiles against their assemblies.  No mod is special
in code: the default list is ``source_packages`` in ``templates/catalog.json``
(ExtraMod, ``author.extra``), ``RIMKIT_SOURCE_PACKAGES`` replaces it (comma
separated, empty for none), and ``--with-source PKG`` adds one for a single
call.  ``--extra`` is an alias for ``--with-source author.extra``.

A package is found by ``packageId`` in the installed mods (``Data``, ``Mods``
and Workshop), and its load folders are evaluated for the selected profile.
Default packages count only when the profile activates them; one named with
``--with-source`` is used even when inactive, with a warning.
"""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
from typing import Optional

from lxml import etree

from rimkit import env as rwenv
from rimkit.modprofile import CONFIG, Profile, installed_mods, package_id, package_ids

ExtraMod = "author.extra"
SOURCE_DIRS = ("Source", "src", "Sources")


@dataclass
class SourcePackage:
    id: str
    explicit: bool
    path: Optional[Path] = None
    sources: list = field(default_factory=list)
    defs: list = field(default_factory=list)
    assemblies: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def found(self):
        return self.path is not None


def defaults():
    """Configured default packageIds: RIMKIT_SOURCE_PACKAGES or the catalog."""
    value = os.environ.get("RIMKIT_SOURCE_PACKAGES")
    if value is not None:
        return package_ids(value.split(","))
    try:
        catalog = json.loads(rwenv.CATALOG.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ()
    return package_ids(catalog.get("source_packages", []))


def split_args(args):
    """Remove --with-source PKG / --extra from ARGS; return (rest, explicit ids)."""
    rest, explicit = [], []
    items = iter(args)
    for arg in items:
        if arg == "--extra":
            explicit.append(ExtraMod)
        elif arg == "--with-source":
            value = next(items, None)
            if not value or value.startswith("-"):
                raise ValueError("--with-source requires a packageId")
            explicit.append(value)
        elif arg.startswith("--with-source="):
            explicit.append(arg.partition("=")[2])
        else:
            rest.append(arg)
    return rest, package_ids(explicit)


def source_dirs(mod_path, folders):
    """Existing Source/src/Sources folders of a mod root and its load folders."""
    return list(dict.fromkeys(
        p for folder in [mod_path, *folders]
        for name in SOURCE_DIRS if (p := folder / name).is_dir()
    ))


def _profile(config=None):
    try:
        return Profile(config or CONFIG.expanduser())
    except (OSError, ValueError, etree.XMLSyntaxError):
        return None


def resolve(explicit=(), config=None, include_defaults=True):
    """SourcePackage for every default and explicit packageId, in that order."""
    explicit = package_ids(explicit)
    wanted = list(dict.fromkeys([*(defaults() if include_defaults else ()), *explicit]))
    if not wanted:
        return []
    profile = _profile(config)
    installed = profile.installed if profile is not None else installed_mods()
    version = profile.release if profile is not None else rwenv.GAME_VERSION
    packages = []
    for pid in wanted:
        package = SourcePackage(pid, pid in explicit)
        copies = installed.get(pid, [])
        active = profile is None or pid in profile.active
        if not copies and not package.explicit:
            continue
        if not copies:
            package.warnings.append(f"source package {pid} is not installed")
        elif not active and not package.explicit:
            continue
        else:
            if not active:
                package.warnings.append(f"source package {pid} is not active in {profile.config}")
            if len(copies) > 1:
                package.warnings.append(
                    f"source package {pid} has several installed copies; using {copies[0].path}")
            mod = copies[0]
            enabled = (profile.active if profile is not None else set()) | {pid}
            folders = mod.folders(version, enabled)
            package.path = mod.path
            package.sources = source_dirs(mod.path, folders)
            package.defs = list(dict.fromkeys(p for f in folders if (p := f / "Defs").is_dir()))
            package.assemblies = mod.files("Assemblies", "*.dll", version, enabled)
        packages.append(package)
    return packages


def owner(path, packages):
    """packageId of the package whose folder holds PATH, or None."""
    resolved = os.path.realpath(path)
    for package in packages:
        if package.path is None:
            continue
        root = os.path.realpath(package.path)
        if resolved == root or resolved.startswith(root + os.sep):
            return package.id
    return None
