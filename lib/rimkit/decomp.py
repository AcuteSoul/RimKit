"""rimkit decomp: decompile the installed Assembly-CSharp.dll for `rimkit find -s`.

  rimkit decomp [--output DIR] [--force]

Writes DIR/Assembly-CSharp (C#), DIR/assembly.sha256, DIR/Version.txt and
DIR/ilspy-version.txt. DIR defaults to RIMKIT_DECOMP's parent, else
$RIMKIT_ROOT/decomp, which every tool reads without configuration. A snapshot
whose assembly.sha256 matches the installed DLL is kept unless --force.
The new tree is built next to DIR and swapped in only when it is complete.
"""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from rimkit import env as rwenv

KIT = Path(__file__).resolve().parents[2]
PROBE = "Verse/Pawn.cs"


def digest(path):
    value = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            value.update(chunk)
    return value.hexdigest()


def default_output():
    explicit = os.environ.get("RIMKIT_DECOMP") or os.environ.get("RIMWORLD_DECOMP")
    return Path(explicit).expanduser().parent if explicit else KIT / "decomp"


def pinned(output):
    try:
        return (output / "assembly.sha256").read_text().split()[0].lower()
    except (OSError, IndexError):
        return None


def decompile(output, force=False, ilspy=None, managed=None, game=None):
    env = rwenv.environment()
    managed = Path(managed or env.managed_dir)
    game = Path(game or env.game)
    assembly = managed / "Assembly-CSharp.dll"
    if not assembly.is_file():
        raise ValueError(f"{assembly} not found; set RIMWORLD_GAME (run `rimkit doctor`)")
    ilspy = Path(ilspy or rwenv.ilspycmd())
    if not ilspy.is_file():
        raise ValueError(f"ilspycmd not found at {ilspy}; dotnet tool install -g ilspycmd "
                         "or set RIMKIT_ILSPYCMD")
    sha = digest(assembly)
    output = Path(output).absolute()
    if not force and pinned(output) == sha and (output / "Assembly-CSharp" / PROBE).is_file():
        return output, sha, False
    output.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{output.name}.", dir=output.parent))
    try:
        result = subprocess.run([str(ilspy), "--disable-updatecheck", "-r", str(managed), "-p",
                                 "-o", str(work / "Assembly-CSharp"), str(assembly)],
                                capture_output=True, text=True, env=rwenv.ilspy_env())
        if result.returncode or not (work / "Assembly-CSharp" / PROBE).is_file():
            tail = (result.stderr or result.stdout).strip().splitlines()[-5:]
            raise ValueError("ilspycmd failed: " + (" | ".join(tail) or f"no {PROBE} written"))
        if digest(assembly) != sha:
            raise ValueError(f"{assembly} changed during decompilation; run again")
        (work / "assembly.sha256").write_text(f"{sha}  {assembly}\n")
        try:
            version = (game / "Version.txt").read_text().replace("\r", "").strip()
        except OSError:
            version = "unknown"
        (work / "Version.txt").write_text(version + "\n")
        probe = subprocess.run([str(ilspy), "--version"], capture_output=True, text=True,
                               env=rwenv.ilspy_env())
        (work / "ilspy-version.txt").write_text((probe.stdout or probe.stderr).strip() + "\n")
        old = None
        if output.exists():
            old = output.with_name(f".{output.name}.old")
            shutil.rmtree(old, ignore_errors=True)
            os.replace(output, old)
        os.replace(work, output)
        if old:
            shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return output, sha, True


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rimkit decomp", description=__doc__.strip().splitlines()[0])
    parser.add_argument("--output", type=Path, help="snapshot folder (default: %(default)s)",
                        default=default_output())
    parser.add_argument("--force", action="store_true", help="decompile even if the snapshot is fresh")
    args = parser.parse_args(argv)
    try:
        output, sha, made = decompile(args.output, args.force)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    files = sum(1 for _ in (output / "Assembly-CSharp").rglob("*.cs"))
    state = "created" if made else "up to date"
    print(f"{state} {output / 'Assembly-CSharp'} ({files} C# files, Assembly-CSharp.dll {sha[:12]})")
    if output != KIT / "decomp":
        print(f"export RIMKIT_DECOMP={output / 'Assembly-CSharp'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
