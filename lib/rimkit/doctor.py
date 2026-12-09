"""rimkit doctor [--json]: check Python, lxml, rg, .NET, ILSpy, the game, the mod
profile, Harmony, the decompiled source snapshot, OpenCode and llama-server.
Exit 0 when nothing required is missing.

Locations come from lib/rimkit/env.py (RIMWORLD_GAME, RIMWORLD_STEAMAPPS,
RIMWORLD_WORKSHOP, RIMWORLD_DATA, RIMWORLD_MODSCONFIG, RIMKIT_DECOMP,
RIMKIT_DOTNET, RIMKIT_ILSPYCMD, RIMKIT_SCRATCH). `rimkit env` prints them.
"""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from rimkit import env as rwenv
from rimkit.report import emit, envelope

KIT = Path(__file__).resolve().parents[2]
OK, WARN, FAIL = "ok", "warn", "fail"


def row(check, status, detail, fix=None):
    return {"check": check, "status": status, "detail": detail, **({"fix": fix} if fix else {})}


def digest(path):
    value = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            value.update(chunk)
    return value.hexdigest()


def run(argv):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)
    return result.returncode, (result.stdout + result.stderr).strip()


def path_check():
    """Agents type `rimkit`, not KIT/bin/rimkit: say how to put it on PATH."""
    found = shutil.which("rimkit")
    bin_dir = KIT / "bin"
    if found and Path(found).resolve().parent == bin_dir.resolve():
        return row("rimkit", OK, found)
    if os.name == "nt":
        fix = f'setx PATH "%PATH%;{bin_dir}" (new terminals), or call {bin_dir / "rimkit.cmd"}'
    else:
        fix = (f'echo \'export PATH="{bin_dir}:$PATH"\' >> ~/.bashrc (or ~/.zshrc), '
               f"or call {bin_dir / 'rimkit'}")
    detail = f"another rimkit first on PATH: {found}" if found else "not on PATH"
    return row("rimkit", WARN, detail, fix)


def tool_checks():
    rows = []
    version = ".".join(map(str, sys.version_info[:3]))
    rows.append(row("python", OK if sys.version_info >= (3, 9) else FAIL, version,
                    None if sys.version_info >= (3, 9) else "install Python 3.9 or newer"))
    try:
        from lxml import etree
        rows.append(row("lxml", OK, ".".join(map(str, etree.LXML_VERSION[:3]))))
    except ImportError:
        rows.append(row("lxml", FAIL, "not importable", "python3 -m pip install -r requirements.txt"))
    rg = shutil.which("rg")
    rows.append(row("ripgrep", OK if rg else FAIL, rg or "rg not on PATH",
                    None if rg else "install ripgrep (rimkit find and rimkit check search with rg)"))

    rows.append(path_check())

    dotnet = rwenv.dotnet()
    code, output = run([dotnet, "--list-sdks"]) if Path(dotnet).is_file() else (None, "")
    majors = [int(m) for m in re.findall(r"^(\d+)\.", output, re.M)] if code == 0 else []
    if any(major >= 8 for major in majors):
        rows.append(row("dotnet", OK, f"{dotnet} (SDK {max(majors)})"))
    else:
        rows.append(row("dotnet", FAIL, f"{dotnet}: no .NET SDK 8+",
                        "install .NET SDK 8+ or set RIMKIT_DOTNET (needed by rimkit check cs and rimkit build)"))
    ilspy = rwenv.ilspycmd()
    rows.append(row("ilspycmd", OK if ilspy.is_file() else WARN, str(ilspy),
                    None if ilspy.is_file() else
                    "dotnet tool install -g ilspycmd, or set RIMKIT_ILSPYCMD (needed by rimkit find --dll)"))
    return rows


def game_checks(env):
    rows = []
    variables = "set RIMWORLD_GAME (game folder) or RIMWORLD_STEAMAPPS (Steam library)"
    if not env.game.is_dir():
        return [row("game", FAIL, f"{env.game} not found ({env.sources['game']})", variables)], None
    version_file = env.version_file
    try:
        version = version_file.read_text(encoding="utf-8").strip()
    except OSError:
        version = ""
    supported = version.startswith(rwenv.GAME_VERSION + ".")
    rows.append(row("game", OK if supported else FAIL,
                    f"{env.game} ({env.sources['game']}), Version.txt {version or 'missing'}",
                    None if supported else f"RimKit supports RimWorld {rwenv.GAME_VERSION} only"))
    required = [name for name in rwenv.version_profile()["dlls"] if name != "0Harmony.dll"]
    missing = [name for name in required if not (env.managed_dir / name).is_file()]
    rows.append(row("game_dlls", FAIL if missing else OK,
                    f"{env.managed_dir} ({env.layout} layout)" + (f", missing {', '.join(missing)}" if missing else ""),
                    variables if missing else None))
    rows.append(row("executable", OK if env.executable.is_file() else WARN, str(env.executable),
                    None if env.executable.is_file() else "rimkit test needs the game executable"))
    if env.workshop is None:
        rows.append(row("workshop", OK, "none (non-Steam game); mods come from Data and Mods"))
    else:
        exists = env.workshop.is_dir()
        rows.append(row("workshop", OK if exists else WARN, str(env.workshop),
                        None if exists else "set RIMWORLD_WORKSHOP if Workshop mods live elsewhere"))
    assembly = env.managed_dir / "Assembly-CSharp.dll"
    return rows, (digest(assembly) if assembly.is_file() else None)


def profile_checks(env):
    config = env.mods_config
    if not config.is_file():
        return [row("profile", FAIL, f"{config} not found ({env.sources['mods_config']})",
                    "start RimWorld once, set RIMWORLD_DATA, or set RIMWORLD_MODSCONFIG")]
    try:
        from lxml import etree
        from rimkit.modprofile import Profile, mod_assembly
        profile = Profile(config)
    except ImportError:
        return [row("profile", FAIL, f"{config}: lxml is required to read it")]
    except (OSError, ValueError, etree.XMLSyntaxError) as exc:
        return [row("profile", FAIL, f"{config}: {exc}")]
    rows = []
    missing = [pid for pid in profile.order if not profile.installed.get(pid)]
    ambiguous = [pid for pid in profile.order if len(profile.installed.get(pid, ())) > 1]
    status = FAIL if profile.version != rwenv.GAME_VERSION else (WARN if missing or ambiguous else OK)
    detail = f"{config}, version {profile.build}, {len(profile.order)} active mods"
    if missing:
        detail += f", not installed: {', '.join(missing)}"
    if ambiguous:
        detail += f", several copies: {', '.join(ambiguous)}"
    rows.append(row("profile", status, detail))
    harmony = "brrainz.harmony"
    if harmony not in profile.active:
        rows.append(row("harmony", WARN, f"{harmony} is not active in the profile",
                        "activate Harmony for C# mods and rimkit lock"))
    else:
        try:
            path = mod_assembly(harmony, "0Harmony.dll", profile=profile, strict=True)
        except ValueError as exc:
            rows.append(row("harmony", FAIL, str(exc), "keep one copy of Harmony"))
        else:
            rows.append(row("harmony", OK if path else FAIL, str(path) if path else
                            f"{harmony} active but no 1.6 0Harmony.dll found"))
    return rows


def decomp_checks(assembly_hash):
    source = rwenv.decomp_dir()
    fix = "rimkit decomp"
    if not source.is_dir():
        return [row("decomp", WARN, f"{source} not found; rimkit find -s cannot search game C#", fix)]
    pin = source.parent / "assembly.sha256"
    try:
        pinned = pin.read_text().split()[0].lower()
    except (OSError, IndexError):
        return [row("decomp", WARN, f"{source}: no assembly.sha256, freshness unknown", fix)]
    if assembly_hash is None:
        return [row("decomp", WARN, f"{source}: game DLL missing, freshness unknown")]
    fresh = pinned == assembly_hash
    return [row("decomp", OK if fresh else WARN,
                f"{source}: " + ("matches the installed Assembly-CSharp.dll" if fresh else
                                 "made from another Assembly-CSharp.dll"),
                None if fresh else "recreate the snapshot: " + fix)]


def agent_checks():
    rows = []
    for name, purpose in (("opencode", "rimcode"), ("llama-server", "the local rimmod model")):
        found = shutil.which(name)
        rows.append(row(name, OK if found else WARN, found or f"not on PATH (optional, for {purpose})"))
    scratch = rwenv.scratch_root()
    try:
        scratch.mkdir(parents=True, exist_ok=True)
        writable = os.access(scratch, os.W_OK)
    except OSError:
        writable = False
    rows.append(row("scratch", OK if writable else FAIL, str(scratch),
                    None if writable else "set RIMKIT_SCRATCH to a writable folder"))
    return rows


def doctor(json_output):
    env = rwenv.environment()
    rows = tool_checks()
    game_rows, assembly_hash = game_checks(env)
    rows += game_rows + profile_checks(env) + decomp_checks(assembly_hash) + agent_checks()
    failed = [r for r in rows if r["status"] == FAIL]
    if json_output:
        payload = envelope("rimkit.doctor", "source_missing" if failed else "checked", results=rows,
                           warnings=[f"{r['check']}: {r['detail']}" for r in rows if r["status"] == WARN],
                           environment=env.describe())
        return emit(payload, 1 if failed else 0)
    marks = {OK: "ok  ", WARN: "warn", FAIL: "FAIL"}
    for r in rows:
        print(f"{marks[r['status']]} {r['check']:<12} {r['detail']}")
        if r.get("fix"):
            print(f"     {'':<12} -> {r['fix']}")
    print(f"{len(failed)} required check(s) failed" if failed else "ready")
    return 1 if failed else 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if set(argv) <= {"--json"}:
        return doctor("--json" in argv)
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
