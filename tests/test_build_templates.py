"""CLI and on-disk contract checks with independently compiled reference DLLs."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
SCRATCH = ROOT / ".agent-scratch/build-templates"
CATALOG = json.loads((ROOT / "templates/catalog.json").read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def temporary(test):
    SCRATCH.mkdir(parents=True, exist_ok=True)
    folder = tempfile.TemporaryDirectory(dir=SCRATCH)
    test.addCleanup(folder.cleanup)
    return Path(folder.name)


def build_sdk():
    variable = "RWBUILD_TEST_DOTNET"
    location = os.environ.get(variable) or shutil.which("dotnet") or Path.home() / ".dotnet/dotnet"
    dotnet = Path(location).resolve()
    if not dotnet.is_file():
        raise unittest.SkipTest(f".NET SDK unavailable ({variable})")
    result = subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True, timeout=30)
    majors = [row.partition(".")[0] for row in result.stdout.splitlines()]
    if not any(major.isdigit() and int(major) >= 8 for major in majors):
        raise unittest.SkipTest(f".NET SDK 8+ unavailable ({variable})")
    return dotnet


def project_text(framework, extra=""):
    return ('<Project Sdk="Microsoft.NET.Sdk">'
            f'<PropertyGroup><TargetFramework>{framework}</TargetFramework></PropertyGroup>'
            f'{extra}</Project>')


def environment(folder):
    return {
        **os.environ, "PYTHONDONTWRITEBYTECODE": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_CLI_HOME": str(folder), "NUGET_HTTP_CACHE_PATH": str(folder / "nuget-http"),
        "TMPDIR": str(folder),
    }


def invoke(command, folder, env=None):
    return subprocess.run(command, cwd=folder, env=env or environment(folder),
                          capture_output=True, text=True, timeout=150)


def compile_stubs(folder, dotnet, framework, names, harmony_major):
    folder.mkdir()
    project = folder / "Stubs.csproj"
    project.write_text(project_text(framework), encoding="utf-8")
    (folder / "Stub.cs").write_text("""
#if GAME
namespace Verse { public class GameComponent { } }
#else
namespace Stub { public class Placeholder { } }
#endif
""", encoding="utf-8")
    for filename in names:
        stem = Path(filename).stem
        version = f"{harmony_major}.0.0.0" if stem == "0Harmony" else "1.0.0.0"
        result = invoke([dotnet, "build", "-nologo", "-v:q", "-c", "Release",
                         "-p:NuGetAudit=false", "-p:UseSharedCompilation=false",
                         f"-p:AssemblyVersion={version}", f"-p:AssemblyName={stem}",
                         f"-p:DefineConstants={'GAME' if stem == 'Assembly-CSharp' else ''}",
                         f"-p:IntermediateOutputPath=obj/{stem}/", f"-p:OutDir={folder / 'dlls'}/"],
                        folder)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
    return folder / "dlls"


def write_pins(path, version, dll_folder, names):
    dlls = {}
    for name in names:
        dll = dll_folder / name
        dlls[name] = {"path": os.path.relpath(dll, path.parent), "sha256": digest(dll)}
    path.write_text(json.dumps({"game_version": version, "dlls": dlls}), encoding="utf-8")
    return dlls


def fixture_project(folder, framework, extra=""):
    project = folder / "Fixture.csproj"
    project.write_text(project_text(framework, extra), encoding="utf-8")
    (folder / "Mod.cs").write_text("using Verse; public class FixtureMod : GameComponent { }\n",
                                  encoding="utf-8")
    for command in (["git", "init", "-q"],
                    ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-qm", "fixture", "--allow-empty"]):
        result = invoke(command, folder)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
    return project


def fixture_install(folder, dll_source, game_dlls, harmony="workshop"):
    """A Steam-like game layout with mods; DLL bytes come from DLL_SOURCE."""
    steamapps = folder / "steamapps"
    game = steamapps / "common/RimWorld"
    managed = game / "RimWorldLinux_Data/Managed"
    managed.mkdir(parents=True)
    for name in game_dlls:
        shutil.copyfile(dll_source / name, managed / name)
    homes = {"ludeon.rimworld": game / "Data/Core",
             "brrainz.harmony": (steamapps / "workshop/content/294100/123" if harmony == "workshop"
                                 else game / "Mods/Harmony"),
             "author.extra": game / "Mods/extra"}
    for package, mod in homes.items():
        (mod / "About").mkdir(parents=True)
        (mod / "About/About.xml").write_text(
            f"<ModMetaData><packageId>{package}</packageId></ModMetaData>", encoding="utf-8")
    for package, name in (("brrainz.harmony", "0Harmony.dll"), ("author.extra", "Extra.dll")):
        (homes[package] / "1.6/Assemblies").mkdir(parents=True)
        shutil.copyfile(dll_source / name, homes[package] / "1.6/Assemblies" / name)
    config = folder / "ModsConfig.xml"
    config.write_text("<ModsConfigData><version>1.6.4630 rev467</version><activeMods>"
                      + "".join(f"<li>{package}</li>" for package in homes)
                      + "</activeMods></ModsConfigData>", encoding="utf-8")
    return steamapps, config, homes


def lock_command(config, output, *extra):
    return [sys.executable, BIN / "rwbuild.py", "lock", "--profile", config, "--output", output, *extra]


def build_command(project, version, lock, stage, dotnet):
    return [sys.executable, BIN / "rwbuild.py", project, "--version", version,
            "--references", lock, "--stage", stage, "--dotnet", dotnet]


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dotnet = build_sdk()
        cls.profile = CATALOG["profiles"]["1.6"]
        SCRATCH.mkdir(parents=True, exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=SCRATCH)
        cls.addClassCleanup(scratch.cleanup)
        cls.dlls = compile_stubs(Path(scratch.name) / "refs", cls.dotnet, "net472",
                                 [*cls.profile["dlls"], "Extra.dll"], 2)

    def setUp(self):
        self.folder = temporary(self)
        self.stage = self.folder / "staging"
        self.lock = self.folder / "references.json"
        self.project = fixture_project(self.folder, "net472")
        self.pins = write_pins(self.lock, "1.6", self.dlls, self.profile["dlls"])

    def build(self):
        return invoke(build_command(self.project, "1.6", self.lock, self.stage, self.dotnet), self.folder)

    def rejected(self, message):
        result = self.build()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr)
        self.assertFalse(self.stage.exists())

    def test_net472_stage_contains_only_mod_and_repeats_byte_for_byte(self):
        self.pins = write_pins(self.lock, "1.6", self.dlls, [*self.profile["dlls"], "Extra.dll"])
        # Deliberately place dependencies in raw compiler output, including a renamed DLL.
        self.project.write_text(project_text("net472", f"""
<Target Name="FixtureCopyLocalDependencies" AfterTargets="Build">
  <Copy SourceFiles="{self.dlls / '0Harmony.dll'}" DestinationFolder="$(OutDir)" />
  <Copy SourceFiles="{self.dlls / 'Assembly-CSharp.dll'}" DestinationFolder="$(OutDir)" />
  <Copy SourceFiles="{self.dlls / 'Extra.dll'}" DestinationFiles="$(OutDir)renamed.dll" />
</Target>"""), encoding="utf-8")
        first = self.build()
        self.assertEqual(first.returncode, 0, first.stderr)
        receipt_path = self.stage / "manifest.json"
        before = receipt_path.read_bytes()
        manifest = json.loads(before)
        self.assertEqual(manifest["game_version"], "1.6")
        self.assertEqual(manifest["target_framework"], "net472")
        head = invoke(["git", "rev-parse", "HEAD"], self.folder).stdout.strip()
        self.assertEqual(manifest["git_revision"], head)
        self.assertEqual(manifest["command"][0], "rwbuild.py")
        self.assertIn(str(self.lock), manifest["command"])
        self.assertEqual(set(manifest["input_dlls"]), set(self.pins))
        for name, row in manifest["input_dlls"].items():
            self.assertEqual(row["path"], str(self.dlls / name))
            self.assertEqual(row["sha256"], digest(self.dlls / name))
            self.assertEqual(manifest["compiler_references"][row["path"]], row["sha256"])
        self.assertTrue(any(Path(path).name == "mscorlib.dll" for path in manifest["compiler_references"]))
        self.assertEqual({p.name for p in (self.stage / "Assemblies").iterdir()}, {"Fixture.dll"})
        self.assertEqual({p.name for p in self.stage.iterdir()}, {"manifest.json", "Assemblies"})
        dll = self.stage / "Assemblies/Fixture.dll"
        self.assertEqual(dll.read_bytes()[:2], b"MZ")
        self.assertEqual(manifest["mod_dll"], {"name": dll.name, "sha256": digest(dll)})

        second = self.build()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(receipt_path.read_bytes(), before)
        self.assertEqual(digest(dll), manifest["mod_dll"]["sha256"])
        (self.folder / "Mod.cs").write_text("using Verse; public class Changed : GameComponent {}\n",
                                            encoding="utf-8")
        changed = self.build()
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("staging manifest differs in compiler_sources, mod_dll", changed.stderr)
        self.assertEqual(receipt_path.read_bytes(), before)
        self.assertEqual(digest(dll), manifest["mod_dll"]["sha256"])

    def test_build_with_generated_lock(self):
        steamapps, config, _ = fixture_install(self.folder / "install", self.dlls,
                                               [n for n in self.profile["dlls"] if n != "0Harmony.dll"])
        env = {**environment(self.folder), "RIMWORLD_STEAMAPPS": str(steamapps)}
        generated = invoke(lock_command(config, self.lock), self.folder, env)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads((self.stage / "manifest.json").read_text())
        self.assertEqual(Path(manifest["input_dlls"]["0Harmony.dll"]["path"]),
                         (steamapps / "workshop/content/294100/123/1.6/Assemblies/0Harmony.dll").resolve())

    def test_build_mod_folder_pins_builds_and_installs(self):
        steamapps, config, _ = fixture_install(self.folder / "install", self.dlls,
                                               [n for n in self.profile["dlls"] if n != "0Harmony.dll"])
        env = {**environment(self.folder), "RIMWORLD_STEAMAPPS": str(steamapps),
               "RIMWORLD_MODSCONFIG": str(config)}
        mod = self.folder / "MyMod"
        (mod / "About").mkdir(parents=True)
        (mod / "About/About.xml").write_text(
            "<ModMetaData><packageId>me.mymod</packageId></ModMetaData>", encoding="utf-8")
        source = mod / "Source/MyMod"
        source.mkdir(parents=True)
        (source / "MyMod.csproj").write_text(project_text("net472"), encoding="utf-8")
        (source / "Mod.cs").write_text("using Verse; public class A : GameComponent { }\n", encoding="utf-8")
        command = [sys.executable, BIN / "rimkit", "build", mod, "--dotnet", self.dotnet]
        first = invoke(command, self.folder, env)
        self.assertEqual(first.returncode, 0, first.stderr)
        dll = mod / "1.6/Assemblies/MyMod.dll"
        self.assertEqual(dll.read_bytes()[:2], b"MZ")
        self.assertIn(f"next: rimkit test {mod}", first.stdout)
        self.assertTrue((mod / ".rimkit/references-1.6.json").is_file())
        before = digest(dll)
        # A changed source rebuilds over the previous build instead of refusing it.
        (source / "Mod.cs").write_text("using Verse; public class B : GameComponent { }\n", encoding="utf-8")
        second = invoke(command, self.folder, env)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertNotEqual(digest(dll), before)
        self.assertEqual(json.loads((mod / ".rimkit/build/manifest.json").read_text())["mod_dll"]["sha256"],
                         digest(dll))

    def test_wrong_framework(self):
        self.project.write_text(project_text("net48"), encoding="utf-8")
        self.rejected("expected target framework net472, got net48")

    def test_changed_and_missing_dll(self):
        name = "Assembly-CSharp.dll"
        local_dll = self.folder / name
        shutil.copyfile(self.dlls / name, local_dll)
        self.pins[name]["path"] = name
        self.lock.write_text(json.dumps({"game_version": "1.6", "dlls": self.pins}), encoding="utf-8")
        local_dll.write_bytes(local_dll.read_bytes() + b"changed")
        self.rejected("SHA-256 mismatch for Assembly-CSharp.dll")
        local_dll.unlink()
        self.rejected("missing DLL or filename mismatch for Assembly-CSharp.dll")

    def test_resolved_project_reference_must_match_pin(self):
        actual = self.folder / "Assembly-CSharp.dll"
        actual.write_bytes((self.dlls / actual.name).read_bytes() + b"other build")
        self.project.write_text(project_text("net472", f"""
<ItemGroup><Reference Include="Assembly-CSharp"><HintPath>{actual}</HintPath></Reference></ItemGroup>
"""), encoding="utf-8")
        self.rejected("compiler resolved an unpinned Assembly-CSharp.dll")

    def test_exit_zero_without_dll_is_rejected(self):
        self.project.write_text(project_text("net472", """
<Target Name="FixtureDropArtifact" AfterTargets="Build"><Delete Files="$(TargetPath)" /></Target>
"""), encoding="utf-8")
        self.rejected("build did not produce the expected mod DLL")

    def test_wrong_version_lock(self):
        self.lock.write_text(json.dumps({"game_version": "1.5", "dlls": self.pins}), encoding="utf-8")
        self.rejected("reference lock game_version must be 1.6")


class SupportedVersionTests(unittest.TestCase):
    def test_only_1_6_profile_in_catalog(self):
        self.assertEqual(set(CATALOG["profiles"]), {"1.6"})
        profile = CATALOG["profiles"]["1.6"]
        self.assertEqual(profile["target_framework"], "net472")
        self.assertEqual(profile["harmony_major"], 2)
        self.assertEqual(set(profile["dlls"]), {
            "Assembly-CSharp.dll", "0Harmony.dll", "UnityEngine.CoreModule.dll",
            "UnityEngine.IMGUIModule.dll", "UnityEngine.TextRenderingModule.dll",
        })

    def test_all_catalog_templates_explicitly_declare_1_6(self):
        for task, entry in CATALOG["templates"].items():
            with self.subTest(task=task):
                self.assertEqual(entry["versions"], ["1.6"])

    def test_build_explains_the_two_ways(self):
        folder = temporary(self)
        (folder / "X.csproj").write_text(project_text("net472"), encoding="utf-8")
        result = invoke([sys.executable, BIN / "rimkit", "build", folder / "X.csproj"], folder)
        self.assertEqual(result.returncode, 1)
        self.assertIn("simpler: rimkit build MODFOLDER", result.stderr)
        (folder / "Mod/About").mkdir(parents=True)
        (folder / "Mod/About/About.xml").write_text("<ModMetaData/>", encoding="utf-8")
        result = invoke([sys.executable, BIN / "rimkit", "build", folder / "Mod"], folder)
        self.assertEqual(result.returncode, 1)
        self.assertIn("expected one Source/NAME/NAME.csproj", result.stderr)
        result = invoke([sys.executable, BIN / "rimkit", "build", folder], folder)
        self.assertIn("not a mod folder", result.stderr)

    def test_build_rejects_unsupported_version_before_accessing_inputs(self):
        folder = temporary(self)
        stage = folder / "stage"
        result = invoke([sys.executable, BIN / "rwbuild.py", "missing.csproj",
                         "--version", "1.7", "--references", "missing.json", "--stage", stage],
                        folder)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "FAIL unsupported RimWorld version: 1.7")
        self.assertFalse(stage.exists())

    def test_templates_reject_unsupported_version_before_routing(self):
        folder = temporary(self)
        for task in ("harmony-postfix", "extra-racegroup"):
            with self.subTest(task=task):
                result = invoke([sys.executable, BIN / "rwtemplates.py", task, "--version", "1.7"], folder)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr.strip(), "FAIL unsupported RimWorld version: 1.7")


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.folder = temporary(self)
        self.steamapps = self.folder / "steamapps"
        game = self.steamapps / "common/RimWorld"
        self.extra = game / "Mods/extra"
        self.packages = {
            "ludeon.rimworld": game / "Data/Core",
            "ludeon.rimworld.anomaly": game / "Data/Anomaly",
            "ludeon.rimworld.biotech": game / "Data/Biotech",
            "brrainz.harmony": game / "Mods/Harmony",
            "author.extra": self.extra,
        }
        for package, mod in self.packages.items():
            (mod / "About").mkdir(parents=True)
            (mod / "About/About.xml").write_text(
                f"<ModMetaData><packageId>{package}</packageId></ModMetaData>", encoding="utf-8")
        for package, file in (("author.extra", "Extra.dll"), ("brrainz.harmony", "0Harmony.dll")):
            (self.packages[package] / "1.6/Assemblies").mkdir(parents=True)
            (self.packages[package] / "1.6/Assemblies" / file).write_bytes(b"fixture")
        self.config = self.folder / "ModsConfig.xml"
        self.write_config(self.packages)
        self.lock = self.folder / "references.json"
        names = CATALOG["profiles"]["1.6"]["dlls"]
        for name in names:
            (self.folder / name).write_bytes(name.encode())
        write_pins(self.lock, "1.6", self.folder, names)

    def write_config(self, packages, version="1.6"):
        mods = "".join(f"<li>{package}</li>" for package in packages)
        self.config.write_text(f"<ModsConfigData><version>{version}.1234</version>"
                               f"<activeMods>{mods}</activeMods></ModsConfigData>", encoding="utf-8")

    def route(self, task, *options, version="1.6"):
        return invoke([sys.executable, BIN / "rwtemplates.py", task, "--version", version, *options],
                      self.folder, {**environment(self.folder), "RIMWORLD_STEAMAPPS": str(self.steamapps)})

    def test_routes_every_required_template_with_checks(self):
        self.assertEqual({entry["file"] for entry in CATALOG["templates"].values()},
                         {p.name for p in (ROOT / "templates").iterdir() if p.suffix in (".cs", ".xml")})
        for task, entry in CATALOG["templates"].items():
            with self.subTest(task=task):
                option = ("--mods-config", self.config) if "xml" in entry else ("--references", self.lock)
                result = self.route(task, *option)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(Path(report["template"]).name, entry["file"])
                self.assertEqual(report["task"], task)
                self.assertTrue(report["adaptation_checks"])
                if entry.get("xml") == "language":
                    self.assertEqual(report["required_checks"], [])
                    continue
                self.assertTrue(report["required_checks"])
                if "xml" in entry:
                    self.assertEqual(report["required_checks"][-1]["argv"],
                                     ["rimkit", "check", "--profile", str(self.config), entry["xml"], "{source}"])
                else:
                    self.assertEqual(report["required_checks"][-1]["argv"][:2], ["rimkit", "build"])
                    self.assertEqual(set(report["dependencies"]["dlls"]), set(CATALOG["profiles"]["1.6"]["dlls"]))

    def test_adapts_comp_patch_and_extra(self):
        result = self.route("comp.cs", "--references", self.lock, "--set", "prefix=Fixture", "--set", "component=Beacon")
        self.assertEqual(result.returncode, 0, result.stderr)
        content = json.loads(result.stdout)["content"]
        self.assertIn("namespace Fixture", content)
        self.assertIn("class CompBeacon : ThingComp", content)
        self.assertIn('"pulseCounter"', content)

        result = self.route("patch_replace.xml", "--mods-config", self.config, "--set", "market_value=4.25")
        self.assertEqual(result.returncode, 0, result.stderr)
        root = ElementTree.fromstring(json.loads(result.stdout)["content"])
        self.assertEqual(root.findtext("./Operation/value/MarketValue"), "4.25")
        self.assertEqual(root.findall("./Operation")[1].findtext("./value/stackLimit"), "150")

        result = self.route("extra_racegroup.xml", "--mods-config", self.config, "--set", "prefix=Fixture")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertIn("author.extra", report["dependencies"]["mods"])
        self.assertEqual(report["dependencies"]["selected_dlls"]["Extra.dll"], str(self.extra / "1.6/Assemblies/Extra.dll"))
        root = ElementTree.fromstring(report["content"])
        self.assertEqual(root.find("./extra.RaceGroupDef").get("Name"), "Fixture_Base")
        self.assertEqual(root.findall("./extra.RaceGroupDef")[1].get("ParentName"), "Fixture_Base")

    def test_rejects_missing_or_mismatched_dependencies(self):
        with self.subTest(case="no C# lock"):
            result = self.route("comp.cs")
            self.assertIn("requires --references", result.stderr)
        with self.subTest(case="changed C# dependency"):
            (self.folder / "Assembly-CSharp.dll").write_bytes(b"other")
            result = self.route("thing-comp", "--references", self.lock)
            self.assertIn("SHA-256 mismatch", result.stderr)
        with self.subTest(case="inactive ExtraMod"):
            self.write_config(package for package in self.packages if package != "author.extra")
            result = self.route("extra-racegroup", "--mods-config", self.config)
            self.assertIn("inactive required mods: author.extra", result.stderr)
        with self.subTest(case="missing selected ExtraMod assembly"):
            self.write_config(self.packages)
            (self.extra / "1.6/Assemblies/Extra.dll").unlink()
            result = self.route("extra-racegroup", "--mods-config", self.config)
            self.assertIn("expected one selected Extra.dll, found 0", result.stderr)
        with self.subTest(case="wrong game version"):
            self.write_config(self.packages, version="1.5")
            result = self.route("patch-replace", "--mods-config", self.config)
            self.assertIn("ModsConfig version must be 1.6", result.stderr)
            self.assertNotEqual(result.returncode, 0)


class LockTests(unittest.TestCase):
    """rwbuild.py lock writes pins from the installed game and profile; no .NET needed."""

    def setUp(self):
        self.folder = temporary(self)
        self.names = CATALOG["profiles"]["1.6"]["dlls"]
        source = self.folder / "source"
        source.mkdir()
        for name in [*self.names, "Extra.dll"]:
            (source / name).write_bytes(name.encode())
        self.steamapps, self.config, self.homes = fixture_install(
            self.folder, source, [n for n in self.names if n != "0Harmony.dll"])
        self.output = self.folder / "references.json"

    def lock(self, *extra, env=None):
        environ = {key: value for key, value in environment(self.folder).items()
                   if not key.startswith("RIMWORLD_")}
        environ.update({"RIMWORLD_STEAMAPPS": str(self.steamapps), **(env or {})})
        return invoke(lock_command(self.config, self.output, *extra), self.folder, environ)

    def test_generated_lock_pins_game_and_profile_dlls(self):
        result = self.lock("--mod", "author.extra=Extra.dll")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.output))
        lock = json.loads(self.output.read_text())
        self.assertEqual(lock["game_version"], "1.6")
        self.assertEqual(set(lock["dlls"]), {*self.names, "Extra.dll"})
        managed = self.steamapps / "common/RimWorld/RimWorldLinux_Data/Managed"
        expected = {name: managed / name for name in self.names if name != "0Harmony.dll"}
        expected["0Harmony.dll"] = self.homes["brrainz.harmony"] / "1.6/Assemblies/0Harmony.dll"
        expected["Extra.dll"] = self.homes["author.extra"] / "1.6/Assemblies/Extra.dll"
        for name, path in expected.items():
            self.assertEqual(lock["dlls"][name], {"path": str(path.resolve()), "sha256": digest(path)})
        sys.path.insert(0, str(BIN))
        try:
            import rwbuild
        finally:
            sys.path.remove(str(BIN))
        self.assertEqual(set(rwbuild.pinned_dlls(self.output, CATALOG["profiles"]["1.6"])), set(lock["dlls"]))

    def test_direct_game_path_and_relative_lock(self):
        game = self.steamapps / "common/RimWorld"
        local = game / "Mods/Harmony"
        shutil.move(self.homes["brrainz.harmony"], local)
        result = self.lock("--relative", env={"RIMWORLD_GAME": str(game), "RIMWORLD_STEAMAPPS": ""})
        self.assertEqual(result.returncode, 0, result.stderr)
        lock = json.loads(self.output.read_text())
        self.assertEqual(lock["dlls"]["0Harmony.dll"]["path"],
                         os.path.relpath(local / "1.6/Assemblies/0Harmony.dll", self.folder))
        self.assertFalse(any(Path(row["path"]).is_absolute() for row in lock["dlls"].values()))

    def test_inactive_harmony_is_rejected(self):
        self.config.write_text(self.config.read_text().replace("<li>brrainz.harmony</li>", ""),
                               encoding="utf-8")
        result = self.lock()
        self.assertEqual(result.returncode, 1)
        self.assertIn("brrainz.harmony is not active", result.stderr)
        self.assertFalse(self.output.exists())

    def test_missing_game_dll_names_the_variables(self):
        (self.steamapps / "common/RimWorld/RimWorldLinux_Data/Managed/Assembly-CSharp.dll").unlink()
        result = self.lock()
        self.assertEqual(result.returncode, 1)
        self.assertIn("RIMWORLD_GAME", result.stderr)
        self.assertFalse(self.output.exists())

    def test_wrong_profile_version(self):
        self.config.write_text(self.config.read_text().replace("1.6.4630", "1.5.4409"), encoding="utf-8")
        result = self.lock()
        self.assertEqual(result.returncode, 1)
        self.assertIn("expected 1.6", result.stderr)
