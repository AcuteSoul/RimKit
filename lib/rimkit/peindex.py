"""Build and inspect a SHA-256 keyed PE metadata index."""

import argparse
import difflib
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from rimkit.report import envelope, error
from rimkit import env as rwenv


def record_identity(type_name, method, assembly_hash):
    if not isinstance(method, dict):
        return None
    parameters = method.get("parameter_types", method.get("parameters", []))
    return {
        "assembly_sha256": assembly_hash,
        "type_full_name": type_name,
        "member_kind": method.get("member_kind", "method"),
        "member_name": method.get("name", method.get("member", "")),
        "parameter_types": parameters if isinstance(parameters, list) else [],
        "return_type": method.get("return_type"),
        "generic_arity": method.get("generic_arity", 0),
        "metadata_token": method.get("metadata_token"),
    }


ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "metadata/Index.csproj"
BINARY = ROOT / "metadata/bin/Release/net8.0/Index.dll"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("build", "status", "search"))
    ap.add_argument("target", help="DLL for build/status, or query for search")
    ap.add_argument("index_file", nargs="?", help="index file for search")
    ap.add_argument("--index", dest="index_option")
    ap.add_argument("--output")
    args = ap.parse_args()
    try:
        if args.command == "search":
            index_path = args.index_option or args.index_file or args.output
            if not index_path:
                raise ValueError("search requires an index file (--index or positional)")
            destination = Path(index_path).expanduser()
            if not destination.is_file():
                payload = error("rwpeindex.search", "not_found",
                                f"index not found: {destination}")
                print(json.dumps(payload))
                return 1
            index = json.loads(destination.read_text(encoding="utf-8"))
            if not isinstance(index, dict) or not isinstance(index.get("types"), list):
                raise ValueError("malformed PE index: types must be an array")
            assembly = Path(index.get("assembly", ""))
            if "assembly" in index and (
                    not assembly.is_file() or hashlib.sha256(
                    assembly.read_bytes()).hexdigest() != index.get("assembly_sha256")):
                payload = error(
                    "rwpeindex.search", "stale_index",
                    "rebuild the index before using PE results")
                print(json.dumps(payload))
                return 1
            query = args.target.casefold()
            results = []
            names = []
            for record in index.get("types", []):
                if isinstance(record, str):
                    type_name, methods = record, []
                    type_record = {}
                elif isinstance(record, dict):
                    type_name = record.get("name", record.get("type", ""))
                    methods = record.get("methods", record.get("members", []))
                    type_record = record
                    if not isinstance(methods, list):
                        raise ValueError("malformed PE index: methods must be an array")
                else:
                    raise ValueError("malformed PE index: type records must be objects")
                if not type_name:
                    continue
                names.append(type_name)
                if query in type_name.casefold():
                    results.append({"type": type_name, "member": None,
                                    "record": type_record})
                for method in methods:
                    member = method if isinstance(method, str) else method.get(
                        "name", method.get("member", ""))
                    if member:
                        names.append(member)
                    if member and query in member.casefold():
                        identity = record_identity(type_name, method, index.get("assembly_sha256"))
                        results.append({"type": type_name, "member": member,
                                        "signature": method.get("signature") if isinstance(method, dict) else member,
                                        "identity": identity, "record": method})
            if results:
                payload = envelope("rwpeindex.search", "found",
                                   result_count=len(results), results=results)
            else:
                suggestions = difflib.get_close_matches(
                    args.target, list(dict.fromkeys(names)), n=5, cutoff=0.25)
                payload = envelope("rwpeindex.search", "not_found",
                                   suggestions=suggestions)
            print(json.dumps(payload, ensure_ascii=False))
            return 0 if payload["ok"] else 1

        dll = Path(args.target).expanduser().resolve()
        if not dll.is_file():
            raise FileNotFoundError(f"DLL not found: {dll}")
        digest = hashlib.sha256(dll.read_bytes()).hexdigest()
        destination = Path(args.output).expanduser() if args.output else Path(
            os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / (
            f"rimkit/pe-index/{digest}.json")
        if args.command == "status":
            if not destination.is_file():
                payload = error("rwpeindex.status", "not_found",
                                f"index not found: {destination}")
            else:
                index = json.loads(destination.read_text(encoding="utf-8"))
                status = "found" if index.get("assembly_sha256") == digest else "stale_index"
                payload = envelope(
                    "rwpeindex.status", status, result_count=1,
                    results=[{"index": str(destination),
                              "types": len(index.get("types", [])),
                              "assembly_sha256": index.get("assembly_sha256")}])
            print(json.dumps(payload))
            return 0 if payload["ok"] else 1
        build = subprocess.run(
            [rwenv.dotnet(), "build", str(PROJECT),
             "-c", "Release", "-v", "q", "--nologo"],
            capture_output=True, text=True, timeout=120)
        if build.returncode:
            raise RuntimeError((build.stderr or build.stdout).strip()[-1000:])
        probe = subprocess.run(
            [rwenv.dotnet(), str(BINARY), str(dll)],
            capture_output=True, text=True, timeout=120)
        if probe.returncode:
            raise RuntimeError((probe.stderr or probe.stdout).strip()[-1000:])
        body = json.loads(probe.stdout)
        index = {"schema": 1, "assembly_sha256": digest,
                 "assembly": str(dll), **body}
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n")
        payload = envelope(
            "rwpeindex.build", "found", result_count=1,
            results=[{"index": str(destination), "types": len(index["types"]),
                      "assembly_sha256": digest}])
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, json.JSONDecodeError,
            subprocess.TimeoutExpired) as exc:
        payload = error("rwpeindex." + args.command, "tool_failure", str(exc))
    print(json.dumps(payload))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
