"""Build a trusted SDK-style C# library for RimWorld 1.6 into a separate staging directory."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from rimkit import env as rwenv


ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "templates/catalog.json"
GAME_VERSION = rwenv.GAME_VERSION
DLL_NAME = re.compile(r"[A-Za-z0-9_.-]+\.dll", re.IGNORECASE)
INCOMPATIBLE_DLLS = {"unitystubs.dll", "waylith.dll"}

# Read PE metadata without loading or running the assemblies, as rimkit find does.
PE_PROBE = r"""
using System;
using System.IO;
using System.Linq;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Text.Json;

object ReadAssembly(string path)
{
    using var file = File.OpenRead(path);
    using var pe = new PEReader(file);
    var reader = pe.GetMetadataReader();
    var definition = reader.GetAssemblyDefinition();
    string framework = null;
    bool referenceAssembly = false;
    foreach (var handle in definition.GetCustomAttributes())
    {
        var attribute = reader.GetCustomAttribute(handle);
        if (attribute.Constructor.Kind != HandleKind.MemberReference)
            continue;
        var member = reader.GetMemberReference((MemberReferenceHandle)attribute.Constructor);
        if (member.Parent.Kind != HandleKind.TypeReference)
            continue;
        var type = reader.GetTypeReference((TypeReferenceHandle)member.Parent);
        var name = reader.GetString(type.Namespace) + "." + reader.GetString(type.Name);
        if (name == "System.Runtime.CompilerServices.ReferenceAssemblyAttribute")
            referenceAssembly = true;
        if (name == "System.Runtime.Versioning.TargetFrameworkAttribute")
        {
            var value = reader.GetBlobReader(attribute.Value);
            if (value.ReadUInt16() == 1)
                framework = value.ReadSerializedString();
        }
    }
    return new {
        path, name = reader.GetString(definition.Name), major = definition.Version.Major,
        framework, referenceAssembly,
        references = reader.AssemblyReferences.Select(handle =>
        {
            var reference = reader.GetAssemblyReference(handle);
            return new { name = reader.GetString(reference.Name), major = reference.Version.Major };
        }).ToArray()
    };
}

try
{
    Console.WriteLine(JsonSerializer.Serialize(args.Select(ReadAssembly).ToArray()));
    return 0;
}
catch (Exception error) when (error is IOException or BadImageFormatException or InvalidOperationException)
{
    Console.Error.WriteLine(error.Message);
    return 1;
}
"""


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError(f"duplicate JSON key in {path}")
        return result

    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return data


def require_version(version):
    if version != GAME_VERSION:
        raise ValueError(f"unsupported RimWorld version: {version}")


def pinned_dlls(lock, profile):
    """Validate an explicit dependency set; resolve paths relative to its lock."""
    data = read_json(lock)
    if data.get("game_version") != GAME_VERSION:
        raise ValueError(f"reference lock game_version must be {GAME_VERSION}")
    entries = data.get("dlls")
    if not isinstance(entries, dict):
        raise ValueError("reference lock requires a dlls object")
    required = set(profile["dlls"])
    if missing := required - entries.keys():
        raise ValueError(f"missing DLL pins: {', '.join(sorted(missing))}")
    result = {}
    seen = set()
    for name, entry in sorted(entries.items()):
        lower = name.casefold()
        if not DLL_NAME.fullmatch(name) or lower in seen or lower in INCOMPATIBLE_DLLS:
            raise ValueError(f"invalid, duplicate or wrong-profile DLL pin: {name}")
        seen.add(lower)
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ValueError(f"{name}: expected path and sha256")
        digest = entry.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise ValueError(f"{name}: expected a SHA-256 pin")
        path = (lock.parent / Path(entry["path"]).expanduser()).resolve()
        if path.name.casefold() != name.casefold() or not path.is_file():
            raise ValueError(f"missing DLL or filename mismatch for {name}: {path}")
        if sha256(path) != digest.lower():
            raise ValueError(f"SHA-256 mismatch for {name}: {path}")
        result[name] = {"path": str(path), "sha256": digest.lower()}
    return result


def run(argv, cwd, env=None):
    process = subprocess.run(argv, cwd=cwd, env=env, text=True, capture_output=True, timeout=300)
    if process.returncode:
        message = (process.stdout + process.stderr).strip()
        raise ValueError(f"{Path(argv[0]).name} exited {process.returncode}\n{message[-6000:]}")
    return process.stdout.strip()


def msbuild_escape(value):
    # MSBuild parses property separators and item syntax even without a shell.
    return re.sub(r"[%$@();?*',]", lambda match: f"%{ord(match[0]):02X}", str(value))


def build_targets(path, work, pins, framework):
    refs = []
    for name in pins:
        include = Path(name).stem
        hint = escape(msbuild_escape(work / "references" / name))
        refs.append(f'<_RimKitPinned Include="{include}"><HintPath>{hint}</HintPath>'
                    '<Private>false</Private></_RimKitPinned>')
    # Resolve using project references when present, then audit the actual compiler
    # paths. Explicit project HintPaths therefore cannot bypass the lock.
    path.write_text(f"""<Project>
  <PropertyGroup>
    <DefaultItemExcludes>$(DefaultItemExcludes);obj/**;bin/**</DefaultItemExcludes>
  </PropertyGroup>
  <Target Name="_RimKitCheckProject" BeforeTargets="PrepareForBuild">
    <Error Condition="'$(TargetFramework)' != '{framework}' Or '$(TargetFrameworks)' != ''"
           Text="Expected the single target framework {framework}; got $(TargetFramework) $(TargetFrameworks)." />
    <Error Condition="'$(OutputType)' != 'Library' Or '@(ProjectReference)' != ''"
           Text="Expected a C# library. Pin referenced mod DLLs instead of building other projects." />
  </Target>
  <Target Name="_RimKitAddReferences" BeforeTargets="ResolveAssemblyReferences">
    <ItemGroup>
      {''.join(refs)}
      <_RimKitPinned Remove="@(Reference)" />
      <Reference Include="@(_RimKitPinned)" />
    </ItemGroup>
  </Target>
  <Target Name="_RimKitRecordCompilerInputs" BeforeTargets="CoreCompile">
    <ItemGroup>
      <RimKitReferences Include="@(ReferencePathWithRefAssemblies)" />
      <RimKitSources Include="@(Compile)" />
      <RimKitAnalyzers Include="@(Analyzer)" />
    </ItemGroup>
  </Target>
</Project>
""", encoding="utf-8")


def prepare_probe(dotnet, sdk, work, env):
    folder = work / "probe"
    folder.mkdir()
    (folder / "global.json").write_text(json.dumps({"sdk": {"version": sdk, "rollForward": "disable"}}),
                                       encoding="utf-8")
    framework = f"net{sdk.split('.')[0]}.0"
    (folder / "Probe.csproj").write_text(
        f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>{framework}</TargetFramework>'
        '<OutputType>Exe</OutputType><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>',
        encoding="utf-8",
    )
    (folder / "Program.cs").write_text(PE_PROBE, encoding="utf-8")
    run([dotnet, "build", "--nologo", "-v:q", "-c", "Release", "-p:UseSharedCompilation=false"],
        folder, env)
    binary = folder / f"bin/Release/{framework}/Probe.dll"

    def inspect(files):
        return json.loads(run([dotnet, str(binary), *map(str, files)], folder, env))

    return inspect


def verify_profile(rows, pins, profile):
    for row in rows:
        filename = Path(row["path"]).name
        if row["name"].casefold() != Path(filename).stem.casefold():
            raise ValueError(f"DLL assembly identity mismatch: {filename} declares {row['name']}")
        framework = row["framework"] or ""
        if framework.startswith(".NETCoreApp,"):
            raise ValueError(f"{filename} targets {framework}, incompatible with the 1.6 profile")
        if filename == "0Harmony.dll" and row["major"] != profile["harmony_major"]:
            raise ValueError(f"expected Harmony {profile['harmony_major']}, got {row['major']}")
        if filename == "Assembly-CSharp.dll":
            name, major = profile["game_runtime_reference"]
            if {"name": name, "major": major} not in row["references"]:
                raise ValueError(f"Assembly-CSharp.dll is from the wrong runtime, expected {name} {major}")
    if len(rows) != len(pins):
        raise ValueError("incomplete PE metadata for pinned DLLs")


def compiler_inputs(items, pins):
    used = set()
    records = {}
    for item in items:
        path = Path(item["FullPath"]).resolve(strict=True)
        name = path.name
        digest = sha256(path)
        # MSBuild tags the implicit .NET Framework facades separately.
        framework = (item.get("FrameworkFile", "").lower() == "true"
                     or item.get("FrameworkReferenceName")
                     or item.get("ResolvedFrom") == "ImplicitlyExpandDesignTimeFacades")
        if name in pins:
            if digest != pins[name]["sha256"]:
                raise ValueError(f"compiler resolved an unpinned {name}: {path}")
            used.add(name)
            path = Path(pins[name]["path"])
        elif forbidden_name(name, ()) or not framework:
            raise ValueError(f"compiler resolved an unpinned DLL: {path}")
        records[str(path)] = digest
    if missing := pins.keys() - used:
        raise ValueError(f"compiler did not use pinned DLLs: {', '.join(sorted(missing))}")
    return records


def forbidden_name(name, pins):
    lower = name.casefold()
    return lower in {p.casefold() for p in pins} or lower in INCOMPATIBLE_DLLS or lower in {
        "assembly-csharp.dll", "extra.dll", "unityengine.dll", "0harmony.dll", "harmonylib.dll",
        "harmonymod.dll", "harmonymod.runtimeil.dll", "rimworld.dll"
    } or lower.startswith(("unityengine.", "assembly-csharp-", "0harmony.", "harmonymod."))


def input_hashes(items, work):
    result = {}
    for item in items:
        path = Path(item["FullPath"]).resolve(strict=True)
        key = f"$BUILD/{path.relative_to(work)}" if path.is_relative_to(work) else str(path)
        result[key] = sha256(path)
    return result


def verify_stage(stage, manifest):
    receipt = stage / "manifest.json"
    if not receipt.is_file() or receipt.is_symlink():
        raise ValueError(f"expected a staging manifest at {receipt}")
    saved = read_json(receipt)
    if saved != manifest:
        changed = sorted(key for key in saved.keys() | manifest.keys() if saved.get(key) != manifest.get(key))
        reason = " (artifact differs with recorded inputs unchanged)" if changed == ["mod_dll"] else ""
        raise ValueError(f"staging manifest differs in {', '.join(changed)}{reason}: {stage}")
    expected = manifest["mod_dll"]
    if {p.name for p in stage.iterdir()} != {"manifest.json", "Assemblies"}:
        raise ValueError(f"unexpected files in staging directory: {stage}")
    assemblies = stage / "Assemblies"
    if assemblies.is_symlink() or {p.name for p in assemblies.iterdir()} != {expected["name"]}:
        raise ValueError(f"unexpected files in {assemblies}")
    dll = assemblies / expected["name"]
    if not dll.is_file() or dll.is_symlink() or sha256(dll) != expected["sha256"]:
        raise ValueError(f"staging artifact changed: {dll}")


def build(args, argv):
    require_version(args.version)
    profile = rwenv.version_profile(GAME_VERSION)
    project = args.project.resolve(strict=True)
    stage = args.stage.absolute()
    if project.suffix.lower() != ".csproj" or not project.is_file():
        raise ValueError("expected an SDK-style .csproj file")
    if stage.is_symlink():
        raise ValueError(f"staging directory is a symlink: {stage}")
    stage = stage.resolve()
    if stage == project.parent or stage in project.parents:
        raise ValueError("staging directory must be separate from the source project")
    if any(part.casefold() == "assemblies" for part in stage.parts):
        raise ValueError("use a staging root outside Assemblies")
    pins = pinned_dlls(args.references.resolve(strict=True), profile)
    dotnet = args.dotnet or rwenv.dotnet()
    dotnet = str(Path(dotnet).expanduser().resolve(strict=True))
    revision = run(["git", "rev-parse", "--verify", "HEAD"], project.parent)
    project_hash = sha256(project)
    env = {
        **os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1",
        "DOTNET_GENERATE_ASPNET_CERTIFICATE": "false", "MSBUILDDISABLENODEREUSE": "1",
    }
    sdk = run([dotnet, "--version"], project.parent, env)
    if not re.fullmatch(r"\d+\.\d+\.\d+[-+.\w]*", sdk) or int(sdk.split(".")[0]) < 8:
        raise ValueError(f"rwbuild requires .NET SDK 8 or later, found {sdk!r}")

    with tempfile.TemporaryDirectory(prefix=".rwbuild-", dir=stage.parent) as temp:
        work = Path(temp)
        env["TMPDIR"] = temp
        (work / "references").mkdir()
        for name, pin in pins.items():
            copy = work / "references" / name
            shutil.copyfile(pin["path"], copy)
            if sha256(copy) != pin["sha256"]:
                raise ValueError(f"DLL changed while taking build snapshot: {name}")
        targets = work / "rwbuild.targets"
        build_targets(targets, work, pins, profile["target_framework"])
        options = {
            "Configuration": "Release",
            "OutDir": work / "bin",
            "OutputPath": work / "bin",
            "BaseIntermediateOutputPath": str(work / "obj") + "/",
            "IntermediateOutputPath": str(work / "obj") + "/",
            "MSBuildProjectExtensionsPath": str(work / "obj") + "/",
            "CustomAfterMicrosoftCommonTargets": targets,
            "Deterministic": "true",
            "DebugType": "none",
            "UseSharedCompilation": "false",
            "NuGetAudit": "false",
            "PathMap": f"{work}=/_/build,{project.parent}=/_/source",
        }
        flags = [f"-p:{key}={msbuild_escape(value)}" for key, value in options.items()]
        command = [dotnet, "msbuild", str(project), "-nologo", "-v:q", "-clp:ErrorsOnly",
                   "-warnAsError:MSB3243,MSB3245,MSB3277", *flags]
        properties = "-getProperty:TargetFramework,TargetFrameworks,OutputType,TargetPath,AssemblyName"
        evaluation = json.loads(run([*command, properties, "-getItem:ProjectReference"], project.parent, env))
        evaluated = evaluation["Properties"]
        framework = profile["target_framework"]
        if evaluated["TargetFramework"] != framework or evaluated["TargetFrameworks"]:
            raise ValueError(f"expected target framework {framework}, got "
                             f"{evaluated['TargetFrameworks'] or evaluated['TargetFramework'] or '(unset)'}")
        name = evaluated["AssemblyName"] + ".dll"
        if evaluated["OutputType"] != "Library" or not DLL_NAME.fullmatch(name) or forbidden_name(name, pins):
            raise ValueError(f"expected a mod library with a distinct assembly name: {name}")
        if evaluation["Items"]["ProjectReference"]:
            raise ValueError("pin referenced mod DLLs instead of building other projects")

        inspect = prepare_probe(dotnet, sdk, work, env)
        verify_profile(inspect(sorted((work / "references").iterdir())), pins, profile)
        result = json.loads(run([*command, "-restore", "-t:Build", properties,
                                 "-getItem:RimKitReferences,RimKitSources,RimKitAnalyzers"],
                                project.parent, env))
        output = work / "bin" / name
        if result["Properties"] != evaluated or Path(evaluated["TargetPath"]) != output:
            raise ValueError("effective project properties or output location changed during build")
        if output.is_symlink() or not output.is_file() or not result["Items"]["RimKitSources"]:
            raise ValueError("build did not produce the expected mod DLL and compiler input record")
        used = compiler_inputs(result["Items"]["RimKitReferences"], pins)
        (actual,) = inspect([output])
        digest = sha256(output)
        if (actual["name"] != evaluated["AssemblyName"] or actual["referenceAssembly"]
                or actual["framework"] != profile["framework_moniker"]
                or digest in used.values()):
            raise ValueError("built DLL has the wrong assembly identity, target framework or contents")
        for name, pin in pins.items():
            if sha256(Path(pin["path"])) != pin["sha256"]:
                raise ValueError(f"DLL changed during build: {name}")
        if sha256(project) != project_hash or revision != run(["git", "rev-parse", "--verify", "HEAD"], project.parent):
            raise ValueError("project file or Git revision changed during build")

        manifest = {
            "schema": 1,
            "game_version": GAME_VERSION,
            "target_framework": framework,
            "git_revision": revision,
            "command": ["rwbuild.py", *argv],
            "cwd": str(Path.cwd()),
            "project": {"path": str(project), "sha256": project_hash},
            "sdk_version": sdk,
            "input_dlls": pins,
            "compiler_references": used,
            "compiler_analyzers": input_hashes(result["Items"]["RimKitAnalyzers"], work),
            "compiler_sources": input_hashes(result["Items"]["RimKitSources"], work),
            "mod_dll": {"name": output.name, "sha256": digest},
        }
        pending = work / "stage"
        assemblies = pending / "Assemblies"
        assemblies.mkdir(parents=True)
        shutil.copyfile(output, assemblies / output.name)
        (pending / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                              encoding="utf-8")
        verify_stage(pending, manifest)
        if getattr(args, "replace_stage", False) and stage.is_dir() and not stage.is_symlink():
            # Mod mode owns MOD/.rimkit/build: replace the previous build, but only a stage.
            if {p.name for p in stage.iterdir()} - {"manifest.json", "Assemblies"}:
                raise ValueError(f"unexpected files in {stage}; remove them and build again")
            shutil.rmtree(stage)
        if not stage.exists() and not stage.is_symlink():
            try:
                pending.rename(stage)
            except OSError:
                if not stage.is_dir():
                    raise
        if stage.is_symlink():
            raise ValueError(f"staging directory is a symlink: {stage}")
        verify_stage(stage, manifest)
    return stage / "manifest.json"


HARMONY_PACKAGE = "brrainz.harmony"


def mod_dlls(profile, spec):
    """DLLs of an active mod: PACKAGE (all its Assemblies) or PACKAGE=File.dll."""
    from rimkit.modprofile import package_id

    package, _, filename = spec.partition("=")
    package = package_id(package)
    if package not in profile.active:
        raise ValueError(f"{package} is not active in {profile.config}")
    mod = profile.resolve(package)
    found = {}
    for folder in mod.folders(GAME_VERSION, profile.active):
        for dll in sorted((folder / "Assemblies").glob("*.dll")):
            if dll.is_file() and (not filename or dll.name.casefold() == filename.casefold()):
                found.setdefault(dll.name, dll)
    if not found:
        raise ValueError(f"{package}: no {filename or 'DLL'} in the 1.6 Assemblies of {mod.path}")
    return found


def generate_lock(args):
    """Write a reference lock from the installed game and the selected profile."""
    from rimkit.modprofile import Profile, mod_assembly

    require_version(args.version)
    profile_constants = rwenv.version_profile(GAME_VERSION)
    env = rwenv.environment()
    config = (args.profile or env.mods_config).expanduser()
    profile = Profile(config)
    if profile.version != GAME_VERSION:
        raise ValueError(f"profile {config} is for RimWorld {profile.version}, expected {GAME_VERSION}")
    dlls = {}
    for name in profile_constants["dlls"]:
        if name == "0Harmony.dll":
            if HARMONY_PACKAGE not in profile.active:
                raise ValueError(f"{HARMONY_PACKAGE} is not active in {config}")
            path = mod_assembly(HARMONY_PACKAGE, name, profile=profile, strict=True)
            if path is None:
                raise ValueError(f"{HARMONY_PACKAGE} is active but ships no 1.6 {name}")
        else:
            path = env.managed_dir / name
            if not path.is_file():
                raise ValueError(f"missing game DLL {path}; set RIMWORLD_GAME or RIMWORLD_STEAMAPPS")
        dlls[name] = path
    for spec in args.mod:
        for name, path in mod_dlls(profile, spec).items():
            if name.casefold() in {key.casefold() for key in dlls}:
                raise ValueError(f"duplicate DLL name in lock: {name} ({path})")
            dlls[name] = path
    output = args.output.expanduser().absolute()
    if not output.parent.is_dir():
        raise ValueError(f"output parent must exist: {output.parent}")

    def location(path):
        path = path.resolve()
        return os.path.relpath(path, output.parent) if args.relative else str(path)

    lock = {
        "game_version": GAME_VERSION,
        "generated_by": "rwbuild.py lock",
        "profile": str(config.resolve()),
        "game": str(env.game),
        "dlls": {name: {"path": location(path), "sha256": sha256(path)}
                 for name, path in sorted(dlls.items(), key=lambda item: item[0].casefold())},
    }
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, prefix=".rwbuild-lock-",
                                     suffix=".json", delete=False) as stream:
        stream.write(json.dumps(lock, indent=2) + "\n")
        pending = Path(stream.name)
    try:
        pinned_dlls(pending, profile_constants)
        os.replace(pending, output)
    finally:
        pending.unlink(missing_ok=True)
    return output


def lock_main(argv):
    parser = argparse.ArgumentParser(
        prog="rimkit lock",
        description="Generate a reference lock (paths and SHA-256) from the installed game DLLs and "
                    "the mods of a ModsConfig.xml profile. Game location comes from RIMWORLD_GAME, "
                    "RIMWORLD_STEAMAPPS or the Steam default; Harmony is found by packageId.",
    )
    parser.add_argument("--profile", type=Path,
                        help="ModsConfig.xml (default: RIMWORLD_MODSCONFIG or the game's own)")
    parser.add_argument("--output", required=True, type=Path, help="lock file to write")
    parser.add_argument("--version", default=GAME_VERSION, help=f"RimWorld version (only {GAME_VERSION})")
    parser.add_argument("--mod", action="append", default=[], metavar="PACKAGE[=File.dll]",
                        help="also pin DLLs of an active mod, e.g. author.extra=Extra.dll")
    parser.add_argument("--relative", action="store_true",
                        help="store DLL paths relative to the lock file")
    args = parser.parse_args(argv)
    try:
        print(generate_lock(args))
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1


def mod_project(mod):
    """The one SDK project under MOD/Source."""
    projects = sorted((mod / "Source").glob("*/*.csproj")) + sorted((mod / "Source").glob("*.csproj"))
    if len(projects) != 1:
        found = ", ".join(str(p.relative_to(mod)) for p in projects) or "none"
        raise ValueError(f"expected one Source/NAME/NAME.csproj in {mod} (found: {found}); "
                         "pass the .csproj with --references and --stage")
    return projects[0]


def install_dll(stage, mod):
    """Copy the built DLL into MOD/1.6/Assemblies, where the game loads it."""
    manifest = read_json(stage / "manifest.json")
    name = manifest["mod_dll"]["name"]
    target = mod / GAME_VERSION / "Assemblies" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".rwbuild-", suffix=".dll",
                                     delete=False) as stream:
        stream.write((stage / "Assemblies" / name).read_bytes())
        pending = Path(stream.name)
    try:
        if sha256(pending) != manifest["mod_dll"]["sha256"]:
            raise ValueError(f"staged DLL changed while installing: {name}")
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)
    return target


def build_mod(args, argv):
    """rimkit build MOD: lock and stage under MOD/.rimkit, DLL into MOD/1.6/Assemblies."""
    mod = args.project.resolve()
    work = mod / ".rimkit"
    work.mkdir(exist_ok=True)
    args.project = mod_project(mod)
    if args.references is None:
        args.references = generate_lock(argparse.Namespace(
            version=args.version, profile=args.profile, output=work / f"references-{GAME_VERSION}.json",
            mod=args.mod, relative=False))
    if args.stage is None:
        args.stage = work / "build"
        args.replace_stage = True
    stage = build(args, argv).parent
    return install_dll(stage, mod)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["lock"]:
        return lock_main(argv[1:])
    parser = argparse.ArgumentParser(
        prog="rimkit build",
        description=__doc__,
        epilog="Usual way: rimkit build MODFOLDER. It finds Source/NAME/NAME.csproj, pins the game and "
               "Harmony DLLs in MODFOLDER/.rimkit/references-1.6.json, builds in MODFOLDER/.rimkit/build "
               "and copies the DLL to MODFOLDER/1.6/Assemblies. "
               "Explicit way: rimkit build PROJECT.csproj --references LOCK --stage DIR "
               '(LOCK from rimkit lock --output LOCK; JSON {"game_version":"1.6","dlls":{"Assembly-CSharp.dll":'
               '{"path":"...","sha256":"..."}, ...}}). The project must have a Git HEAD. '
               "The stage parent must exist. Reusing the same stage requires an identical manifest and DLL.",
    )
    parser.add_argument("project", type=Path, help="mod folder (with About/About.xml) or a .csproj")
    parser.add_argument("--version", default=GAME_VERSION, help=f"RimWorld version (only {GAME_VERSION})")
    parser.add_argument("--references", type=Path, help="pinned DLL lock (mod folder: made for you)")
    parser.add_argument("--stage", type=Path, help="separate staging root (mod folder: MOD/.rimkit/build)")
    parser.add_argument("--profile", type=Path, help="mod folder only: ModsConfig.xml for the lock")
    parser.add_argument("--mod", action="append", default=[], metavar="PACKAGE[=File.dll]",
                        help="mod folder only: also pin DLLs of an active mod")
    parser.add_argument("--dotnet", help="path to a .NET SDK host")
    args = parser.parse_args(argv)
    try:
        if (args.project / "About" / "About.xml").is_file():
            mod = args.project
            dll = build_mod(args, argv)
            print(f"built {dll}")
            print(f"next: rimkit test {mod}")
            return 0
        if args.project.is_dir():
            raise ValueError(f"{args.project} is not a mod folder (no About/About.xml); "
                             "pass the mod folder or a .csproj")
        if args.references is None or args.stage is None:
            raise ValueError("a .csproj needs --references LOCK and --stage DIR; "
                             "simpler: rimkit build MODFOLDER")
        print(build(args, argv))
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
