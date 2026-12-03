#!/usr/bin/env python3
"""Build and inspect a SHA-256 keyed PE metadata index."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from rwjson import envelope, error


ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / "metadata/Index.csproj"
BINARY = ROOT / "metadata/bin/Release/net8.0/Index.dll"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("build", "status"))
    ap.add_argument("dll")
    ap.add_argument("--output")
    args = ap.parse_args()
    dll = Path(args.dll).expanduser().resolve()
    try:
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
                index = json.loads(destination.read_text())
                status = "found" if index.get("assembly_sha256") == digest else "stale_index"
                payload = envelope(
                    "rwpeindex.status", status, result_count=1,
                    results=[{"index": str(destination),
                              "types": len(index.get("types", [])),
                              "assembly_sha256": index.get("assembly_sha256")}])
            print(json.dumps(payload))
            return 0 if payload["ok"] else 1
        build = subprocess.run(
            [str(Path.home() / ".dotnet/dotnet"), "build", str(PROJECT),
             "-c", "Release", "-v", "q", "--nologo"],
            capture_output=True, text=True, timeout=120)
        if build.returncode:
            raise RuntimeError((build.stderr or build.stdout).strip()[-1000:])
        probe = subprocess.run(
            [str(Path.home() / ".dotnet/dotnet"), str(BINARY), str(dll)],
            capture_output=True, text=True, timeout=120)
        if probe.returncode:
            raise RuntimeError((probe.stderr or probe.stdout).strip()[-1000:])
        body = json.loads(probe.stdout)
        index = {"schema": 1, "assembly_sha256": digest,
                 "assembly": str(dll), **body}
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n")
        payload = envelope(
            "rwpeindex.build", "found", result_count=len(index["types"]),
            results=[{"index": str(destination), "types": len(index["types"]),
                      "assembly_sha256": digest}])
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError,
            subprocess.TimeoutExpired) as exc:
        payload = error("rwpeindex." + args.command, "tool_failure", str(exc))
    print(json.dumps(payload))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
