"""Read-only local validator for a RimWorld 1.6 release candidate."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from xml.etree import ElementTree


PACKAGE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.[A-Za-z0-9][A-Za-z0-9_.-]*$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
BUILD_DIRS = {"bin", "obj", "build", "staging", "scratch", "reports", "tmp", "cache"}
BUILD_SUFFIXES = {".pdb", ".cs", ".csproj", ".sln", ".user", ".tmp", ".bak"}
ALLOWED_ASSEMBLY_NAMES = {"assemblies"}


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def rel(path, root):
    return path.relative_to(root).as_posix()


def package_files(root):
    files = []
    symlinks = []
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix().casefold()):
        if path.is_symlink():
            symlinks.append(path)
            continue
        if path.is_file():
            files.append(path)
    return files, symlinks


def inside(path, root):
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def parse_xml(path):
    try:
        return ElementTree.parse(path).getroot(), None
    except (OSError, ElementTree.ParseError) as exc:
        return None, str(exc)


def file_rows(root, files):
    return [{"path": rel(path, root), "sha256": digest(path), "size": path.stat().st_size}
            for path in sorted(files, key=lambda item: rel(item, root))]


def release_diff(root, previous, package_id):
    current_files, _ = package_files(root)
    current = {rel(path, root): digest(path) for path in current_files}
    previous_manifest = None
    previous_path = Path(previous).expanduser().resolve()
    if previous_path.is_file():
        try:
            previous_manifest = json.loads(previous_path.read_text(encoding="utf-8"))
            previous = {row["path"]: row["sha256"] for row in previous_manifest.get("files", [])}
        except (OSError, ValueError, KeyError, TypeError):
            previous = {}
    else:
        previous_files, _ = package_files(previous_path)
        previous = {rel(path, previous_path): digest(path) for path in previous_files}
    added = sorted(set(current) - set(previous))
    removed = sorted(set(previous) - set(current))
    changed = sorted(name for name in set(current) & set(previous) if current[name] != previous[name])
    unchanged = sorted(name for name in set(current) & set(previous) if current[name] == previous[name])
    metadata = {}
    old_package_id = None
    old_game_version = "1.6"
    if previous_manifest:
        old_package_id = previous_manifest.get("package_id")
        old_game_version = previous_manifest.get("game_version")
    elif previous_path.is_dir():
        old_about = previous_path / "About" / "About.xml"
        if old_about.is_file():
            old_xml, _ = parse_xml(old_about)
            old_package_id = ((old_xml.findtext("packageId") or "").strip()
                              if old_xml is not None else None)
    if old_package_id and old_package_id.casefold() != package_id.casefold():
        metadata["package_id"] = {"previous": old_package_id, "current": package_id}
    if old_game_version != "1.6":
        metadata["game_version"] = {"previous": old_game_version, "current": "1.6"}
    return {"added": added, "removed": removed, "changed": changed,
            "unchanged": unchanged, "metadata_changes": metadata,
            "dll_hash_changes": [name for name in changed if name.lower().endswith(".dll")]}


def check(root, previous=None):
    root = root.resolve()
    errors, warnings, unknowns, evidence = [], [], [], []
    files, symlinks = package_files(root)
    unexpected = []
    missing = []

    if not root.is_dir():
        return None, {"status": "invalid_input", "ok": False,
                      "errors": [f"release directory does not exist: {root}"]}
    if symlinks:
        for path in symlinks:
            if not inside(path, root):
                errors.append(f"symlink escapes package: {rel(path, root)}")
            else:
                errors.append(f"symlink is not allowed: {rel(path, root)}")

    abouts = sorted(path for path in files if path.name.casefold() == "about.xml"
                    and path.parent.name.casefold() == "about")
    if not abouts:
        missing.append("About/About.xml")
        errors.append("About/About.xml is missing")
        about = None
    else:
        about = abouts[0]
        if len(abouts) > 1:
            errors.append("duplicate About/About.xml metadata")
    package_id = None
    if about:
        root_xml, error = parse_xml(about)
        if error:
            errors.append(f"About.xml is not well-formed: {error}")
        else:
            package_id = (root_xml.findtext("packageId") or "").strip()
            for tag in ("name", "author", "description"):
                if not (root_xml.findtext(tag) or "").strip():
                    errors.append(f"About.xml: empty <{tag}>")
            if not PACKAGE_ID.fullmatch(package_id):
                errors.append("About.xml: packageId has invalid format")
            versions = {(item.text or "").strip() for item in root_xml.findall("./supportedVersions/li")}
            if "1.6" not in versions:
                errors.append("About.xml: supportedVersions does not contain 1.6")
            dependencies = [((item.findtext("packageId") or "").strip())
                            for item in root_xml.findall("./modDependencies/li")]
            if any(not PACKAGE_ID.fullmatch(item) for item in dependencies):
                errors.append("About.xml: dependency has an invalid packageId")
            if len(dependencies) != len(set(item.casefold() for item in dependencies)):
                errors.append("About.xml: duplicate dependency packageId")
            evidence.append({"kind": "about", "path": rel(about, root), "sha256": digest(about)})
            metadata_ids = []
            for metadata in sorted(path for path in files if path.name.casefold() == "about.xml"):
                metadata_root, metadata_error = parse_xml(metadata)
                if metadata_error is None:
                    value = (metadata_root.findtext("packageId") or "").strip()
                    if value:
                        metadata_ids.append((value.casefold(), rel(metadata, root)))
            seen_ids = {}
            for value, metadata_path in metadata_ids:
                if value in seen_ids:
                    errors.append(f"duplicate package metadata for {value}: {seen_ids[value]} and {metadata_path}")
                seen_ids[value] = metadata_path

    versioned = root / "1.6"
    if not versioned.is_dir():
        missing.append("1.6/")
        errors.append("versioned folder 1.6 is missing")
    allowed_assemblies = {root / "Assemblies", versioned / "Assemblies"}
    dlls = []
    for path in files:
        suffix = path.suffix.casefold()
        name = path.name.casefold()
        relative = rel(path, root)
        parts = {part.casefold() for part in path.relative_to(root).parts}
        if suffix == ".dll":
            dlls.append(path)
            if not any(path.parent == folder for folder in allowed_assemblies):
                unexpected.append(relative)
        if name in {"manifest.json", "receipt.json"} or suffix in BUILD_SUFFIXES or parts & BUILD_DIRS:
            unexpected.append(relative)
        if path.parent.name.casefold() == "assemblies" and path.parent not in allowed_assemblies:
            unexpected.append(relative)
    if len({path.name.casefold() for path in dlls}) != len(dlls):
        errors.append("duplicate assembly names")
    loadfolders = root / "LoadFolders.xml"
    if loadfolders.exists():
        load_root, error = parse_xml(loadfolders)
        if error:
            errors.append(f"LoadFolders.xml is not well-formed: {error}")
        elif load_root.tag != "loadFolders":
            errors.append("LoadFolders.xml root must be <loadFolders>")
        else:
            selected = [node for node in load_root if node.tag.casefold() == "v1.6"]
            if not selected:
                errors.append("LoadFolders.xml has no <v1.6> block")
            for node in selected:
                for item in node.findall("li"):
                    value = (item.text or "").strip().strip("/\\")
                    target = (root / value).resolve()
                    if not inside(target, root) or not target.is_dir():
                        errors.append(f"LoadFolders.xml folder is unavailable or escapes package: {value}")
                    elif value.casefold().endswith("assemblies") and target not in allowed_assemblies:
                        errors.append(f"LoadFolders.xml assembly folder is not allowed: {value}")
        evidence.append({"kind": "load_folders", "path": "LoadFolders.xml", "sha256": digest(loadfolders)})

    for path in files:
        relative = rel(path, root)
        if path.name.casefold() == "about.xml" and path.parent.name.casefold() == "about":
            continue
        if path.name.casefold() == "loadfolders.xml" and path.parent == root:
            continue
        top = path.relative_to(root).parts[0].casefold()
        allowed_top = {"about", "defs", "patches", "textures", "assemblies", "languages", "sounds",
                       "common", "1.6"}
        if top not in allowed_top:
            unexpected.append(relative)
    unexpected = sorted(set(unexpected))
    if unexpected:
        warnings.append("release contains files outside the expected package layout")
        errors.append("release contains unexpected or forbidden files")
        if (root / "Source").is_dir() or (root / ".rimkit").is_dir():
            errors.append(f"this is a source mod folder; next: rimkit stage {root} --output DIR, "
                          "then rimkit release check DIR")
    if package_id is None:
        unknowns.append("package identity could not be established")
    if previous and package_id:
        previous_root = Path(previous).expanduser().resolve()
        old_id = None
        if previous_root.is_file():
            try:
                old_id = json.loads(previous_root.read_text(encoding="utf-8")).get("package_id")
            except (OSError, ValueError, TypeError):
                old_id = None
        else:
            previous_about = previous_root / "About" / "About.xml"
            if previous_about.is_file():
                old_xml, _ = parse_xml(previous_about)
                old_id = (old_xml.findtext("packageId") or "").strip() if old_xml is not None else None
        if old_id and old_id.casefold() != package_id.casefold():
            errors.append("package ID changed against previous release")
    manifest = {
        "schema": 1, "operation": "rimrelease.check",
        "status": "checked" if not errors else "invalid_input",
        "package_id": package_id or "", "game_version": "1.6",
        "source_path": str(root), "files": file_rows(root, files),
        "unexpected_files": unexpected, "missing_files": sorted(set(missing)),
        "warnings": sorted(set(warnings)), "unknowns": sorted(set(unknowns)),
        "evidence": evidence,
    }
    if previous:
        manifest["diff"] = release_diff(root, previous, package_id)
    manifest["ok"] = not errors
    if errors:
        manifest["errors"] = sorted(set(errors))
    return manifest, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check"])
    parser.add_argument("package")
    parser.add_argument("--manifest")
    parser.add_argument("--previous")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    package = Path(args.package).expanduser()
    if not package.exists() or not package.is_dir():
        report = {"schema": 1, "operation": "rimrelease.check", "status": "invalid_input",
                  "ok": False, "errors": [f"release directory does not exist: {package.resolve()}"]}
        code = 1
    else:
        manifest, report = check(package, args.previous)
        code = 0 if report["ok"] else 1
        if args.manifest and manifest:
            destination = Path(args.manifest).expanduser()
            destination.parent.mkdir(parents=True, exist_ok=True)
            payload = {key: manifest[key] for key in
                       ("schema", "operation", "status", "package_id", "game_version",
                        "source_path", "files", "unexpected_files", "missing_files",
                        "warnings", "unknowns", "evidence")}
            destination.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                              indent=2) + "\n", encoding="utf-8")
            report["manifest_path"] = str(destination.resolve())
    report.setdefault("results", report.get("files", []))
    report.setdefault("result_count", len(report["results"]))
    report.setdefault("truncated", False)
    report.setdefault("warnings", [])
    report.setdefault("unknowns", [])
    report["command_exit_code"] = code
    if args.json or True:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    else:
        print("PASS" if code == 0 else "FAIL")
    return code


if __name__ == "__main__":
    sys.exit(main())
