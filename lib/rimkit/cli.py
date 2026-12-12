"""rimkit: one command for every RimKit tool.

Usage: rimkit <command> [arguments]   (rimkit <command> -h for its options)
"""

import runpy
import sys

# command -> (module in lib/rimkit, arguments put in front, one-line help)
COMMANDS = {
    "bench": ("bench", (), "benchmark tools or a local model, compare runs and render reports"),
    "evidence": ("evidence", (), "read a cached MCP report by SHA-256, with --full for the raw report"),
    "new": ("new", (), "create an empty 1.6 mod: rimkit new DIR --package author.mod [--csharp]"),
    "doctor": ("doctor", (), "what RimKit found and how to fix what is missing"),
    "decomp": ("decomp", (), "decompile the game DLL for rimkit find -s"),
    "env": ("env", (), "print a resolved path: rimkit env game|managed_dir|data|…"),
    "state": ("state", (), "show field reads, writes and Scribe bindings: rimkit state MOD FIELD [--type TYPE]"),
    "examples": ("examples", (), "source examples by mechanic: rimkit examples jobs [--in DIR] [--uses Reserve]"),
    "find": ("find", (), "API, --callers, XML, -d NAME --field PATH|--parents|--children|--references|--effective|--impact"),
    "xpath": ("queries", (), "select nodes from patched XML before inheritance: rimkit xpath EXPR [--mod DIR]"),
    "blueprint": ("queries", (), "print a Def or patch starter: rimkit blueprint NAME [--minimal|--patch --field PATH]"),
    "explain": ("explain", (), "look up a mechanic and verification steps: rimkit explain TOPIC"),
    "diff": ("diff", (), "compare api, def or mod inputs: rimkit diff KIND OLD NEW"),
    "runtime": ("runtime", (), "inspect a captured game snapshot: rimkit runtime FILE"),
    "check": ("check", (), "check changed files, or: rimkit check cs|csproj|def|patch|mod FILE, conflicts, harmony|saves|mechanics|compatibility|resources DIR"),
    "template": ("template", (), "a starter fragment and its checks: rimkit template TASK --version 1.6"),
    "trace": ("trace", ("trace",), "read-only trace of a term in a mod: rimkit trace MOD TERM [--compact|--json]"),
    "note": ("notes", ("note",), "save a fact for the next session: rimkit note \"file:line what\""),
    "notes": ("notes", ("notes",), "print the mod's notes"),
    "lock": ("build", ("lock",), "pin game/Harmony DLLs: rimkit lock --output LOCK (rimkit build MODDIR does it)"),
    "build": ("build", (), "C# build: rimkit build MODDIR (DLL into MODDIR/1.6/Assemblies)"),
    "stage": ("stage", (), "clean loadable copy: rimkit stage MODDIR --output DIR"),
    "test": ("test", (), "load a mod in an isolated game (RimWorld closed)"),
    "log": ("log", (), "group Player.log errors with a next step"),
    "accept": ("accept", (), "runtime acceptance evidence (load, Pickle, probe, save/reload)"),
    "release": ("release", ("check",), "read-only release-candidate check"),
    "index": ("index", (), "exact metadata/IL index and graph queries"),
}
CHECK_MODES = {"cs", "csproj", "def", "patch", "mod"}


def run_module(module, argv, prog):
    """Run lib/rimkit/<module>.py as a script with argv; return its exit code."""
    saved = sys.argv
    sys.argv = [prog, *argv]
    try:
        runpy.run_module(f"rimkit.{module}", run_name="__main__")
    except SystemExit as stop:
        code = stop.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return 1
    finally:
        sys.argv = saved
    return 0


def usage(stream=sys.stdout):
    print(__doc__.strip().splitlines()[2], file=stream)
    print(file=stream)
    width = max(map(len, COMMANDS))
    for name, (_, _, text) in COMMANDS.items():
        print(f"  {name:<{width}}  {text}", file=stream)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        usage()
        return 0 if argv else 2
    name, rest = argv[0], argv[1:]
    if name not in COMMANDS:
        print(f"rimkit: unknown command {name!r}", file=sys.stderr)
        usage(sys.stderr)
        return 2
    module, front, _ = COMMANDS[name]
    if name == "find":
        flags = {arg.partition("=")[0] for arg in rest if arg.startswith("--")}
        if flags & {"--effective", "--impact"}:
            module = "effective"
        elif flags & {"--callers", "--callees", "--overrides", "--implementations"}:
            module = "relations"
        elif flags & {"--field", "--parents", "--children", "--references", "--compare-runtime"}:
            module = "queries"
    if name == "check":
        mode = next((arg for arg in rest if arg != "--json"), None)
        checks = {"mechanics": "state", "compatibility": "compatibility", "resources": "resources"}
        if mode in checks:
            rest.remove(mode)
            return run_module(checks[mode], rest, prog=f"rimkit check {mode}")
    if name == "check" and not CHECK_MODES & set(rest):
        if mode in {"conflicts", "harmony", "saves"}:
            if rest[0] == "--json":
                rest = [*rest[1:], "--json"]
            return run_module("effective" if mode == "conflicts" else "mechanics",
                              rest, prog="rimkit check")
        module, front = "notes", ("check",)
    if front and rest[:1] == list(front):
        front = ()
    return run_module(module, [*front, *rest], prog=f"rimkit {name}")


def print_trace(row, status, warnings):
    """Show the useful part of a trace without repeating the source reports."""
    from pathlib import Path
    print(f"{row['task']} [{status}]")
    for item in row.get("nearest_example", [])[:4]:
        print(f"  {Path(item['file']).name}:{item['line']}  {item['text'].strip()[:180]}")
    for link in row.get("xml_class_links", [])[:5]:
        if "class" in link:
            origin = " via " + link["inherited_from"] if link.get("inherited_from") else ""
            print(f"  {link['xml_field']} = {link['class']}{origin} [{link['status']}]")
    owner = row.get("possible_owner", {})
    if owner.get("status") == "INFERRED":
        for cls in owner["value"][:3]:
            print(f"  {cls['qualified']} [{owner['status']}] {Path(cls['file']).name}:{cls['line']}")
            for cb in cls["callbacks"][:5]:
                print(f"    {cb['member']} at line {cb['line']}")
    for step in row.get("mechanics", [])[:10]:
        path = Path(step["file"]).name
        if "actions" in step:
            for signal in step["actions"][:8]:
                arg = signal.get("job") or signal.get("target") or signal.get("key") or ""
                member = "." + signal["in"] if "in" in signal else ""
                print(f"  {step['from']}{member} -> {signal['action']} {arg} [{step['status']}] {path}:{signal['line']}")
        else:
            amount = " = " + step["value"] if "value" in step else ""
            print(f"  {step['from']} -> {step['field']} -> {step['to']}{amount} "
                  f"[{step['status']}] {path}:{step['line']}")
    edges = row.get("il_edges", [])
    for edge in sorted(edges, key=lambda e: e["direction"] != "incoming")[:5]:
        dispatch = f" via {edge['dispatch_target']}" if edge.get("dispatch_target") else ""
        print(f"  {edge['from']} -> {edge['to']}{dispatch} [{edge['status']}]")
    if len(edges) > 5:
        print(f"  {len(edges) - 5} more call sites in --json")
    for note in dict.fromkeys([*warnings, *row.get("unknowns", [])]):
        print(f"? {note[:200]}")
    print("Use --json for source paths and evidence.")
