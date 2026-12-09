"""Filesystem and CLI contracts using a temporary fake RimWorld executable."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree

FAKE_POSIX = unittest.skipIf(os.name == "nt", "fake game and .NET executables here are POSIX scripts")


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
        return subprocess.run([sys.executable, str(BIN / name), *map(str, args)], cwd=self.root, text=True,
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
            "AGENTS.md", "README.md", "references-1.6.json", ".rimkit/notes.md", ".gitignore",
        ]
        for relative, content in assets.items():
            write(self.source / relative, content)
        for relative in exclusions:
            write(self.source / relative, b"exclude")
        source_before = {p: p.read_bytes() for p in self.source.rglob("*") if p.is_file()}
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        output_dll = self.output / "1.6/Assemblies/Fixture.dll"
        receipt = self.root / "loadable.stage.json"
        self.assertFalse((self.output / "manifest.json").exists())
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

    def test_mod_folder_uses_its_own_build(self):
        build = self.source / ".rimkit/build"
        build.parent.mkdir(parents=True)
        self.staging.rename(build)
        write(self.source / "1.6/Defs/Thing.xml", b"<Defs />")
        result = self.tool("rwstage.py", self.source, "--output", self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"next: rimkit release check {self.output}", result.stdout)
        self.assertEqual(sorted(p.relative_to(self.output).as_posix() for p in self.output.rglob("*")
                                if p.is_file()),
                         ["1.6/Assemblies/Fixture.dll", "1.6/Defs/Thing.xml", "About/About.xml"])
        released = self.tool("rimrelease.py", "check", self.output)
        self.assertEqual(released.returncode, 0, released.stdout)

    def test_mod_folder_without_build_names_the_next_step(self):
        result = self.tool("rwstage.py", self.source, "--output", self.output)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"next: rimkit build {self.source}", result.stderr)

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

    def test_packages_one_dll_in_pickle_suite_load_folder(self):
        config = write(self.source / "LoadFolders.xml", "<loadFolders><v1.6><li>Pickle</li></v1.6></loadFolders>")
        write(self.source / "Pickle/Features/sample.feature", "Feature: fixture")
        result = self.tool("rwstage.py", self.staging, "--source-mod", self.source, "--output", self.output,
                           "--version", "1.6", "--pickle-steps")
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(list(self.output.rglob("*.dll")), [self.output / "Pickle/Assemblies/Fixture.dll"])
        self.assertEqual((self.output / config.name).read_bytes(), config.read_bytes())
        manifest = json.loads((self.root / "loadable.stage.json").read_text())
        self.assertEqual(manifest["loadable_dll"]["sha256"], sha256(self.dll))
        self.assertEqual(manifest["loadable_dll"]["path"], "Pickle/Assemblies/Fixture.dll")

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


@FAKE_POSIX
class AcceptanceTests(WorkflowFixture):
    def setUp(self):
        super().setUp()
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        for package, folder in (("ludeon.rimworld", "Data/Core"), ("brrainz.harmony", "Mods/Harmony"),
                                ("rimworks.pickle", "Mods/Pickle"),
                                ("ludeon.rimworld.royalty", "Data/Royalty")):
            write(self.game / folder / "About/About.xml", about(package))
        write(self.profile, "<ModsConfigData><version>1.6.1</version><activeMods>"
              "<li>ludeon.rimworld</li></activeMods></ModsConfigData>")
        self.version = write(self.game / "Version.txt", "1.6.4871 rev598\n")
        write(self.root / "pgrep", "#!/bin/sh\nexit 1\n").chmod(0o700)
        self.env["PATH"] = f"{self.root}{os.pathsep}{self.env['PATH']}"
        self.started = self.root / "started"
        self.env["STARTED"] = str(self.started)
        self.binary = write(self.game / "RimWorldLinux", """#!/usr/bin/env python3
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from xml.etree import ElementTree

Path(os.environ["STARTED"]).touch()
mode = os.environ["MODE"]
log = Path(sys.argv[sys.argv.index("-logFile") + 1])
config = log.parent / "Config/ModsConfig.xml"
tree = ElementTree.parse(config)
known = [item.text for item in tree.findall("./knownExpansions/li")]
if "ludeon.rimworld.royalty" not in known or mode == "profile-mutation":
    ElementTree.SubElement(tree.find("activeMods"), "li").text = "ludeon.rimworld.royalty"
    tree.write(config)
marker = "wrong" if mode == "missing-ready" else "Fixture: ready"
version = "1.5.5000 rev600" if mode == "wrong-version" else "1.6.4871 rev600"
log.write_text(f"RimWorld {version}\\n" + marker + "\\nFixture: map loaded\\n" + "quiet filler\\n" * 1800)
def append(line):
    with log.open("a") as stream:
        stream.write(line + "\\n")

if mode in {"error", "probe-error"}:
    append("Error: fixture failure")
if mode == "cut-log":
    with log.open("a") as stream:
        stream.write("Fixture: cut in the midd")
if mode == "self-exit":
    append("Fixture: closing by itself")
    sys.exit(0)
if mode == "incomplete-log":
    append("Error: incomplete fixture")
    for i in range(90):
        append("  at Fixture()")
for arg in sys.argv:
    if arg.startswith("-pickle-report-dir="):
        out = Path(arg.split("=", 1)[1])
        out.mkdir()
        directory = out.parent
        name = "Unrelated" if mode == "wrong-scenario" else "Door policy"
        scenario = {"name": name, "outcome": "Skipped" if mode == "skipped" else "Passed"}
        scenarios = [scenario, scenario] if mode == "duplicate-scenario" else [scenario]
        (out / "summary.json").write_text(json.dumps({
            "exitReason": "failed" if mode == "not-passed" else "passed",
            "failed": False if mode == "bool-failed" else 0,
            "scenarios": scenarios,
        }))
        identity = {"schema": 1, "process_id": os.getpid(), "run_id": os.environ["RIMKIT_RUN_ID"]}
        if mode.startswith("probe-"):
            mods = [node.text for node in ElementTree.parse(directory / "Config/ModsConfig.xml").findall("./activeMods/li")]
            for index in range(1, 2 if mode == "probe-incomplete" else 3):
                row = {**identity, "sequence": index, "ready": True,
                       "active_mods": [] if mode == "probe-empty-mods" else mods,
                       "map_loaded": mode != "probe-no-map", "game_version": version, "ticks_game": 10 + index,
                       "target": {"def_name": "Door", "field": "stackLimit", "value": 1}}
                if mode == "probe-unknown":
                    del row["target"]["value"]
                if mode == "probe-wrong-version":
                    row["game_version"] = "1.5.5000 rev600"
                if mode == "probe-stale-run":
                    row["run_id"] = "3" * 32
                if mode == "probe-float":
                    row["ticks_game"] = 1.1
                if mode == "probe-no-progress":
                    row["ticks_game"] = 11
                if mode == "probe-duplicate":
                    row["sequence"] = 1
                if mode == "probe-wrong-order":
                    row["active_mods"] = list(reversed(mods))
                append("RIMKIT_PROBE " + ("{}" if mode == "probe-malformed" else json.dumps(row)))
        if mode.startswith("save-"):
            save = directory / "Saves/fixture.rws"
            save.parent.mkdir()
            save.write_text("<savegame><value>42</value></savegame>")
            report = {**identity, "scenario": name, "save_reload_passed": True, "save_name": "fixture",
                      "save_sha256": hashlib.sha256(save.read_bytes()).hexdigest(),
                      "assertions": [{"name": "persisted", "expected": "42", "observed": "42"}]}
            if mode == "save-empty":
                report["assertions"] = []
            if mode == "save-stale":
                report["run_id"] = "4" * 32
            if mode == "save-post-state":
                report["assertions"][0]["observed"] = "41"
            (directory / "save-reload.json").write_text(json.dumps(report))
            if mode == "save-tampered":
                save.write_text("changed bytes")
            if mode == "save-missing-log":
                del report["assertions"]
            append("RIMKIT_SAVE_RELOAD " + json.dumps(report))
        sys.exit(17 if mode == "process-crashed" else 0)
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
        self.assertFalse(list((self.game / "Mods").glob("_rwtest_*")))
        self.assertEqual(sha256(self.profile), report["profile_hash"])
        run = report["rwtest"]["results"][0]
        isolated_path = Path(run["provenance"]["isolated_profile"]["path"])
        self.assertNotEqual(isolated_path, self.profile)
        isolated = ElementTree.parse(isolated_path)
        self.assertNotIn("ludeon.rimworld.royalty", run["load_order"])
        self.assertEqual([node.text for node in isolated.findall("./knownExpansions/li")],
                         ["ludeon.rimworld.royalty"])
        self.assertEqual(report["build_manifest_hash"], sha256(self.manifest))
        self.assertEqual(report["expected_mod_dll_hash"], sha256(self.dll))
        self.assertEqual(report["mod_dll_in_mod_directory_hash"], sha256(self.dll))
        self.assertTrue(report["load_tested"])
        self.assertFalse(report["runtime_tested"])
        self.assertIsNone(report["map_loaded"])
        log = report["log_evidence"]
        self.assertEqual(log["artifact_path"], report["artifacts"][0])
        self.assertEqual(log["log_hash"], sha256(Path(log["log_path"])))
        self.assertEqual(log["log_path"], run["log_path"])
        self.assertEqual(Path(log["log_path"]).name, "Player.snapshot.log")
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
        self.assertIsNone(report["map_loaded"])
        self.assertTrue(report["map_marker_observed"])
        self.assertFalse(report["save_reload_tested"])

    def test_wrong_pickle_scenario(self):
        report = self.accept("FAIL", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                             mode="wrong-scenario")
        self.assertFalse(report["runtime_tested"])
        self.assertIn("named Pickle scenario did not pass", report["reasons"])

    def test_valid_external_save_reload_report(self):
        report = self.accept("PASS", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                             "--require-save-reload", "--save-reload-report", "save-reload.json", mode="save-ok")
        self.assertTrue(report["save_reload_tested"])
        self.assertTrue(report["runtime_tested"])
        save = report["save_reload"]["evidence"]
        self.assertEqual(sha256(Path(save["save_path"])), save["save_sha256"])
        self.assertEqual(sha256(Path(save["path"])), save["sha256"])
        self.assertEqual(save["run_id"], report["run_id"])
        # An independently valid report from this run must fail in a new run.
        replay = self.accept("FAIL", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                             "--save-reload-report", save["path"], mode="save-ok")
        self.assertNotEqual(replay["run_id"], report["run_id"])
        self.assertFalse(replay["save_reload_tested"])

    def test_explicit_save_reload_requirement_without_path_fails(self):
        report = self.accept("FAIL", "--require-save-reload")
        self.assertFalse(report["save_reload_tested"])
        self.assertIn("save_reload_tested", report["unknowns"])
        self.assertFalse(self.started.exists())

    def test_save_reload_rejects_missing_incomplete_and_inconsistent_evidence(self):
        for mode, detail in [("pickle-only", "No such file"), ("save-empty", "missing or invalid"),
                             ("save-stale", "run identity"), ("save-post-state", "assertions"),
                             ("save-tampered", "file is missing or does not match"),
                             ("save-missing-log", "retained run log")]:
            with self.subTest(mode=mode):
                report = self.accept("FAIL", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                                     "--save-reload-report", "save-reload.json", mode=mode)
                self.assertIn(detail, report["save_reload"]["problem"])
                self.assertTrue(report["runtime_tested"])
                self.assertFalse(report["save_reload_tested"])

    def test_pickle_rejects_bad_actual_summary_or_nonzero_process_exit(self):
        for mode in ("bool-failed", "not-passed", "duplicate-scenario", "skipped", "process-crashed"):
            with self.subTest(mode=mode):
                report = self.accept("FAIL", "--pickle-feature", "door", "--pickle-scenario", SCENARIO, mode=mode)
                self.assertFalse(report["runtime_tested"])
                self.assertIsNone(report["pickle"].get("evidence"))
                run = report["rwtest"]["results"][0]
                self.assertTrue(Path(run["artifact_path"], "pickle", "summary.json").exists())

    def test_probe_verifies_ticks_active_mods_and_run_identity(self):
        report = self.accept("PASS", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                             "--probe", mode="probe-valid")
        self.assertTrue(report["game_state_observed"])
        self.assertEqual(report["game_version"], "1.6.4871 rev600")
        self.assertEqual(report["installed_game_version"], "1.6.4871 rev598")
        rows = report["probe"]["observations"]
        self.assertEqual([row["ticks_game"] for row in rows], [11, 12])
        self.assertEqual([row["run_id"] for row in rows], [report["run_id"]] * 2)
        self.assertEqual(rows[1]["active_mods"], report["rwtest"]["results"][0]["load_order"])
        self.assertTrue(report["map_loaded"])
        self.assertEqual(rows[1]["target"]["value"], 1)
        self.assertEqual(report["probe"]["errors"], [])

    def test_probe_reports_unknown_def_value_without_losing_state(self):
        report = self.accept("PASS", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                             "--probe", mode="probe-unknown")
        self.assertIsNone(report["probe"]["observations"][1]["target"]["value"])
        self.assertEqual(len(report["probe"]["unknowns"]), 2)
        self.assertTrue(report["map_loaded"])

    def test_probe_rejects_invalid_actual_observations(self):
        cases = {"malformed": "invalid probe schema", "wrong-version": "game version",
                 "no-map": "loaded map", "incomplete": "incomplete probe", "stale-run": "run identity",
                 "empty-mods": "mod order", "float": "tick", "duplicate": "duplicate",
                 "no-progress": "did not advance", "wrong-order": "mod order", "error": "runtime errors"}
        for mode, detail in cases.items():
            with self.subTest(mode=mode):
                report = self.accept("FAIL", "--pickle-feature", "door", "--pickle-scenario", SCENARIO,
                                     "--probe", mode="probe-" + mode)
                self.assertFalse(report["game_state_observed"])
                self.assertIn(detail, report["probe"]["problem"])
                if mode == "error":
                    self.assertEqual(report["probe"]["errors"][0]["head"], "Error: fixture failure")
                if mode == "no-map":
                    self.assertIs(report["map_loaded"], False)

    def rwtest(self, mode):
        return self.tool("rwtest", self.output, "--profile", self.profile, "--idle", "1", "--max", "5",
                         MODE=mode)

    def test_log_cut_by_our_stop_is_a_note_not_a_failure(self):
        result = self.rwtest("cut-log")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("note: Player.log ends mid-line", result.stdout)
        self.assertIn("OK startup smoke", result.stdout)

    def test_game_closing_by_itself_is_explained(self):
        result = self.rwtest("self-exit")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("FAIL game closed by itself after", result.stdout)
        self.assertIn("(exit code 0)", result.stdout)
        self.assertIn("  Fixture: closing by itself", result.stdout)

    def test_observed_runtime_version_and_incomplete_log_do_not_pass(self):
        mismatch = self.accept("FAIL", mode="wrong-version")
        self.assertEqual(mismatch["game_version"], "1.5.5000 rev600")
        self.assertFalse(mismatch["load_tested"])
        incomplete = self.accept("FAIL", mode="incomplete-log")
        self.assertFalse(incomplete["log_evidence"]["parser_result"]["verified"])
        self.assertTrue(incomplete["log_evidence"]["parser_result"]["incomplete"])

    def test_game_cannot_silently_change_isolated_active_mods(self):
        report = self.accept("FAIL", mode="profile-mutation")
        run = report["rwtest"]["results"][0]
        self.assertIn("game changed the isolated active mod order", report["rwtest"]["warnings"])
        self.assertFalse(report["load_tested"])
        isolated = ElementTree.parse(run["provenance"]["isolated_profile"]["path"])
        self.assertNotIn("ludeon.rimworld.royalty", run["load_order"])
        self.assertIn("ludeon.rimworld.royalty", [node.text for node in isolated.findall("./activeMods/li")])

    def test_existing_process_blocks_and_leaves_test_profile_unmodified(self):
        before = self.profile.read_bytes()
        write(self.root / "pgrep", "#!/bin/sh\nexit 0\n").chmod(0o700)
        report = self.accept("BLOCKED")
        self.assertIn("RimWorld is running", report["reasons"][0])
        self.assertFalse(self.started.exists())
        self.assertEqual(self.profile.read_bytes(), before)
        self.assertFalse(list((self.game / "Mods").glob("_rwtest_*")))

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
