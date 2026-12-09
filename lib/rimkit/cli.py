"""rimkit: one command for every RimKit tool.

Usage: rimkit <command> [arguments]   (rimkit <command> -h for its options)
"""

import runpy
import sys

# command -> (module in lib/rimkit, arguments put in front, one-line help)
COMMANDS = {
    "new": ("new", (), "create an empty 1.6 mod: rimkit new DIR --package author.mod [--csharp]"),
    "doctor": ("doctor", (), "what RimKit found and how to fix what is missing"),
    "decomp": ("decomp", (), "decompile the game DLL for rimkit find -s"),
    "env": ("env", (), "print a resolved path: rimkit env game|managed_dir|data|…"),
    "find": ("find", (), "look up real API, Defs, XML tags and source"),
    "check": ("check", (), "check changed files, or: rimkit check cs|csproj|def|patch|mod FILE"),
    "template": ("template", (), "a verified template and its checks: rimkit template TASK --version 1.6"),
    "trace": ("trace", ("trace",), "read-only trace of a term in a mod: rimkit trace MOD TERM"),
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
    if name == "check" and not CHECK_MODES & set(rest):
        module, front = "notes", ("check",)
    if front and rest[:1] == list(front):
        front = ()
    return run_module(module, [*front, *rest], prog=f"rimkit {name}")
