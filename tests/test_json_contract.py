"""Contract checks with temporary profiles, fake game and compiler processes."""

import hashlib
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

STRICT_POSIX = unittest.skipIf(os.name == "nt", "strict layer (rimplan/rimallow/rimapply/rimreceipt) is POSIX-only")
FAKE_POSIX = unittest.skipIf(os.name == "nt", "fake game and .NET executables here are POSIX scripts")


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
LEVELS = {"syntax_valid", "references_valid", "compiled", "load_tested",
          "runtime_tested", "save_reload_tested", "visual_tested"}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class JsonFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = self.root / "steam/common/RimWorld"
        self.mod = self.game / "Mods/Fixture"
        self.config = self.write("profile/ModsConfig.xml", (
            "<ModsConfigData><version>1.6.1</version><activeMods>"
            "<li>ludeon.rimworld</li><li>fixture.mod</li></activeMods></ModsConfigData>"))
        for folder, package in (("Data/Core", "ludeon.rimworld"), ("Mods/Harmony", "brrainz.harmony"),
                                ("Mods/Pickle", "rimworks.pickle"), ("Mods/Fixture", "fixture.mod")):
            self.write(self.game / folder / "About/About.xml",
                       "<ModMetaData><name>Fixture</name><author>Fixture</author>"
                       f"<packageId>{package}</packageId><description>Fixture</description>"
                       "<supportedVersions><li>1.6</li></supportedVersions></ModMetaData>")
        self.write("pgrep", "#!/bin/sh\nexit 1\n", executable=True)
        self.env = {
            **os.environ, "HOME": str(self.root / "home"), "XDG_CACHE_HOME": str(self.root / "cache"),
            "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}", "RIMWORLD_STEAMAPPS": str(self.root / "steam"),
            "RIMWORLD_MODSCONFIG": str(self.config), "RIMWORLD_DECOMP": str(self.root / "decomp"),
            # Tool locations come from variables, so the fixture never depends on HOME.
            "RIMKIT_DOTNET": str(self.root / "home/.dotnet/dotnet"),
            "RIMKIT_ILSPYCMD": str(self.root / "home/.dotnet/tools/ilspycmd"),
        }

    def write(self, name, contents, executable=False):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents if isinstance(contents, bytes) else contents.encode())
        if executable:
            path.chmod(0o700)
        return path

    def tool(self, tool, *args, **env):
        return subprocess.run([sys.executable, str(BIN / tool), *map(str, args)], text=True,
                              capture_output=True, timeout=20,
                              env={key: str(value) for key, value in {**self.env, **env}.items()})

    def report(self, tool, *args, status="found", code=0, **env):
        result = self.tool(tool, *args, **env)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        report = json.loads(result.stdout)
        self.assertEqual(type(report["schema"]), int)
        self.assertEqual(report["schema"], 1)
        self.assertIs(report["ok"], code == 0)
        self.assertEqual(report["status"], status)
        self.assertEqual(report["command_exit_code"], code)
        self.assertTrue(report["operation"])
        self.assertEqual(report["result_count"], len(report["results"]))
        self.assertIs(type(report["truncated"]), bool)
        for key in ("results", "evidence", "warnings", "unknowns"):
            self.assertIsInstance(report[key], list)
        return report

    def assert_levels(self, report, *true):
        levels = report["evidence_levels"]
        self.assertEqual(set(levels), LEVELS)
        self.assertEqual(levels, {level: level in true for level in LEVELS})
        self.assertEqual(set(report["unchecked"]), LEVELS - set(true))

    def fake_compiler(self):
        compiler = self.write("home/.dotnet/dotnet",
                              "#!/bin/sh\nexit \"${FIXTURE_COMPILER_EXIT:-0}\"\n", executable=True)
        managed = self.game / "RimWorldLinux_Data/Managed"
        for name in ("Assembly-CSharp", "UnityEngine.CoreModule", "UnityEngine.IMGUIModule",
                     "UnityEngine.TextRenderingModule"):
            self.write(managed / f"{name}.dll", b"fixture assembly")
        self.write(self.game / "Mods/Harmony/1.6/Assemblies/0Harmony.dll", b"harmony")
        return compiler

    def fake_game(self):
        self.write(self.game / "Version.txt", "1.6.1\n")
        return self.write(self.game / "RimWorldLinux", """#!/usr/bin/env python3
import hashlib, json, os, sys, time
from pathlib import Path
args = sys.argv
mode = os.environ.get("FIXTURE_GAME", "startup")
log = Path(args[args.index("-logFile") + 1])
log.write_text("RimWorld 1.6.1\\nfixture ready\\n" + "clean filler\\n" * 1800)
if mode == "crash":
    sys.exit(17)
if mode == "startup":
    time.sleep(10)
else:
    reports = Path(next(arg.split("=", 1)[1] for arg in args if arg.startswith("-pickle-report-dir=")))
    reports.mkdir()
    name = "Exact scenario" if mode in {"pickle", "save"} else "Different scenario"
    (reports / "summary.json").write_text(json.dumps({
        "exitReason": "passed", "failed": 0, "scenarios": [{"name": name, "outcome": "Passed"}]
    }))
    if mode == "save":
        save = reports.parent / "Saves/receipt.rws"
        save.parent.mkdir()
        save.write_text("<savegame/>")
        observation = json.dumps({
            "schema": 1, "process_id": os.getpid(), "run_id": os.environ["RIMKIT_RUN_ID"],
            "save_reload_passed": True, "scenario": name, "save_name": "receipt",
            "save_sha256": hashlib.sha256(save.read_bytes()).hexdigest(),
            "assertions": [{"name": "persisted", "expected": "42", "observed": "42"}],
        })
        (reports.parent / "save-reload.json").write_text(observation)
        with log.open("a") as stream:
            stream.write("RIMKIT_SAVE_RELOAD " + observation + "\\n")
""", executable=True)


class JsonContractTests(JsonFixture):
    def test_def_field_and_blueprint_keep_inheritance_separate_from_raw_xml(self):
        self.write(self.mod / "Defs/Items.xml", (
            '<Defs><ThingDef Name="P" Abstract="True"><stackLimit>20</stackLimit></ThingDef>'
            '<ThingDef ParentName="P"><defName>A</defName></ThingDef>'
            '<ThingDef ParentName="P"><defName>B</defName><stackLimit>50</stackLimit></ThingDef></Defs>'))
        self.write(self.mod / "Patches/Stack.xml", (
            '<Patch><Operation Class="PatchOperationReplace"><xpath>/Defs/ThingDef[@Name="P"]/stackLimit</xpath>'
            '<value><stackLimit>40</stackLimit></value></Operation></Patch>'))
        value = self.report("rimkit", "find", "-d", "A", "--field", "stackLimit", "--json")["results"][0]
        self.assertEqual((value["value"], value["inherited_from"]), ("40", "P"))
        self.assertEqual(value["related_patches"][0]["operation_type"], "PatchOperationReplace")
        raw = self.report("rimkit", "xpath", "/Defs/ThingDef/stackLimit", "--json")
        self.assertEqual([row["value"] for row in raw["results"]], ["40", "50"])
        for name, kind, expected in (("A", "Add", "40"), ("B", "Replace", "50")):
            result = self.tool("rimkit", "blueprint", name, "--patch", "--field", "stackLimit")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f'Class="PatchOperation{kind}"', result.stdout)
            self.assertIn(f'[defName="{name}"]', result.stdout)
            self.assertIn(f'<stackLimit>{expected}</stackLimit>', result.stdout)

    def test_resource_review_distinguishes_external_keys_and_local_errors(self):
        self.write(self.mod / "Defs/Items.xml", (
            '<Defs><ThingDef><defName>A</defName><label>fixture</label>'
            '<graphicData><texPath>Things/Item</texPath></graphicData></ThingDef></Defs>'))
        self.write(self.mod / "Textures/Things/Item_north.png", b"fixture")
        self.write(self.mod / "Source/Labels.cs", '// "Comment".Translate()\n"GameKey".Translate();')
        for lang, entry in (("English", "Hello {0}"), ("Russian", "Hello {1}")):
            self.write(self.mod / f"Languages/{lang}/Keyed/Main.xml",
                       f"<LanguageData><ModKey>{entry}</ModKey></LanguageData>")
        self.write(self.mod / "Languages/Russian/DefInjected/ThingDef/A.xml",
                   "<LanguageData><A.label>Item</A.label></LanguageData>")
        report = self.report("rimkit", "check", "resources", self.mod, "--json")
        self.assertEqual(sorted(row["kind"] for row in report["results"]), ["external_key", "placeholder_difference"])
        self.write(self.mod / "Languages/English/Keyed/Other.xml",
                   "<LanguageData><ModKey>duplicate</ModKey></LanguageData>")
        report = self.report("rimkit", "check", "resources", self.mod, "--json", "--limit", "1",
                             status="invalid_input", code=1)
        self.assertTrue(report["truncated"])
        self.assertEqual(report["results"][0]["kind"], "duplicate_key")


    @unittest.skipIf(os.name == "nt", "the fixture file name contains ':', not valid on Windows")
    def test_find_results_and_scoped_provenance(self):
        source = self.write("decomp/file:one.cs", "public class Widget {\n\tpublic int Value;\n}\n")
        report = self.report("rwfind", "--json", "Widget")
        origin = report["results"][0]["provenance"]
        self.assertEqual(origin, {
            "operation": "rwfind.type", "source_kind": "decomp", "input_path": str(source),
            "input_sha256": digest(source.read_bytes()), "line": 1,
        })
        member = self.report("rwfind", "--json", "Widget.Value")
        self.assertEqual(member["results"][0]["provenance"]["line"], 2)
        self.assertEqual(member["evidence"], self.report("rwfind", "--json", "Widget.Value")["evidence"])
        source.write_text(source.read_text() + "\n")
        self.assertNotEqual(member["evidence"], self.report("rwfind", "--json", "Widget.Value")["evidence"])
        ctx = self.report("rwfind", "--json", "--context", self.mod)
        profile = ctx["results"][0]["provenance"]["profile"]
        self.assertEqual(profile, {"path": str(self.config), "sha256": digest(self.config.read_bytes()),
                                   "game_version": "1.6"})
        mod_source = self.write(self.mod / "Source/Thing.cs", "public class Widget {}\n")
        scoped = self.report("rwfind", "--json", "--in", self.mod, "-s", "Widget")
        origin = scoped["results"][0]["provenance"]
        self.assertEqual(origin["input_path"], str(mod_source))
        self.assertEqual(origin["profile"], profile)
        self.assertEqual(origin["input_sha256"], digest(mod_source.read_bytes()))
        defs = self.write(self.mod / "Defs/Named.xml",
                          "<Defs><ThingDef Name='FixtureRoot' Abstract='True'/></Defs>")
        lookup = self.report("rwfind", "--json", "--in", self.mod, "-d", "FixtureRoot")
        origin = lookup["results"][0]["provenance"]
        self.assertEqual(origin["input_sha256"], digest(defs.read_bytes()))
        self.assertEqual(origin["profile"], profile)

    def test_find_not_found_suggestions_and_missing_inputs(self):
        source = self.write("decomp/Foo.cs", "public class Greppable {}\n")
        missed = self.report("rwfind", "--json", "Grepp", status="not_found", code=1)
        self.assertEqual(missed["suggestions"], ["Greppable"])
        self.assertEqual(missed["checked_sources"], [str(source.parent)])
        self.assertEqual(missed["query"], "Grepp")
        self.assertTrue(missed["unknowns"])
        self.report("rwfind", "--json", "Missing", status="source_missing", code=1,
                    RIMWORLD_DECOMP=self.root / "missing")
        missing = self.report("rwfind", "--json", "--in", self.root / "absent", "-s", "unknown",
                              status="not_found", code=1)
        self.assertEqual(missing["profile"]["path"], str(self.config))
        self.assertTrue(missing["checked_sources"])
        self.assertEqual(missing["suggestions"], [])
        self.report("rwfind", "--json", "--context", self.mod, status="profile_missing", code=1,
                    RIMWORLD_MODSCONFIG=self.root / "missing-profile.xml")
        self.report("rwfind", "--json", "--signature", status="invalid_input", code=1)

    def test_find_truncated_and_exact_counts(self):
        self.write("decomp/Many.cs", "public class Many {\n" +
                   "".join(f"\tpublic int Member{number};\n" for number in range(91)) + "}\n")
        report = self.report("rwfind", "--json", "Many.Member")
        self.assertTrue(report["truncated"])
        self.assertEqual(report["result_count"], 90)
        self.assertEqual(len(set(report["evidence"])), 90)

    @FAKE_POSIX
    def test_find_dll_and_signature_provenance_and_stale_status(self):
        dll = self.write("Fixture.dll", b"fixture DLL")
        ilspy = self.write("home/.dotnet/tools/ilspycmd",
                           "#!/bin/sh\nif [ \"$2\" = --version ]; then echo 'ilspycmd: 8.2.0'; exit; fi\n"
                           "printf 'public void Run() {}\\n'\n", executable=True)
        found = self.report("rwfind", "--json", "--dll", dll, "Fixture.Type", "Run")
        row = found["results"][0]
        self.assertEqual(row["assembly_sha256"], digest(dll.read_bytes()))
        self.assertEqual(row["provenance"]["assembly_path"], str(dll))
        self.assertEqual(row["provenance"]["assembly_sha256"], row["assembly_sha256"])
        self.assertEqual(row["provenance"]["tool_version"], "8.2.0")
        scratch_bin = self.root / "fixture-kit/bin"
        scratch_bin.mkdir(parents=True)
        shutil.copy2(BIN / "rwfind", scratch_bin / "rwfind")
        shutil.copytree(ROOT / "lib", self.root / "fixture-kit/lib",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("Signatures.csproj", "Program.cs", "IndexProgram.cs"):
            self.write(f"fixture-kit/metadata/{name}", b"fixture helper")
        self.write("home/.dotnet/dotnet", "#!/bin/sh\n"
                   "if [ \"$1\" = build ]; then\n"
                   "    [ \"$8\" = -p:DefaultItemExcludesInProjectFolder=IndexProgram.cs ] || exit 9\n"
                   "    mkdir -p \"$(dirname \"$2\")/bin/Release/net8.0\"\n"
                   "    printf 'fixture PE helper' > \"$(dirname \"$2\")/bin/Release/net8.0/Signatures.dll\"\n"
                   "    exit 0\nfi\n"
                   "if [ \"$4\" = Missing ]; then exit 1; fi\n"
                   "printf 'private System.Void Fixture.Type.Run()\\n'\n", executable=True)
        found = self.report(scratch_bin / "rwfind", "--json", "--signature", dll, "Fixture.Type", "Run")
        row = found["results"][0]
        self.assertEqual(row["provenance"]["source_kind"], "pe_metadata")
        self.assertEqual(row["provenance"]["tool_sha256"], digest(b"fixture PE helper"))
        self.assertEqual(row["provenance"]["input_sha256"], digest(dll.read_bytes()))
        no_match = self.report(scratch_bin / "rwfind", "--json", "--signature", dll, "Fixture.Type", "Missing",
                               status="not_found", code=1)
        self.assertEqual(no_match["provenance"]["assembly_sha256"], row["assembly_sha256"])
        ilspy.write_text("#!/bin/sh\nprintf changed >> \"$6\"\nprintf 'public void Run() {}\\n'\n")
        stale = self.report("rwfind", "--json", "--dll", dll, "Fixture.Type", "Run",
                            status="stale_index", code=1)
        self.assertEqual(stale["evidence"], [])

    @FAKE_POSIX
    def test_rwcheck_finds_harmony_by_package_id_in_workshop(self):
        self.fake_compiler()
        shutil.rmtree(self.game / "Mods/Harmony")
        workshop = self.root / "steam/workshop/content/294100/987654"
        self.write(workshop / "About/About.xml", "<ModMetaData><packageId>brrainz.harmony</packageId></ModMetaData>")
        harmony = self.write(workshop / "1.6/Assemblies/0Harmony.dll", b"workshop harmony")
        source = self.write("Widget.cs", "public class Widget {}\n")
        report = self.report("rwcheck", "--json", "cs", source, status="compiled")
        self.assertIn(str(harmony.resolve()), report["dll_hashes"])
        shutil.rmtree(workshop)
        report = self.report("rwcheck", "--json", "cs", source, status="source_missing", code=1)
        self.assertIn("brrainz.harmony", report["error"])

    @FAKE_POSIX
    def test_rwcheck_compiler_success_and_failures(self):
        compiler = self.fake_compiler()
        source = self.write("Widget.cs", "public class Widget {}\n")
        report = self.report("rwcheck", "--json", "cs", source, status="compiled")
        self.assert_levels(report, "syntax_valid", "references_valid", "compiled")
        self.assertEqual(report["exit_code"], 0)
        origin = report["compiler_evidence"][0]["provenance"]
        self.assertEqual(origin["input_sha256"], digest(source.read_bytes()))
        self.assertEqual(len(report["dll_hashes"]), 5)
        project = self.write("Widget.csproj", "<Project />")
        report = self.report("rwcheck", "csproj", project, "--json", status="compiled")
        self.assert_levels(report, "syntax_valid", "references_valid", "compiled")
        report = self.report("rwcheck", "--json", "cs", source, status="tool_failure", code=1,
                             FIXTURE_COMPILER_EXIT="7")
        self.assertEqual(report["exit_code"], 7)
        self.assert_levels(report)
        compiler.unlink()
        self.report("rwcheck", "--json", "cs", source, status="tool_failure", code=1)
        report = self.report("rwcheck", "--json", "csproj", self.root / "absent.csproj",
                             status="invalid_input", code=1)
        self.assert_levels(report)

    def test_rwcheck_xml_and_unchecked(self):
        defs = self.write(self.mod / "Defs/Thing.xml",
                          "<Defs><ThingDef><defName>Fixture</defName></ThingDef></Defs>\n")
        report = self.report("rwcheck", "--json", "def", defs, status="checked")
        # No game DLL metadata in this fixture: tags are checked against the corpus only.
        self.assert_levels(report, "syntax_valid")
        self.assertEqual(report["schema_source"], "corpus_tags")
        self.assertTrue(any("corpus tag heuristic" in item for item in report["unknowns"]))
        patch_file = self.write("patch.xml", "<Patch><Operation Class='PatchOperationTest'>"
                                "<xpath>/Defs/ThingDef</xpath></Operation></Patch>")
        self.assert_levels(self.report("rwcheck", "--json", "patch", patch_file, status="checked"),
                           "syntax_valid", "references_valid")
        self.assert_levels(self.report("rwcheck", "--json", "mod", self.mod, status="checked"),
                           "syntax_valid")
        patch_file.write_text("<Patch><Operation Class='Unsupported'/></Patch>")
        self.assert_levels(self.report("rwcheck", "--json", "patch", patch_file,
                                       status="unchecked", code=2))
        self.report("rwcheck", "--json", "--profile", self.root / "missing", "def", defs,
                    status="profile_missing", code=1)

    @FAKE_POSIX
    def test_rwtest_distinguishes_startup_pickle_and_failed_setup(self):
        game = self.fake_game()
        args = ("--json", self.mod, "--idle", "1", "--max", "5", "--ready", "fixture ready")
        startup = self.report("rwtest", *args)
        self.assert_levels(startup, "load_tested")
        run = startup["results"][0]
        self.assertTrue(run["process_started"])
        self.assertTrue(run["startup_idle"])
        self.assertTrue(run["readiness_marker"])
        self.assertIsNone(run["map_loaded"])
        self.assertIsNone(run["save_reload_passed"])
        self.assertFalse(run["save_reload_tested"])
        self.assertIsNone(run["artifact_path"])
        self.assertEqual(run["log_hash"], run["provenance"]["input_sha256"])
        self.assertEqual(run["profile_hash"], digest(self.config.read_bytes()))
        self.assertTrue(run["command"])
        args += ("--pickle", "fixture", "--expect", "Exact scenario")
        named = self.report("rwtest", *args, FIXTURE_GAME="pickle")
        self.assert_levels(named, "runtime_tested")
        run = named["results"][0]
        self.assertEqual(run["pickle"]["matched_scenario"], "Exact scenario")
        self.assertEqual(run["process_exit_code"], 0)
        self.assertEqual(run["log_hash"], digest((Path(run["artifact_path"]) / "Player.log").read_bytes()))
        wrong = self.report("rwtest", *args, FIXTURE_GAME="wrong", status="runtime_failed", code=1)
        self.assert_levels(wrong)
        self.assertFalse(wrong["results"][0]["scenario_passed"])
        crash = self.report("rwtest", "--json", self.mod, FIXTURE_GAME="crash", status="runtime_failed", code=1)
        self.assertEqual(crash["results"][0]["process_exit_code"], 17)
        game.unlink()
        self.report("rwtest", "--json", self.mod, status="tool_failure", code=2)
        self.report("rwtest", "--json", self.mod, status="profile_missing", code=2,
                    RIMWORLD_MODSCONFIG=self.root / "missing-profile")
        self.report("rwtest", "--json", self.mod, "--idle", "0", status="invalid_input", code=2)

    def test_rwlog_provenance_and_incomplete_snapshots(self):
        log = self.write("Player.log", "Initialize engine version fixture\nError: fixture\n  at A()\n")
        report = self.report("rwlog", log, "--json")
        self.assert_levels(report)
        group = report["groups"][0]
        self.assertEqual(group["line_range"], [2, 3])
        self.assertEqual(group["provenance"]["line_range"], [2, 3])
        self.assertEqual(report["input_hash"], digest(log.read_bytes()))
        self.assertEqual(report["input_sha256"], report["input_hash"])
        self.assertEqual(report["attribution"], "verified")
        self.assertEqual(group["attribution"], "unverified")
        self.assertIn(group["evidence_id"], report["evidence"])
        self.assertEqual(report["evidence"], self.report("rwlog", log, "--json")["evidence"])
        self.report("rwlog", log, "--show", "G1", "--json")
        self.report("rwlog", log, "--show", "G9", "--json", status="not_found", code=2)
        self.report("rwlog", "--diff", log, log, "--json", status="clean")
        log.write_text("Error: fixture\n  at A()\nError: fixture\n  at B()\n")
        repeat = self.report("rwlog", log, "--show", "G1", "--occurrence", "2", "--json")
        match = self.report("rwlog", log, "--grep", "B()", "--json")["groups"][0]
        self.assertEqual((match["id"], match["line"], match["count"], match["total_count"]), ("G1", 3, 1, 2))
        self.assertEqual(repeat["groups"][0]["evidence"][-1], "  at B()")
        for raw in (b"", bytes((98, 97, 100, 255, 10)), b"Error: unterminated"):
            with self.subTest(raw=raw):
                log.write_bytes(raw)
                report = self.report("rwlog", log, "--json", status="unchecked", code=1)
                self.assertTrue(report["incomplete"])
                self.assertEqual(report["attribution"], "incomplete")
                self.assertTrue(report["unknowns"])

    def test_rwlog_detects_changed_snapshot(self):
        log = self.write("Player.log", "Error: fixture\n")
        with patch.object(sys, "path", [str(ROOT / "lib"), *sys.path]):
            module = runpy.run_path(str(ROOT / "lib/rimkit/log.py"))
        real_fstat = os.fstat
        calls = 0

        def append_after_read(fd):
            nonlocal calls
            calls += 1
            if calls == 2:
                with log.open("ab") as stream:
                    stream.write(b"appended diagnostic\n")
            return real_fstat(fd)

        args = type("Args", (), dict(show=None, diff=None, grep=None, all=False, top=12))()
        with patch.object(os, "fstat", side_effect=append_after_read):
            report = module["log_report"](args, str(log))
        self.assertEqual(report["status"], "unchecked")
        self.assertTrue(report["changed_during_read"])
        self.assertIn("log changed during read", report["unknowns"])
        self.assertEqual(report["groups"][0]["attribution"], "changed_during_read")
        self.assertEqual(report["input_hash"], digest(b"Error: fixture\n"))

    def test_rimtrace_retains_evidence_and_unknowns(self):
        source = self.write(self.mod / "Source/Behavior.cs", "public class TraceThing {}\n")
        trace = self.report("rimtrace.py", "trace", self.mod, "TraceThing",
                            status="unchecked", code=1)
        result = trace["results"][0]
        for field in ("caller", "possible_owner", "exact_api", "proposed_file"):
            self.assertEqual(result[field], {"status": "UNKNOWN", "value": None})
        evidence = result["nearest_example"][0]
        self.assertIn(str(source.parent), trace["checked_sources"])
        self.assertIn(evidence["evidence_id"], trace["evidence"])
        missed = self.report("rimtrace.py", "trace", self.mod, "unrelated",
                             status="not_found", code=1)
        self.assertEqual(missed["scoped"]["status"], "not_found")
        self.assertTrue(missed["unknowns"])

    @STRICT_POSIX
    def test_policy_denial_exit_code_stays_compatible(self):
        policy = self.write("policy.json", '{"allowed_files": ["owned.xml"]}')
        denial = self.tool("rimallow.py", "--policy", policy, "--workspace", self.root,
                           "--path", self.root / "other.xml")
        self.assertEqual(denial.returncode, 1)
        report = json.loads(denial.stdout)
        self.assertFalse(report["ok"])
        self.assertEqual(report["status"], "approval_required")
