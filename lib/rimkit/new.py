"""rimkit new: create an empty RimWorld 1.6 mod that already passes `rimkit check mod`.

  rimkit new DIR --package author.mod [--name "Shown name"] [--author NAME] [--csharp]

Creates About/About.xml, LoadFolders.xml, 1.6/Defs, 1.6/Patches, a short AGENTS.md
for the mod and .rimkit/notes.md. With --csharp also 1.6/Assemblies and
Source/NAME/NAME.csproj (net472, a Harmony start-up class). The folder must not
exist or must be empty.
"""

import argparse
from pathlib import Path
import re
import sys
from xml.sax.saxutils import escape

GAME_VERSION = "1.6"
FRAMEWORK = "net472"
HARMONY = "brrainz.harmony"
PACKAGE = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+")

ABOUT = """<?xml version="1.0" encoding="utf-8"?>
<ModMetaData>
  <name>{name}</name>
  <author>{author}</author>
  <packageId>{package}</packageId>
  <supportedVersions>
    <li>{version}</li>
  </supportedVersions>
  <description>{name}. Describe what the mod does.</description>
{dependencies}</ModMetaData>
"""

HARMONY_DEPENDENCY = """  <modDependencies>
    <li>
      <packageId>brrainz.harmony</packageId>
      <displayName>Harmony</displayName>
      <steamWorkshopUrl>steam://url/CommunityFilePage/2009463077</steamWorkshopUrl>
    </li>
  </modDependencies>
  <loadAfter>
    <li>brrainz.harmony</li>
  </loadAfter>
"""

LOAD_FOLDERS = """<?xml version="1.0" encoding="utf-8"?>
<loadFolders>
  <v{version}>
    <li>/</li>
    <li>{version}</li>
  </v{version}>
</loadFolders>
"""

PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <!-- Build from the mod folder: rimkit build MODFOLDER (game and Harmony references are pinned for you).
       The SDK compiles every .cs file in this folder; do not add Compile Include items. -->
  <PropertyGroup>
    <TargetFramework>{framework}</TargetFramework>
    <OutputType>Library</OutputType>
    <AssemblyName>{ident}</AssemblyName>
    <RootNamespace>{ident}</RootNamespace>
    <LangVersion>latest</LangVersion>
    <Nullable>disable</Nullable>
    <GenerateAssemblyInfo>false</GenerateAssemblyInfo>
    <AppendTargetFrameworkToOutputPath>false</AppendTargetFrameworkToOutputPath>
  </PropertyGroup>
</Project>
"""

STARTUP = """using HarmonyLib;
using Verse;

namespace {ident}
{{
    [StaticConstructorOnStartup]
    public static class Startup
    {{
        static Startup()
        {{
            new Harmony("{package}").PatchAll();
        }}
    }}
}}
"""

AGENTS = """# {name} ({package})

RimWorld {version} mod. Shared rules: `$RIMKIT_ROOT/AGENTS.md`.

- XML Defs: `{version}/Defs/`, patches: `{version}/Patches/`.{csharp}
- Check the finished change: `rimkit check` (changed files) or `rimkit check .` (whole mod, C# included).
- Recheck stale notes. Record lasting facts with `rimkit note --source FILE "line fact"`.
"""

CSHARP_LINE = """
- C#: `Source/{ident}/`. `rimkit build .` compiles it and puts the DLL into `{version}/Assemblies/`;
  then `rimkit test .`. For a clean upload folder: `rimkit stage . --output DIR`."""

NOTES = "# Notes for {package}\n\n"

GITIGNORE = "bin/\nobj/\n*.user\n.rimkit/build/\n.rimkit/references-*.json\n"


def identifier(text):
    words = re.findall(r"[A-Za-z0-9]+", text)
    ident = "".join(word[:1].upper() + word[1:] for word in words)
    if not ident:
        raise ValueError(f"cannot make a C# name from {text!r}; pass --name")
    return ("Mod" + ident) if ident[0].isdigit() else ident


def files(package, name, author, csharp):
    ident = identifier(name)
    values = {"package": package, "name": escape(name), "author": escape(author),
              "version": GAME_VERSION, "framework": FRAMEWORK, "ident": ident,
              "dependencies": HARMONY_DEPENDENCY if csharp else ""}
    result = {
        "About/About.xml": ABOUT.format(**values),
        "LoadFolders.xml": LOAD_FOLDERS.format(**values),
        f"{GAME_VERSION}/Defs/.gitkeep": "",
        f"{GAME_VERSION}/Patches/.gitkeep": "",
        "AGENTS.md": AGENTS.format(**{**values, "name": name,
                                      "csharp": CSHARP_LINE.format(**values) if csharp else ""}),
        ".rimkit/notes.md": NOTES.format(**values),
    }
    if csharp:
        result.update({
            f"{GAME_VERSION}/Assemblies/.gitkeep": "",
            f"Source/{ident}/{ident}.csproj": PROJECT.format(**values),
            f"Source/{ident}/Startup.cs": STARTUP.format(**values),
            ".gitignore": GITIGNORE,
        })
    return result


def create(target, package, name=None, author=None, csharp=False):
    target = Path(target)
    if not PACKAGE.fullmatch(package):
        raise ValueError(f"packageId must look like author.modname, got {package!r}")
    if package.casefold() == HARMONY:
        raise ValueError("packageId is Harmony's")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError(f"{target} exists and is not an empty folder")
    name = (name or target.name).strip()
    author = (author or package.split(".")[0]).strip()
    if not name or not author:
        raise ValueError("name and author must not be empty")
    written = []
    for relative, text in files(package, name, author, csharp).items():
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        written.append(relative)
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rimkit new", description=__doc__.strip().splitlines()[0])
    parser.add_argument("dir", type=Path)
    parser.add_argument("--package", required=True, help="packageId, e.g. author.modname")
    parser.add_argument("--name", help="name shown in the mod list (default: folder name)")
    parser.add_argument("--author", help="default: the part of --package before the first dot")
    parser.add_argument("--csharp", action="store_true", help="add a C# project")
    args = parser.parse_args(argv)
    try:
        written = create(args.dir, args.package, args.name, args.author, args.csharp)
    except (OSError, ValueError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    for relative in written:
        print(f"created {args.dir / relative}")
    print(f"Next: rimkit check mod {args.dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
