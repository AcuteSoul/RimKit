"""Small helpers that save a small model steps: a notebook and a file checker.

  rimkit note [--source FILE] "text"   append a fact or open question to MOD/.rimkit/notes.md
  rimkit notes [--brief | --clear]     read recent notes, print all or clear
  rimkit check [PATH ...]    run the matching rimkit check for each path: Patch XML ->
                             patch, Defs XML -> def, .cs -> cs of its whole project
                             folder, mod folder -> mod plus its C# projects,
                             About.xml/LoadFolders.xml -> mod. Without PATH: the
                             files Git reports as changed under the current folder.

MOD is the nearest folder upwards with About/About.xml, else the current
folder. rimcode supplies a bounded digest of .rimkit/notes.md at startup.
"""

import argparse
import json
import re
import os
from pathlib import Path
import subprocess
import sys

from rimkit.report import FAILURE_STATUSES, emit, envelope, file_hash

BIN = Path(__file__).resolve().parents[2] / "bin"
NOTES = Path(".rimkit") / "notes.md"
HEADER = "# Notes (rimkit note)\n\n"
SOURCE_MARKER = re.compile(r"^(.*) \[source: (.+); sha256=([0-9a-f]{64})\]$")


def mod_root(start=None):
    here = Path(start or Path.cwd()).resolve()
    return next((p for p in (here, *here.parents) if (p / "About" / "About.xml").is_file()), here)


def notes_file():
    return mod_root() / NOTES


def cmd_note(args):
    text = " ".join(args.text).strip()
    if not text or len(text.splitlines()) != 1:
        raise ValueError("a note is one non-empty line")
    path = notes_file()
    path.parent.mkdir(exist_ok=True)
    ignore = path.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    rendered = text
    if args.source:
        root = mod_root().resolve()
        source = Path(args.source).expanduser().resolve()
        try:
            relative = source.relative_to(root).as_posix()
        except ValueError:
            raise ValueError("--source must be a file inside the mod")
        if not source.is_file():
            raise ValueError("--source must be an existing file inside the mod")
        fingerprint = file_hash(source)
        rendered += f" [source: {relative}; sha256={fingerprint}]"
    if f"- {rendered}" not in lines:
        with path.open("a", encoding="utf-8") as stream:
            stream.write(("" if lines else HEADER) + f"- {rendered}\n")
    print(f"noted in {path}")
    return 0


def cmd_notes(args):
    path = notes_file()
    if args.clear:
        path.unlink(missing_ok=True)
        print(f"cleared {path}")
        return 0
    if args.brief:
        print(brief_notes(mod_root(), limit=args.limit), end="")
        return 0
    print(path.read_text(encoding="utf-8").rstrip() if path.is_file() else f"no notes in {path}")
    return 0


def brief_notes(root, limit=1600):
    """Return recent notebook lines, annotating proof-backed notes when stale.

    The result is UTF-8 byte bounded. Legacy/freeform notes remain intact and
    are labeled unverified because they carry no source fingerprint.
    """
    root = Path(root).resolve()
    path = root / NOTES
    if not path.is_file():
        return ""
    if limit <= 0:
        return ""
    lines = path.read_text(encoding="utf-8").splitlines()
    chosen, fingerprints, seen = [], {}, set()
    remaining = limit
    for line in reversed(lines):
        if not line.strip() or line.startswith("#"):
            continue
        match = SOURCE_MARKER.match(line[2:]) if line.startswith("- ") else None
        if match:
            text, source_name, expected = match.groups()
            if (source_name, text) in seen:
                continue
            seen.add((source_name, text))
            if source_name not in fingerprints:
                try:
                    source = (root / source_name).resolve()
                    source.relative_to(root)
                    if not source.is_file():
                        raise ValueError("not a file")
                    fingerprints[source_name] = file_hash(source)
                except (ValueError, OSError, RuntimeError):
                    fingerprints[source_name] = None
            state = "source unchanged" if fingerprints[source_name] == expected else "STALE"
            line = f"- [{state}: {source_name}] {text}"
        else:
            line = "- [unverified] " + line.removeprefix("- ")
        size = len(line.encode()) + 1
        if size > remaining:
            if remaining >= 5:
                chosen.append(line.encode()[:remaining-4].decode("utf-8", "ignore") + "...")
            break
        chosen.append(line)
        remaining -= size
    return "".join(line + "\n" for line in reversed(chosen))


def check_argv(path):
    """The rimkit check call for one path, or a reason why none applies."""
    if path.is_dir():
        return ["mod", str(path), "--deep"] if (path / "About" / "About.xml").is_file() else "not a mod folder"
    name = path.name.casefold()
    if name.endswith(".cs"):
        # One file alone misses the types of its neighbours: compile its project folder.
        return ["cs", str(project_folder(path))]
    if name.endswith(".csproj"):
        return ["csproj", str(path)]
    if not name.endswith(".xml"):
        return "no check for this file type"
    if name in ("about.xml", "loadfolders.xml"):
        return ["mod", str(mod_root(path.parent))]
    try:
        from lxml import etree
        root = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True)).getroot()
    except Exception as exc:  # every lxml error here means "not well-formed"
        return ["xml-error", str(exc).splitlines()[0]]
    return {"Patch": ["patch", str(path)], "Defs": ["def", str(path)]}.get(
        root.tag, "not a Patch or Defs file")


def project_folder(path):
    """The folder of the nearest .csproj above PATH (inside the mod), else the file's folder."""
    for folder in path.parents:
        if any(folder.glob("*.csproj")):
            return folder
        if (folder / "About" / "About.xml").is_file():
            break
    return path.parent


def mod_projects(mod):
    """The C# project folders of a mod (Source/NAME/NAME.csproj)."""
    return sorted({csproj.parent for csproj in (mod / "Source").glob("**/*.csproj")
                   if not {"obj", "bin"} & set(csproj.relative_to(mod).parts)})


def changed_files():
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True)
    if top.returncode:
        raise ValueError("not a Git folder: pass the files or the mod folder to check")
    root = Path(os.fsdecode(top.stdout).strip()).resolve()
    cwd = Path.cwd().resolve()
    try:
        scope = cwd.relative_to(root).as_posix() or "."
    except ValueError:
        raise ValueError("current folder is outside the Git worktree")
    proc = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "-z",
                           "--untracked-files=all", "--", scope], capture_output=True)
    if proc.returncode:
        raise ValueError("not a Git folder: pass the files or the mod folder to check")
    records = proc.stdout.split(b"\0")
    paths, index = [], 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        status, raw_path = record[:2], record[3:]
        if b"R" in status or b"C" in status:
            index += 1
        if status.strip() == b"D":
            continue
        paths.append(Path(os.fsdecode(raw_path)))
    return [(root / p).resolve() for p in paths]


def run_one(path, extra, argv=None):
    argv = argv or check_argv(path)
    if isinstance(argv, str):
        return {"path": str(path), "ok": True, "status": "skipped", "problems": [argv]}
    if argv[0] == "xml-error":
        return {"path": str(path), "ok": False, "status": "invalid_input",
                "problems": [f"XML is not well-formed: {argv[1]}"]}
    command = [sys.executable, str(BIN / "rwcheck"), "--json", *argv] + (extra if argv[0] == "cs" else [])
    proc = subprocess.run(command, capture_output=True, text=True, timeout=900)
    try:
        report = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"path": str(path), "ok": False, "status": "tool_failure", "command": argv,
                "problems": [(proc.stderr or proc.stdout).strip()[-300:] or "rimkit check gave no report"]}
    ok = proc.returncode == 0 and report.get("status") not in FAILURE_STATUSES
    problems = [] if ok else ([w for w in report.get("warnings", [])
                               if w and not re.fullmatch(r"\d+ problem\(s\)", w)]
                              or [report.get("error") or report.get("status", "failed")])
    errors = [d for d in report.get("diagnostics", []) if d.get("severity") == "error"]
    if errors:
        problems = [f"{d['file']}:{d.get('line') or '?'} {d['code']} {d['message']}" for d in errors]
    repair = report.get("repair") or (errors[0].get("repair") if errors else None)
    return {"path": str(path), "ok": ok, "status": report.get("status"),
            **({"repair": repair} if repair else {}), "command": ["rwcheck", *argv],
            "unknowns": report.get("unknowns", []), "warnings": report.get("warnings", []),
            "evidence_levels": report.get("evidence_levels", {}),
            "problems": problems[:5], "evidence": report.get("evidence", [])}


def cmd_check(args):
    paths = [Path(p).expanduser().resolve() for p in args.paths] or changed_files()
    if not args.paths:
        # A changed mod gets one deep check process. This shares one profile
        # and Def corpus across all sibling Defs and patches.
        mod_roots, grouped = set(), set()
        for path in paths:
            owner = next((p for p in path.parents if (p / "About" / "About.xml").is_file()), None)
            relevant = ("Defs" in path.parts or "Patches" in path.parts
                        or path.name.casefold() in {"about.xml", "loadfolders.xml"})
            if owner is not None and relevant:
                mod_roots.add(owner)
                grouped.add(path)
        if grouped:
            paths = [path for path in paths if path not in grouped] + sorted(mod_roots)
    if not paths:
        raise ValueError("nothing changed; pass the files or the mod folder to check")
    extra = [arg for pkg in args.with_source for arg in ("--with-source", pkg)]
    seen, rows = set(), []
    for path in paths:
        if not path.exists():
            rows.append({"path": str(path), "ok": False, "status": "not_found", "problems": ["no such file"]})
            continue
        argv = check_argv(path)
        key = tuple(argv) if isinstance(argv, list) and argv[0] != "xml-error" else (str(path),)
        if key in seen:
            continue
        seen.add(key)
        rows.append(run_one(path, extra))
        if path.is_dir() and isinstance(argv, list) and argv[0] == "mod":
            for project in mod_projects(path):
                if ("cs", str(project)) not in seen:
                    seen.add(("cs", str(project)))
                    rows.append(run_one(project, extra, ["cs", str(project)]))
    failed = [r for r in rows if not r["ok"]]
    checked = [r for r in rows if r.get("status") != "skipped"]
    if not checked:
        failed.append({"path": ".", "ok": False, "status": "unchecked",
                       "problems": ["no supported file checks were run"]})
    if args.json:
        return emit(envelope("rimkit.check", "invalid_input" if failed else "checked", results=rows,
                             unknowns=list(dict.fromkeys(u for r in rows for u in r.get("unknowns", []))),
                             **({"warnings": ["no supported file checks were run"]} if not checked else {})),
                    1 if failed else 0)
    for r in rows:
        mark = "ok  " if r["ok"] and r["status"] != "skipped" else ("skip" if r["ok"] else "FAIL")
        detail = f": {r['problems'][0]}" if r["problems"] else ""
        print(f"{mark} {r['path']}{detail}")
        if r.get("repair"):
            print("     Review " + json.dumps(r["repair"], ensure_ascii=False))
        for note in r.get("unknowns", [])[:2]:
            print(f"     unchecked: {note}")
    print(f"next: fix {failed[0]['path']} and run rimkit check again" if failed else
          "next: review unchecked items" if any(r.get("unknowns") or r["status"] == "skipped" for r in rows)
          else "next: all checked")
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rimkit", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    note = sub.add_parser("note", help="append a line to .rimkit/notes.md")
    note.add_argument("--source", help="fingerprint an existing file inside the mod")
    note.add_argument("text", nargs="+")
    notes = sub.add_parser("notes", help="print the notes")
    mode = notes.add_mutually_exclusive_group()
    mode.add_argument("--clear", action="store_true")
    mode.add_argument("--brief", action="store_true", help="print bounded recent notes with stale source labels")
    notes.add_argument("--limit", type=int, default=1600, help="maximum UTF-8 bytes for --brief")
    check = sub.add_parser(
        "check", help="run the matching rimkit check for each path",
        description="Check changed files, an explicit path, or a specific part of a mod.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Targeted checks
  rimkit check def|patch|cs|csproj|mod PATH
  rimkit check --json --history patch FILE
  rimkit check conflicts [--mod DIR] [--profile PATH]
  rimkit check compatibility DIR [--without PID] [--order PID,PID]
  rimkit check resources DIR [--profile PATH]
  rimkit check harmony DIR
  rimkit check saves DIR [OLD_DIR]
  rimkit check mechanics DIR""")
    check.add_argument("paths", nargs="*")
    check.add_argument("--with-source", action="append", default=[], metavar="PKG")
    check.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        return {"note": cmd_note, "notes": cmd_notes, "check": cmd_check}[args.command](args)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        if getattr(args, "json", False):
            return emit(envelope(f"rimkit.{args.command}", "invalid_input", warnings=[str(exc)]), 2)
        print(f"FAIL {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
