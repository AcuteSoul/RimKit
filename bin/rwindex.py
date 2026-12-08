#!/usr/bin/env python3
"""Build and inspect a profile-scoped Def index."""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from lxml import etree

from rwjson import envelope, error
from rwprofile import Profile, read_xml


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def default_path(profile):
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / (
        "rimkit/index/" + digest(profile.config) + ".json")


def source_manifest(profile):
    paths = []
    for package_id in profile.order:
        mod = profile.resolve(package_id)
        paths.extend(mod.files("Defs", "*.xml", profile.release, profile.active))
    return [{"file": str(path), "sha256": digest(path)}
            for path in paths]


def build(profile, destination):
    profile.assert_complete()
    records = []
    sources = source_manifest(profile)
    for package_id in profile.order:
        mod = profile.resolve(package_id)
        for path in mod.files("Defs", "*.xml", profile.release, profile.active):
            for root in [read_xml(path)]:
                for node in root:
                    if not isinstance(node.tag, str):
                        continue
                    records.append({
                        "tag": node.tag,
                        "defName": node.findtext("defName"),
                        "Name": node.get("Name"),
                        "ParentName": node.get("ParentName"),
                        "MayRequire": node.get("MayRequire"),
                        "file": str(path),
                        "line": node.sourceline,
                        "package": mod.id,
                    })
    index = {
        "schema": 1,
        "profile": str(profile.config),
        "profile_sha256": digest(profile.config),
        "build": profile.build,
        "sources": sources,
        "records": records,
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n")
    return index


def stale(index):
    if not isinstance(index, dict) or index.get("schema") != 1:
        return True
    profile = Path(index.get("profile", ""))
    if not profile.is_file() or digest(profile) != index.get("profile_sha256"):
        return True
    try:
        current = source_manifest(Profile(profile))
    except (OSError, ValueError, KeyError, etree.XMLSyntaxError):
        return True
    return current != index.get("sources", [])


def read_index(path):
    index = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(index, dict) or index.get("schema") != 1
            or not isinstance(index.get("records"), list)
            or not all(isinstance(record, dict) for record in index["records"])):
        raise ValueError(f"malformed index: {path}")
    return index


def matching(records, term):
    term = term.casefold()
    return [record for record in records
            if any(term in str(record.get(field) or "").casefold()
                   for field in ("defName", "Name"))]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("build", "status", "search", "inspect"))
    ap.add_argument("term", nargs="?")
    ap.add_argument("--output")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    try:
        if args.command in ("search", "inspect"):
            if not args.term:
                raise ValueError(f"{args.command} requires a name")
            destination = Path(args.output).expanduser() if args.output else default_path(Profile())
            operation = "rwindex." + args.command
            if not destination.is_file():
                payload = error(operation, "not_found",
                                f"index not found: {destination}")
            else:
                index = read_index(destination)
                if ("profile" in index or "sources" in index) and stale(index):
                    payload = error(
                        operation, "stale_index",
                        "rebuild the index before using Def results")
                    print(json.dumps(payload, ensure_ascii=False))
                    return 1
                if args.command == "search":
                    records = matching(index["records"], args.term)
                    indexed_records = []
                else:
                    indexed_records = [(number, record)
                                       for number, record in enumerate(index["records"])
                                       if record.get("defName") == args.term
                                       or record.get("Name") == args.term]
                    records = [record for _, record in indexed_records]
                extra = {}
                if args.command == "inspect":
                    extra["inheritance"] = [
                        {"record_index": number,
                         "defName": record.get("defName"),
                         "Name": record.get("Name"),
                         "ParentName": record.get("ParentName")}
                        for number, record in indexed_records
                    ]
                    extra["unknowns"] = [
                        "Verse inheritance is not resolved; ParentName is reported from the index"
                    ]
                payload = envelope(
                    operation, "found" if records else "not_found",
                    result_count=len(records), results=records, **extra)
        else:
            profile = Profile()
            destination = Path(args.output).expanduser() if args.output else default_path(profile)
            if args.command == "build":
                index = build(profile, destination)
                payload = envelope(
                    "rwindex.build", "found", result_count=len(index["records"]),
                    results=[{"index": str(destination), "records": len(index["records"]),
                              "sources": len(index["sources"]),
                              "profile_sha256": index["profile_sha256"]}])
            elif not destination.is_file():
                payload = error("rwindex.status", "not_found",
                                f"index not found: {destination}")
            else:
                index = json.loads(destination.read_text(encoding="utf-8"))
                current_stale = stale(index)
                payload = envelope(
                    "rwindex.status", "stale_index" if current_stale else "found",
                    result_count=1, results=[{
                        "index": str(destination),
                        "records": len(index.get("records", [])),
                        "sources": len(index.get("sources", [])),
                        "profile": index.get("profile"),
                    }], unknowns=[] if not current_stale else [
                        "rebuild the index before using Def results"])
    except (OSError, ValueError, KeyError, json.JSONDecodeError,
            etree.XMLSyntaxError) as exc:
        status = "invalid_input" if args.command in ("search", "inspect") else "profile_missing"
        payload = error("rwindex." + args.command, status, str(exc))
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
