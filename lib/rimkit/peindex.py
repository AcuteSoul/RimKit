"""Build and inspect a SHA-256 keyed PE metadata index."""

import argparse
import difflib
import json
import os
import subprocess
import sys
from pathlib import Path

from rimkit.report import envelope, error
from rimkit.typeindex import extract_metadata, file_sha256, write_index

PE_SCHEMA = 2


def cache_path(digest):
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "rimkit/pe-index" / f"{digest}.json"


def read_cached(path, digest):
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (isinstance(body, dict) and body.get("schema") == PE_SCHEMA
            and body.get("assembly_sha256") == digest and isinstance(body.get("types"), list)
            and isinstance(body.get("edges"), list)):
        return body
    return None


def load(dll, *, digest=None, output=None):
    """Lazily read IL by content hash, rebinding a reused index to its input path."""
    dll = Path(dll).expanduser().resolve()
    digest = digest or file_sha256(dll)
    cached = cache_path(digest)
    destination = Path(output).expanduser() if output else cached
    if destination.resolve() == dll:
        raise ValueError("output must differ from the input DLL")
    body = read_cached(destination, digest)
    if body and body.get("assembly") == str(dll):
        return body, True
    if body is None and destination != cached:
        body = read_cached(cached, digest)
    reused = body is not None
    if not reused:
        body = {**extract_metadata(dll, digest), "schema": PE_SCHEMA}
    body["assembly"] = str(dll)
    try:
        write_index(destination, body)
    except OSError:
        if output is not None:
            raise
    return body, reused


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
                    not assembly.is_file() or file_sha256(assembly) != index.get("assembly_sha256")):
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
        digest = file_sha256(dll)
        destination = Path(args.output).expanduser() if args.output else cache_path(digest)
        if args.command == "status":
            if not destination.is_file():
                payload = error("rwpeindex.status", "not_found",
                                f"index not found: {destination}")
            else:
                index = read_cached(destination, digest)
                status = "found" if index else "stale_index"
                payload = envelope(
                    "rwpeindex.status", status, result_count=1,
                    results=[{"index": str(destination),
                              "types": len(index["types"]) if index else None,
                              "assembly_sha256": digest,
                              "current": bool(index)}])
            print(json.dumps(payload))
            return 0 if payload["ok"] else 1
        index, reused = load(dll, digest=digest, output=destination)
        payload = envelope(
            "rwpeindex.build", "found", result_count=1,
            results=[{"index": str(destination), "types": len(index["types"]),
                      "assembly_sha256": digest, "reused": reused}])
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, json.JSONDecodeError,
            subprocess.TimeoutExpired) as exc:
        payload = error("rwpeindex." + args.command, "tool_failure", str(exc))
    print(json.dumps(payload))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
