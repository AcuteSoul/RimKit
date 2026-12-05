"""Filesystem and CLI contracts using a temporary fake RimWorld executable."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree


BIN = Path(__file__).resolve().parents[1] / "bin"
PACKAGE_ID = "local.rimkit.fixture"
DUMMY_DLL = b"fixture assembly bytes"
READY = "Fixture: ready"
SCENARIO = "Door policy"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


def json_file(path, data):
    return write(path, json.dumps(data))


def about(package, version="1.6"):
    return (f"<ModMetaData><name>Fixture</name><author>RimKit</author><description>Fixture</description>"
            f"<packageId>{package}</packageId><supportedVersions><li>{version}</li>"
            "</supportedVersions></ModMetaData>")


class WorkflowFixture(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "source-mod"
        self.about = write(self.source / "About/About.xml", about(PACKAGE_ID))
        self.output = self.root / "loadable"
        self.staging = self.root / "staging"
        self.dll = write(self.staging / "Assemblies/Fixture.dll", DUMMY_DLL)
        self.manifest = json_file(self.staging / "manifest.json", {
            "schema": 1, "game_version": "1.6", "target_framework": "net472",
            "git_revision": "a" * 40, "mod_dll": {"name": self.dll.name, "sha256": sha256(self.dll)},
        })
        self.game = self.root / "steamapps/common/RimWorld"
        self.profile = self.root / "ModsConfig.xml"
        self.env = {**os.environ, "RIMWORLD_STEAMAPPS": str(self.root / "steamapps"),
                    "RIMWORLD_MODSCONFIG": str(self.profile), "XDG_CACHE_HOME": str(self.root / "cache"),
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def tool(self, name, *args, **env):
        return subprocess.run([BIN / name, *map(str, args)], cwd=self.root, text=True,
                              capture_output=True, timeout=20, env={**self.env, **env})

    def stage(self, version="1.6", output=None):
        return self.tool("rwstage.py", self.staging, "--source-mod", self.source,
                         "--output", output or self.output, "--version", version)


class StageTests(WorkflowFixture):
    def assert_rejected(self, message):
        result = self.stage()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f"FAIL {message}", result.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.root.glob(".rwstage-*")))

    def test_packages_assets_preserves_source_and_records_hashes(self):
        assets = {
            "About/About.xml": self.about.read_bytes(),
            "About/Preview.png": b"preview",
            "1.6/Defs/Thing.xml": b"<Defs />",
            "1.6/Patches/Change.xml": b"<Patch />",
            "1.6/Languages/English/Keyed/Texts.xml": b"<LanguageData />",
            "1.6/Textures/Item.png": b"texture",
            "Common/Sounds/bell.ogg": b"audio",
            "Textures/Legacy.png": b"root texture",
        }
        exclusions = [
            "Assemblies/Assembly-CSharp.dll", "1.6/Assemblies/0Harmony.dll",
            "Common/Assemblies/Extra.dll", "1.6/UnityEngine.CoreModule.dll",
            "Source/build/nested/assets.json", "obj/cache.json", "bin/fixture",
            "1.6/.cache/asset", "1.5/Defs/Old.xml", "Common/license.csproj",
        ]
        for relative, content in assets.items():
            write(self.source / relative, content)
        for relative in exclusions:
            write(self.source / relative, b"exclude")
        source_before = {p: p.read_bytes() for p in self.source.rglob("*") if p.is_file()}
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        output_dll = self.output / "1.6/Assemblies/Fixture.dll"
        receipt = self.output / "manifest.json"
        report = json.loads(receipt.read_text())
        self.assertEqual(set(report["output_files"]), set(assets) | {"1.6/Assemblies/Fixture.dll"})
        self.assertEqual(report["packageId"], PACKAGE_ID)
        self.assertEqual(report["game_version"], "1.6")
        self.assertEqual(report["source_mod"]["path"], str(self.source))
        self.assertEqual(report["source_mod"]["sha256"], hashlib.sha256(
            json.dumps(report["source_files"], sort_keys=True).encode()).hexdigest())
        self.assertEqual(report["git_revision"], "a" * 40)
        self.assertEqual(report["staged_dll"], {"path": str(self.dll), "sha256": sha256(self.dll)})
        self.assertEqual(report["loadable_dll"], {"path": "1.6/Assemblies/Fixture.dll",
                                                  "sha256": sha256(output_dll)})
        self.assertEqual(report["build_manifest"], {"path": str(self.manifest), "sha256": sha256(self.manifest)})
        self.assertEqual(output_dll.read_bytes(), DUMMY_DLL)
        for relative, content in assets.items():
            path = self.output / relative
            self.assertEqual(path.read_bytes(), content)
            self.assertEqual(report["source_files"][relative], sha256(path))
            self.assertEqual(report["output_files"][relative], sha256(path))
        for relative in exclusions:
            self.assertFalse((self.output / relative).exists(), relative)
        self.assertEqual({p: p.read_bytes() for p in self.source.rglob("*") if p.is_file()}, source_before)
        before = receipt.read_bytes()
        repeat = self.stage()
        self.assertEqual(repeat.returncode, 0, repeat.stderr)
        self.assertEqual(receipt.read_bytes(), before)

    def test_preserves_custom_load_folders_and_enables_staged_assembly(self):
        existing = "<loadFolders><v1.6><li>Pickle</li></v1.6></loadFolders>"
        config = write(self.source / "LoadFolders.xml", existing)
        feature = write(self.source / "Pickle/Features/sample.feature", "Feature: fixture")
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(config.read_text(), existing)
        self.assertEqual((self.output / "Pickle/Features/sample.feature").read_bytes(), feature.read_bytes())
        entries = ElementTree.parse(self.output / config.name).findall("./v1.6/li")
        self.assertEqual([entry.text for entry in entries], ["Pickle", "1.6"])

    def test_missing_manifest(self):
        self.manifest.unlink()
        self.assert_rejected("expected a build manifest")

    def test_changed_staged_dll(self):
        self.dll.write_bytes(b"changed")
        self.assert_rejected("staging artifact changed")

    def test_unexpected_staged_dll(self):
        write(self.dll.with_name("Extra.dll"), b"extra")
        self.assert_rejected("unexpected files")

    def test_dependency_disguised_as_mod_dll_is_rejected(self):
        manifest = json.loads(self.manifest.read_text())
        manifest["input_dlls"] = {"Extra.dll": {"sha256": sha256(self.dll)}}
        json_file(self.manifest, manifest)
        self.assert_rejected("build manifest names a dependency as the mod DLL")

    def test_missing_supported_version(self):
        self.about.write_text(about(PACKAGE_ID, "1.5"))
        self.assert_rejected("About.xml supportedVersions must include 1.6")

    def test_unsupported_version(self):
        result = self.stage(version="1.7")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "FAIL unsupported RimWorld version: 1.7")
        self.assertFalse(self.output.exists())

    def test_foreign_output_remains_untouched(self):
        self.output.mkdir()
        self.assertEqual(self.stage().returncode, 1)
        self.assertEqual(list(self.output.iterdir()), [])
        marker = write(self.output / "owned-by-someone-else", b"unchanged")
        result = self.stage()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("conflicting output", result.stderr)
        self.assertEqual(list(self.output.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"unchanged")
        self.assertFalse(list(self.root.glob(".rwstage-*")))

    def test_tampered_output_is_not_replaced(self):
        self.assertEqual(self.stage().returncode, 0)
        dll = write(self.output / "1.6/Assemblies/Fixture.dll", b"tampered")
        self.assertEqual(self.stage().returncode, 1)
        self.assertEqual(dll.read_bytes(), b"tampered")

    def test_installed_game_and_source_are_protected(self):
        self.game.mkdir(parents=True)
        for parent in (self.game, self.source):
            with self.subTest(parent=parent):
                result = self.stage(output=parent / "staged")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("protected", result.stderr)
                self.assertFalse((parent / "staged").exists())


class AcceptanceTests(WorkflowFixture):
    def setUp(self):
        super().setUp()
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        for package, folder in (("ludeon.rimworld", "Data/Core"), ("brrainz.harmony", "Mods/Harmony"),
                                ("rimworks.pickle", "Mods/Pickle")):
            write(self.game / folder / "About/About.xml", about(package))
        write(self.profile, "<ModsConfigData><version>1.6.1</version><activeMods>"
              "<li>ludeon.rimworld</li></activeMods></ModsConfigData>")
        self.version = write(self.game / "Version.txt", "1.6.4871 rev598\n")
        write(self.root / "pgrep", "#!/bin/sh\nexit 1\n").chmod(0o700)
        self.env["PATH"] = f"{self.root}:{self.env['PATH']}"
        self.started = self.root / "started"
        self.env["STARTED"] = str(self.started)
        self.binary = write(self.game / "RimWorldLinux", """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys
import time

Path(os.environ["STARTED"]).touch()
mode = os.environ["MODE"]
log = Path(sys.argv[sys.argv.index("-logFile") + 1])
marker = "wrong" if mode == "missing-ready" else "Fixture: ready"
log.write_text(marker + "\\nFixture: map loaded\\n" + "quiet filler\\n" * 1800)
if mode == "error":
    with log.open("a") as stream:
        stream.write("Error: fixture failure\\n")
for arg in sys.argv:
    if arg.startswith("-pickle-report-dir="):
        out = Path(arg.split("=", 1)[1])
        out.mkdir()
        name = "Unrelated" if mode == "wrong-scenario" else "Door policy"
        (out / "summary.json").write_text(json.dumps({
            "exitReason": "passed", "failed": 0, "scenarios": [{"name": name, "outcome": "Passed"}]
        }))
        sys.exit(0)
time.sleep(10)
""")
        self.binary.chmod(0o700)

    def accept(self, expected, *args, mode="startup", ready=READY):
        markers = ("--ready", ready) if ready is not None else ()
        result = self.tool("rwaccept.py", self.output, "--profile", self.profile, "--version", "1.6",
                           "--idle", "1", "--max", "5", *markers, *args, MODE=mode)
        self.assertEqual(result.returncode, {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[expected],
                         (result.stdout, result.stderr))
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], expected)
        return report

    def test_matching_hash_clean_startup_and_rwlog(self):
        report = self.accept("PASS", "--build-manifest", self.manifest)
        self.assertTrue(self.started.exists())
        self.assertTrue(report["mod_dll_hash_match"])
        self.assertEqual(report["build_manifest_hash"], sha256(self.manifest))
        self.assertEqual(report["expected_mod_dll_hash"], sha256(self.dll))
        self.assertEqual(report["mod_dll_in_mod_directory_hash"], sha256(self.dll))
        self.assertTrue(report["load_tested"])
        self.assertFalse(report["runtime_tested"])
        self.assertIsNone(report["map_loaded"])
        log = report["log_evidence"]
        self.assertEqual(log["artifact_path"], report["artifacts"][0])
        self.assertEqual(log["log_hash"], sha256(Path(log["log_path"])))
        self.assertEqual(log["groups"], [])
        self.assertEqual(log["parser_result"]["status"], "clean")
        self.assertTrue(log["parser_result"]["verified"])
        with Path(log["player_log_path"]).open("a") as live_log:
            live_log.write("Late diagnostic\n")
        self.assertNotEqual(log["log_hash"], sha256(Path(log["player_log_path"])))
        self.assertEqual(log["log_hash"], sha256(Path(log["log_path"])))

    def test_mismatch_blocks_before_runtime(self):
        dll = write(self.output / "1.6/Assemblies/Fixture.dll", b"mismatched")
        report = self.accept("BLOCKED", "--build-manifest", self.manifest)
        self.assertFalse(self.started.exists())
        self.assertIsNone(report["rwtest"])
        self.assertFalse(report["mod_dll_hash_match"])
        self.assertEqual(report["mod_dll_in_mod_directory_hash"], sha256(dll))

    def test_invalid_build_manifest_blocks_before_runtime(self):
        invalid = json_file(self.root / "invalid.json", {"schema": 1})
        self.accept("BLOCKED", "--build-manifest", invalid)
        self.assertFalse(self.started.exists())

    def test_ambiguous_mod_dll_blocks_before_runtime(self):
        write(self.output / "Assemblies/Fixture.dll", DUMMY_DLL)
        self.accept("BLOCKED", "--build-manifest", self.manifest)
        self.assertFalse(self.started.exists())

    def test_omitted_manifest_leaves_unknown_provenance(self):
        report = self.accept("PASS")
        self.assertIsNone(report["mod_dll_hash_match"])
        self.assertIsNone(report["mod_dll_in_mod_directory_hash"])
        self.assertIn("build manifest was not supplied; loaded DLL provenance unchecked", report["unknowns"])

    def test_missing_marker_fails_with_clean_log(self):
        report = self.accept("FAIL", mode="missing-ready")
        self.assertTrue(report["error_groups_clear"])
        self.assertFalse(report["load_tested"])
        self.assertIn("readiness marker missing", report["reasons"])

    def test_marker_configuration_is_required(self):
        report = self.accept("FAIL", ready=None)
        self.assertFalse(report["readiness"])

    def test_log_error_groups_retained(self):
        report = self.accept("FAIL", mode="error")
        self.assertFalse(report["error_groups_clear"])
        self.assertEqual(report["log_evidence"]["groups"][0]["head"], "Error: fixture failure")
        self.assertEqual(report["log_evidence"]["parser_result"]["status"], "found")

    def test_clean_log_with_stale_rwtest_hash_cannot_pass(self):
        artifact = self.root / "stale-artifact"
        write(artifact / "Player.log", READY + "\n")
        payload = {"operation": "rwtest.run", "status": "found", "results": [{
            "artifact_path": str(artifact), "log_hash": "0" * 64, "load_tested": True,
            "no_log_errors": True,
        }]}
        rwtest = write(self.root / "stale-rwtest.py", f"print({json.dumps(payload)!r})\n")
        report = self.accept("FAIL", "--rwtest", rwtest)
        self.assertFalse(report["load_tested"])
        self.assertFalse(report["log_evidence"]["parser_result"]["verified"])
        self.assertEqual(report["log_evidence"]["groups"], [])

    def test_passed_named_pickle_and_map_marker(self):
        report = self.accept("PASS", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                             "--map-marker", "Fixture: map loaded")
        self.assertEqual(report["rwtest"]["status"], "found")
        self.assertTrue(report["pickle"]["passed"])
        self.assertTrue(report["runtime_tested"])
        self.assertTrue(report["map_loaded"])
        self.assertFalse(report["save_reload_tested"])

    def test_wrong_pickle_scenario(self):
        report = self.accept("FAIL", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                             mode="wrong-scenario")
        self.assertFalse(report["runtime_tested"])
        self.assertIn("named Pickle scenario did not pass", report["reasons"])

    def test_valid_external_save_reload_report(self):
        path = json_file(self.root / "save-reload.json", {
            "schema": 1, "save_reload_passed": True, "save_name": "rimkit-door-locked", "assertions": [],
        })
        report = self.accept("PASS", "--require-save-reload", "--save-reload-report", path)
        self.assertTrue(report["save_reload_tested"])
        self.assertFalse(report["runtime_tested"])

    def test_explicit_save_reload_requirement_without_path_fails(self):
        report = self.accept("FAIL", "--require-save-reload")
        self.assertFalse(report["save_reload_tested"])
        self.assertIn("save_reload_tested", report["unknowns"])

    def test_missing_or_invalid_save_reload_report(self):
        path = self.root / "save-reload.json"
        for invalid in (None, {"save_reload_passed": True},
                        {"schema": True, "save_reload_passed": True, "save_name": "save", "assertions": []},
                        {"schema": 1, "save_reload_passed": True, "save_name": " ", "assertions": []}):
            with self.subTest(invalid=invalid):
                if invalid is not None:
                    json_file(path, invalid)
                report = self.accept("FAIL", "--save-reload-report", path)
                self.assertFalse(report["save_reload_tested"])
                self.assertIn("save/reload report missing or invalid", report["unknowns"])

    def test_missing_runtime(self):
        self.binary.unlink()
        report = self.accept("BLOCKED")
        self.assertFalse(self.started.exists())
        self.assertIn("RimWorld runtime is missing", report["reasons"])

    def test_runtime_version_mismatch(self):
        self.version.write_text("1.5.4100 rev100\n")
        report = self.accept("BLOCKED")
        self.assertFalse(self.started.exists())
        self.assertIn("does not match required 1.6", report["reasons"][0])

    def test_unsupported_version_rejected_before_output_or_launch(self):
        result = self.tool("rwaccept.py", self.output, "--profile", self.profile, "--version", "1.7",
                           "--output", self.root / "report.json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "FAIL unsupported RimWorld version: 1.7")
        self.assertFalse((self.root / "report.json").exists())
        self.assertFalse(self.started.exists())
