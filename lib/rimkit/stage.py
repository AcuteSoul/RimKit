"""Package a deterministic build as a separate loadable RimWorld 1.6 mod.

  rimkit stage MODFOLDER --output DIR      after `rimkit build MODFOLDER`
  rimkit stage STAGE --source-mod MODFOLDER --output DIR

DIR gets only what the game loads (About, LoadFolders, Defs, Patches, Textures,
Languages, Sounds, the DLL). Source, .rimkit, AGENTS.md/README.md and lock
files stay out. The packaging record goes next to it: DIR.stage.json.
"""

import argparse
import ctypes
import errno
from datetime import datetime, timezone
import hashlib
import os
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
from xml.etree import ElementTree

if __name__ == "__main__":
    sys.dont_write_bytecode = True

from rimkit.build import DLL_NAME, GAME_VERSION, forbidden_name, read_json, sha256, verify_stage


BUILD_DIRS = {"assemblies", "bin", "obj", "source", "cache", "build", "staging", "tests"}
BUILD_SUFFIXES = {".cache", ".cs", ".csproj", ".dll", ".pdb", ".sln", ".user"}


def read_build_manifest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a build manifest at {path}")
    digest = sha256(path)
    manifest = read_json(path)
    if sha256(path) != digest:
        raise ValueError(f"build manifest changed while reading: {path}")
    if (type(manifest.get("schema")) is not int or manifest["schema"] != 1
            or manifest.get("game_version") != GAME_VERSION
            or manifest.get("target_framework") != "net472"):
        raise ValueError("expected a schema 1 RimWorld 1.6 net472 build manifest")
    mod = manifest.get("mod_dll")
    name = mod.get("name") if isinstance(mod, dict) else None
    dll_hash = mod.get("sha256") if isinstance(mod, dict) else None
    if (not isinstance(name, str) or not DLL_NAME.fullmatch(name)
            or not isinstance(dll_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", dll_hash)):
        raise ValueError("invalid mod_dll name or SHA-256 in build manifest")
    pins = manifest.get("input_dlls", {})
    refs = manifest.get("compiler_references", {})
    if not isinstance(pins, dict) or not all(isinstance(pin, dict) for pin in pins.values()):
        raise ValueError("invalid input_dlls in build manifest")
    if not isinstance(refs, dict):
        raise ValueError("invalid compiler_references in build manifest")
    dependency_hashes = [*refs.values(), *(pin.get("sha256") for pin in pins.values())]
    if (forbidden_name(name, pins)
            or name.casefold() in {"harmony.dll", "unity.dll", "rimworks.pickle.dll"}
            or dll_hash in dependency_hashes):
        raise ValueError(f"build manifest names a dependency as the mod DLL: {name}")
    return manifest, digest


def overlaps(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def package_paths(args):
    from rimkit import env as rwenv
    from rimkit.modprofile import CONFIG, DEFAULT_CONFIG, ENV

    staging = args.staging.expanduser().absolute()
    source = args.source_mod.expanduser().resolve()
    output = args.output.expanduser().absolute()
    if staging.is_symlink() or output.is_symlink():
        raise ValueError("staging and output directories must not be symlinks")
    staging, output = staging.resolve(), output.resolve()
    # Also protect the standard installation if the process selected a fixture.
    standard = rwenv.Environment.from_environ({k: v for k, v in os.environ.items()
                                               if not k.startswith("RIMWORLD_")})
    protected = (source, staging, *(p.resolve() for p in ENV.protected_roots),
                 *(p.resolve() for p in standard.protected_roots),
                 CONFIG.resolve(), DEFAULT_CONFIG.parent.parent.resolve())
    if CONFIG.parent.name == "Config":
        protected += (CONFIG.parent.with_name("Saves").resolve(),)
    if any(overlaps(output, path) for path in protected):
        raise ValueError(f"output overlaps a protected input or game directory: {output}")
    if not output.parent.is_dir():
        raise ValueError(f"output parent must exist: {output.parent}")
    return staging, source, output


def copy_payload(source, pending, staging):
    from rimkit.modprofile import version_key

    hashes = {}

    def copy_folder(folder, destination):
        destination.mkdir(exist_ok=True)
        for path in sorted(folder.iterdir()):
            name = path.name.casefold()
            if (path == staging or name.startswith(".") or name in BUILD_DIRS
                    or name == "manifest.json" or path.suffix.casefold() in BUILD_SUFFIXES):
                continue
            if folder == source and path.is_file() and (
                    name.endswith(".md") or (name.startswith("references") and name.endswith(".json"))):
                continue  # agent guides, notes and reference locks are not part of the mod
            if folder == source and version_key(name) and name != GAME_VERSION:
                continue
            target = destination / path.name
            if path.is_symlink():
                raise ValueError(f"source content must not be a symlink: {path}")
            if path.is_dir():
                copy_folder(path, target)
            elif path.is_file():
                shutil.copyfile(path, target)
                digest = sha256(target)
                if sha256(path) != digest:
                    raise ValueError(f"source content changed during packaging: {path}")
                hashes[path.relative_to(source).as_posix()] = digest
            else:
                raise ValueError(f"source content must be a regular file: {path}")

    copy_folder(source, pending)
    return hashes


def include_assembly_folder(pending, assembly_folder):
    from rimkit.modprofile import version_key

    configs = [path for path in pending.iterdir() if path.name.casefold() == "loadfolders.xml"]
    if not configs:
        if assembly_folder != GAME_VERSION:
            raise ValueError("--pickle-steps requires LoadFolders.xml enabling Pickle under 1.6")
        return
    if len(configs) != 1:
        raise ValueError("expected at most one LoadFolders.xml")
    config = configs[0]
    root = ElementTree.parse(config).getroot()
    blocks = {node.tag.casefold().removeprefix("v"): node for node in root}
    selected = blocks.get(GAME_VERSION)
    if selected is None:
        older = [key for key in blocks if version_key(key) and version_key(key) <= version_key(GAME_VERSION)]
        fallback = blocks[max(older, key=version_key)] if older else blocks.get("default")
        if fallback is None:
            if assembly_folder != GAME_VERSION:
                raise ValueError("--pickle-steps requires a compatible Pickle load folder")
            return  # The game uses its standard root, Common and version layout.
        selected = ElementTree.SubElement(root, f"v{GAME_VERSION}")
        selected.extend(fallback.findall("li"))

    entries = selected.findall("li")
    for entry in entries:
        folder = (entry.text or "").strip().strip("/\\")
        if not (pending / folder).resolve().is_relative_to(pending):
            raise ValueError(f"LoadFolders entry outside source mod: {folder}")
        if not (pending / folder).is_dir():
            raise ValueError(f"LoadFolders entry unavailable in packaged mod: {folder}")

    if not any((entry.text or "").strip() == assembly_folder and not entry.attrib for entry in entries):
        if assembly_folder != GAME_VERSION:
            raise ValueError("--pickle-steps requires an unconditional Pickle load folder")
        ElementTree.SubElement(selected, "li").text = assembly_folder
        ElementTree.ElementTree(root).write(config, encoding="utf-8", xml_declaration=True)


def inventory(directory):
    files, folders = {}, []
    for path in sorted(directory.rglob("*")):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink():
            raise ValueError(f"unexpected symlink in output: {path}")
        if path.is_dir():
            folders.append(name)
        elif path.is_file():
            if name != "manifest.json":
                files[name] = sha256(path)
        else:
            raise ValueError(f"unexpected output entry: {path}")
    return files, folders


def _renameat2():
    """Linux renameat2, or None on other systems and old C libraries."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    except OSError:
        return None
    if rename is not None:
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    return rename


def rename_no_replace(pending, output):
    """Move ``pending`` to ``output``; FileExistsError when ``output`` exists.

    Linux renameat2(RENAME_NOREPLACE) refuses atomically, even when a
    concurrent writer creates an empty destination. Elsewhere the existence
    check and the rename are two steps: Windows os.rename never replaces a
    directory, and on other POSIX systems a destination created in between is
    replaced only if it is empty.
    """
    rename = _renameat2()
    if rename is not None:
        if rename(-100, bytes(pending), -100, bytes(output), 1) == 0:  # AT_FDCWD, RENAME_NOREPLACE
            return
        error_number = ctypes.get_errno()
        raise OSError(error_number, os.strerror(error_number), str(output))
    if output.exists() or output.is_symlink():
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(output))
    os.rename(pending, output)


def record_path(output):
    """The packaging record lives next to the package, so the package stays clean."""
    return output.with_name(output.name + ".stage.json")


def publish(pending, output, manifest):
    saved_path = record_path(output)
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    try:
        rename_no_replace(pending, output)
        saved_path.write_text(text, encoding="utf-8")
        return
    except FileExistsError:
        pass
    except OSError as exc:
        raise OSError(exc.errno, "could not publish loadable mod", str(output)) from exc
    if output.is_symlink() or saved_path.is_symlink() or not saved_path.is_file():
        raise ValueError(f"conflicting output has no owned packaging record {saved_path.name}: {output}")
    saved = read_json(saved_path)
    if (not saved.get("created_at")
            or {**saved, "created_at": manifest["created_at"]} != manifest
            or inventory(output) != (manifest["output_files"], manifest["output_directories"])):
        raise ValueError(f"conflicting output differs from expected packaging manifest: {output}")


def package(args, argv):
    staging, source, output = package_paths(args)
    build_path = staging / "manifest.json"
    build, build_hash = read_build_manifest(build_path)
    verify_stage(staging, build)
    revision = build.get("git_revision")
    if not isinstance(revision, str) or not revision.strip():
        raise ValueError("build manifest is missing git_revision")
    mod = build["mod_dll"]
    staged_dll = staging / "Assemblies" / mod["name"]
    assembly_folder = "Pickle" if args.pickle_steps else GAME_VERSION
    relative_dll = Path(assembly_folder) / "Assemblies" / mod["name"]
    if not (source / "About/About.xml").is_file():
        raise ValueError(f"expected About/About.xml in source mod: {source}")

    with tempfile.TemporaryDirectory(prefix=".rwstage-", dir=output.parent) as temp:
        pending = Path(temp) / "mod"
        source_files = copy_payload(source, pending, staging)
        about = ElementTree.parse(pending / "About/About.xml").getroot()
        package_id = about.findtext("packageId", "").strip()
        if about.tag != "ModMetaData" or not re.fullmatch(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+", package_id):
            raise ValueError("invalid About.xml or packageId (expected a dot-qualified ID)")
        if not any((li.text or "").strip() == GAME_VERSION for li in about.findall("supportedVersions/li")):
            raise ValueError("About.xml supportedVersions must include 1.6")

        if args.pickle_steps and not any((pending / "Pickle/Features").rglob("*.feature")):
            raise ValueError("--pickle-steps requires Pickle/Features with a feature file")
        loadable_dll = pending / relative_dll
        loadable_dll.parent.mkdir(parents=True)
        shutil.copyfile(staged_dll, loadable_dll)
        include_assembly_folder(pending, assembly_folder)
        output_files, output_dirs = inventory(pending)
        if output_files[relative_dll.as_posix()] != mod["sha256"] or sha256(build_path) != build_hash:
            raise ValueError("staged DLL or build manifest changed during packaging")
        manifest = {
            "schema": 1,
            "game_version": GAME_VERSION,
            "packageId": package_id,
            "source_mod": {"path": str(source), "sha256": hashlib.sha256(
                json.dumps(source_files, sort_keys=True).encode()).hexdigest()},
            "source_files": source_files,
            "staged_dll": {"path": str(staged_dll), "sha256": mod["sha256"]},
            "loadable_dll": {"path": relative_dll.as_posix(), "sha256": mod["sha256"]},
            "build_manifest": {"path": str(build_path), "sha256": build_hash},
            "output_files": output_files,
            "output_directories": output_dirs,
            "git_revision": revision,
            "command": ["rwstage.py", *argv],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        publish(pending, output, manifest)
    return record_path(output)


def main():
    parser = argparse.ArgumentParser(prog="rimkit stage", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("staging", type=Path, help="mod folder (uses MOD/.rimkit/build) or a build stage")
    parser.add_argument("--source-mod", type=Path, help="mod folder, when STAGING is a build stage")
    parser.add_argument("--output", required=True, type=Path, help="new folder for the loadable mod")
    parser.add_argument("--version", default=GAME_VERSION)
    parser.add_argument("--pickle-steps", action="store_true",
                        help="stage the fixture DLL in its Pickle/Assemblies load folder")
    args = parser.parse_args()
    if args.version != GAME_VERSION:
        print(f"FAIL unsupported RimWorld version: {args.version}", file=sys.stderr)
        return 1
    if args.source_mod is None:
        if not (args.staging / "About/About.xml").is_file():
            print("FAIL pass a mod folder, or a build stage with --source-mod MODFOLDER", file=sys.stderr)
            return 1
        args.source_mod = args.staging
        args.staging = args.staging / ".rimkit/build"
        if not (args.staging / "manifest.json").is_file():
            print(f"FAIL no build in {args.staging}; next: rimkit build {args.source_mod}", file=sys.stderr)
            return 1
    try:
        record = package(args, sys.argv[1:])
    except (OSError, ValueError, ElementTree.ParseError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    print(f"staged {args.output}")
    print(f"record: {record}")
    print(f"next: rimkit release check {args.output}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
