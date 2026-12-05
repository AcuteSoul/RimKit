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


def sdk_for(version):
    variable = "RWBUILD_TEST_DOTNET_10" if version == "1.7" else "RWBUILD_TEST_DOTNET"
    location = os.environ.get(variable) or shutil.which("dotnet") or Path.home() / ".dotnet/dotnet"
    dotnet = Path(location).resolve()
    if not dotnet.is_file():
        raise unittest.SkipTest(f".NET SDK unavailable ({variable})")
    result = subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True, timeout=30)
    minimum = 10 if version == "1.7" else 8
    versions = result.stdout.splitlines()
    if not any(row.partition(".")[0].isdigit() and int(row.partition(".")[0]) >= minimum for row in versions):
        raise unittest.SkipTest(f".NET SDK {minimum}+ unavailable ({variable})")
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


def build_command(project, version, lock, stage, dotnet):
    return [sys.executable, BIN / "rwbuild.py", project, "--version", version,
            "--references", lock, "--stage", stage, "--dotnet", dotnet]


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dotnet = sdk_for("1.6")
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
        self.lock.write_text(json.dumps({"game_version": "1.7", "dlls": self.pins}), encoding="utf-8")
        self.rejected("reference lock game_version must be 1.6")


class Net10BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dotnet = sdk_for("1.7")
        cls.profile = CATALOG["profiles"]["1.7"]
        SCRATCH.mkdir(parents=True, exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=SCRATCH)
        cls.addClassCleanup(scratch.cleanup)
        cls.dlls = compile_stubs(Path(scratch.name) / "refs", cls.dotnet, "net10.0",
                                 cls.profile["dlls"], 3)

    def setUp(self):
        self.folder = temporary(self)
        self.stage = self.folder / "staging"
        self.lock = self.folder / "references.json"
        self.project = fixture_project(self.folder, "net10.0")
        self.pins = write_pins(self.lock, "1.7", self.dlls, self.profile["dlls"])

    def build(self):
        return invoke(build_command(self.project, "1.7", self.lock, self.stage, self.dotnet), self.folder)

    def test_net10_real_build_and_route(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = json.loads((self.stage / "manifest.json").read_bytes())
        self.assertEqual(manifest["target_framework"], "net10.0")
        self.assertEqual(set(manifest["input_dlls"]), {"Assembly-CSharp.dll", "UnityStubs.dll", "Waylith.dll", "0Harmony.dll"})
        self.assertTrue(any(Path(path).name == "System.Runtime.dll" for path in manifest["compiler_references"]))
        self.assertEqual(manifest["mod_dll"]["sha256"], digest(self.stage / "Assemblies/Fixture.dll"))

        result = invoke([sys.executable, BIN / "rwtemplates.py", "harmony-postfix", "--version", "1.7",
                         "--references", self.lock, "--set", "package_id=author.fixture"], self.folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["dependencies"]["harmony_major"], 3)
        self.assertIn('new Harmony("author.fixture")', report["content"])
        self.assertIn("--signature", report["required_checks"][0]["argv"])

    def test_net10_rejects_relabelled_framework_DLLs(self):
        old = compile_stubs(self.folder / "old", self.dotnet, "net472", ["Assembly-CSharp.dll", "0Harmony.dll"], 2)
        for name, message in (("0Harmony.dll", "expected Harmony 3, got 2"),
                              ("Assembly-CSharp.dll", "Assembly-CSharp.dll is from the wrong runtime")):
            with self.subTest(name=name):
                pins = {**self.pins, name: {"path": str(old / name), "sha256": digest(old / name)}}
                self.lock.write_text(json.dumps({"game_version": "1.7", "dlls": pins}), encoding="utf-8")
                result = self.build()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.stage.exists())


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.folder = temporary(self)
        self.steamapps = self.folder / "steamapps"
        game = self.steamapps / "common/RimWorld"
        self.extra = game / "Mods/extra"
        self.packages = {
            "ludeon.rimworld": game / "Data/Core",
            "ludeon.rimworld.anomaly": game / "Data/Anomaly",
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
        self.assertEqual({entry["file"] for entry in CATALOG["templates"].values()}, {
            "comp.cs", "game_component.cs", "harmony_postfix.cs", "stat_part.cs", "mod_settings.cs",
            "def_melee_weapon.xml", "patch_replace.xml", "extra_racegroup.xml",
        })
        for task, entry in CATALOG["templates"].items():
            with self.subTest(task=task):
                option = ("--mods-config", self.config) if "xml" in entry else ("--references", self.lock)
                result = self.route(task, *option)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(Path(report["template"]).name, entry["file"])
                self.assertEqual(report["task"], task)
                self.assertTrue(report["adaptation_checks"])
                self.assertTrue(report["required_checks"])
                if "xml" in entry:
                    self.assertEqual(report["required_checks"][-1]["argv"],
                                     ["rwcheck", "--profile", str(self.config), entry["xml"], "{source}"])
                else:
                    self.assertEqual(report["required_checks"][-1]["argv"][0], "rwbuild.py")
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
            self.write_config(self.packages, version="1.7")
            result = self.route("patch-replace", "--mods-config", self.config)
            self.assertIn("ModsConfig version must be 1.6", result.stderr)
        with self.subTest(case="unsupported ExtraMod version"):
            result = self.route("extra-racegroup", "--mods-config", self.config, version="1.7")
            self.assertIn("no verified template shape", result.stderr)
        self.assertNotEqual(result.returncode, 0)
