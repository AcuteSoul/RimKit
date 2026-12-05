#!/usr/bin/env python3
"""Build a trusted, single-target SDK-style C# library into a separate staging directory."""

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


ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "templates/catalog.json"
DLL_NAME = re.compile(r"[A-Za-z0-9_.-]+\.dll", re.IGNORECASE)

# Read PE metadata without loading or running the assemblies, as rwfind does.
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


def pinned_dlls(lock, version, profiles):
    """Validate an explicit dependency set; resolve paths relative to its lock."""
    data = read_json(lock)
    if data.get("game_version") != version:
        raise ValueError(f"reference lock game_version must be {version}")
    entries = data.get("dlls")
    if not isinstance(entries, dict):
        raise ValueError("reference lock requires a dlls object")
    required = set(profiles[version]["dlls"])
    if missing := required - entries.keys():
        raise ValueError(f"missing DLL pins: {', '.join(sorted(missing))}")
    other = {name.casefold() for profile in profiles.values() for name in profile["dlls"]} - {
        name.casefold() for name in required
    }
    result = {}
    seen = set()
    for name, entry in sorted(entries.items()):
        lower = name.casefold()
        legacy_unity = version == "1.7" and (lower == "unityengine.dll" or lower.startswith("unityengine."))
        if not DLL_NAME.fullmatch(name) or lower in seen | other or legacy_unity:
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
        if profile["target_framework"] == "net472" and framework.startswith(".NETCoreApp,"):
            raise ValueError(f"{filename} targets {framework}, incompatible with the 1.6 profile")
        if filename == "0Harmony.dll":
            if row["major"] != profile["harmony_major"]:
                raise ValueError(f"expected Harmony {profile['harmony_major']}, got {row['major']}")
            if profile["target_framework"] == "net10.0" and framework != profile["framework_moniker"]:
                raise ValueError(f"Harmony 3 for RimWorld 1.7 must target .NET 10, got {framework or '(unset)'}")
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
    return lower in {p.casefold() for p in pins} or lower in {
        "assembly-csharp.dll", "waylith.dll", "extra.dll",
        "unityengine.dll", "unitystubs.dll", "0harmony.dll", "harmonylib.dll",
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


def build(args, argv, profiles):
    profile = profiles[args.version]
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
    pins = pinned_dlls(args.references.resolve(strict=True), args.version, profiles)
    dotnet = args.dotnet or shutil.which("dotnet") or str(Path.home() / ".dotnet/dotnet")
    dotnet = str(Path(dotnet).expanduser().resolve(strict=True))
    revision = run(["git", "rev-parse", "--verify", "HEAD"], project.parent)
    project_hash = sha256(project)
    env = {
        **os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1",
        "DOTNET_GENERATE_ASPNET_CERTIFICATE": "false", "MSBUILDDISABLENODEREUSE": "1",
    }
    sdk = run([dotnet, "--version"], project.parent, env)
    minimum_sdk = 10 if profile["target_framework"] == "net10.0" else 8
    if not re.fullmatch(r"\d+\.\d+\.\d+[-+.\w]*", sdk) or int(sdk.split(".")[0]) < minimum_sdk:
        raise ValueError(f"RimWorld {args.version} requires .NET SDK {minimum_sdk} or later, found {sdk!r}")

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
            "game_version": args.version,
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


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    profiles = read_json(CATALOG)["profiles"]
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog='Reference lock JSON: {"game_version":"1.6","dlls":{"Assembly-CSharp.dll":'
               '{"path":"relative/or/absolute/path/Assembly-CSharp.dll","sha256":"..."}, ...}}. '
               'Use a version-specific lock from a known installation. The project must have a Git HEAD. '
               'The stage parent must exist. Reusing the same stage requires an identical manifest and DLL.',
    )
    parser.add_argument("project", type=Path)
    parser.add_argument("--version", required=True, choices=profiles)
    parser.add_argument("--references", required=True, type=Path, help="path to the pinned DLL lock")
    parser.add_argument("--stage", required=True, type=Path, help="separate staging root")
    parser.add_argument("--dotnet", help="path to a .NET SDK host")
    args = parser.parse_args(argv)
    try:
        print(build(args, argv, profiles))
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
