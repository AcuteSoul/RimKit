"""Regression tests using a tiny fixture profile and a fake game executable."""

import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

STRICT_POSIX = unittest.skipIf(os.name == "nt", "strict layer (rimplan/rimallow/rimapply/rimreceipt) is POSIX-only")
FAKE_POSIX = unittest.skipIf(os.name == "nt", "fake game and .NET executables here are POSIX scripts")


BIN = Path(__file__).resolve().parents[1] / "bin"


class ToolTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.game = self.root / "steam/common/RimWorld"
        self.game.mkdir(parents=True)
        (self.game / "Version.txt").write_text("1.6.4871 rev598\n")
        self.add_mod("ludeon.rimworld", "Data/Core")
        self.add_mod("brrainz.harmony", "Mods/Harmony")
        self.target = self.add_mod("local.target", "Mods/Target")
        self.dep = self.add_mod("local.dependency", "Mods/Dependency")
        self.add_mod("rimworks.pickle", "Mods/Pickle")
        cfg = self.root / "ModsConfig.xml"
        cfg.write_text("""
<ModsConfigData><version>1.6.4871 rev598</version><activeMods>
  <li>brrainz.harmony</li><li>ludeon.rimworld</li><li>local.target</li>
</activeMods></ModsConfigData>
""")
        pgrep = self.root / "pgrep"
        pgrep.write_text("#!/bin/sh\nexit 1\n")
        pgrep.chmod(0o700)
        self.env = {
            **os.environ, "RIMWORLD_STEAMAPPS": str(self.root / "steam"), "RIMWORLD_MODSCONFIG": str(cfg),
            "XDG_CACHE_HOME": str(self.root / "cache"), "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
        }

    def add_mod(self, pid, relative):
        mod = self.game / relative
        (mod / "About").mkdir(parents=True)
        (mod / "About/About.xml").write_text(f"<ModMetaData><packageId>{pid}</packageId></ModMetaData>")
        return mod

    def tool(self, name, *args, **env):
        return subprocess.run([sys.executable, str(BIN / name), *map(str, args)], env={k: str(v) for k, v in {**self.env, **env}.items()},
                              text=True, capture_output=True, timeout=20)

    def fake_game(self):
        binary = self.game / "RimWorldLinux"
        binary.write_text("""#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
args = sys.argv
log = Path(args[args.index("-logFile") + 1])
log.write_text("RimWorld 1.6.4871 rev600\\nready marker\\n" + "quiet filler\\n" * 1800)
mode = os.environ["FAKE_MODE"]
if mode == "clean-idle":
    time.sleep(15)
elif mode == "rimlogging-error":
    with log.open("a") as f:
        f.write("<color=#B2B2B2>[2026-11-22 09:16:35.659] [ERROR] [Vanilla] </color>Mod did not load any content\\n")
    time.sleep(15)
elif mode == "early-crash":
    sys.exit(17)
elif mode in ("pickle-passed", "pickle-wrong-scenario"):
    out = Path(next(a.split("=", 1)[1] for a in args if a.startswith("-pickle-report-dir=")))
    out.mkdir()
    name = "Door policy" if mode == "pickle-passed" else "Unrelated"
    (out / "summary.json").write_text(json.dumps({
        "exitReason": "passed", "failed": 0, "scenarios": [{"name": name, "outcome": "Passed"}]
    }))
""")
        binary.chmod(0o700)

    def test_profile_lookup_uses_selected_folders(self):
        (self.target / "LoadFolders.xml").write_text("""
<loadFolders><v1.6><li>Base</li><li IfModActive="local.dependency">Extra</li></v1.6></loadFolders>
""")
        for folder, name in (("Base", "Existing"), ("Extra", "Inactive")):
            path = self.target / folder / "Defs"
            path.mkdir(parents=True)
            (path / "Thing.xml").write_text(f"<Defs><ThingDef Name='{name}' Abstract='True'/></Defs>")
        found = self.tool("rwfind", "--in", "local.target", "-d", "Existing")
        self.assertEqual(found.returncode, 0, found.stderr)
        self.assertIn(str(Path("Base/Defs/Thing.xml")), found.stdout)
        missing = self.tool("rwfind", "--in", "local.target", "-d", "Inactive")
        self.assertEqual(missing.returncode, 1, missing.stdout)
        # The flag order agents write first, and a mod folder outside the install.
        local = self.root / "work/LocalMod"
        (local / "About").mkdir(parents=True)
        (local / "About/About.xml").write_text("<ModMetaData><packageId>me.local</packageId></ModMetaData>")
        (local / "1.6/Defs").mkdir(parents=True)
        (local / "1.6/Defs/X.xml").write_text("<Defs><ThingDef><defName>Me_Local</defName></ThingDef></Defs>")
        swapped = self.tool("rwfind", "-d", "Me_Local", "--in", local)
        self.assertEqual(swapped.returncode, 0, swapped.stdout + swapped.stderr)
        self.assertIn("Me_Local", swapped.stdout)
        not_mod = self.tool("rwfind", "--context", self.root / "work")
        self.assertIn("is not a mod folder", not_mod.stderr)
        absent = self.tool("rwfind", "--context", "me.absent")
        self.assertIn("pass its folder", absent.stderr)

    def test_sequence_checks_nested_xpath_and_earlier_add(self):
        defs = self.target / "Defs"
        defs.mkdir()
        (defs / "Thing.xml").write_text("<Defs><ThingDef><defName>Target</defName></ThingDef></Defs>")
        patch = self.root / "Patch.xml"
        patch.write_text("""
<Patch><Operation Class="PatchOperationSequence"><operations>
  <li Class="PatchOperationAdd"><xpath>/Defs/ThingDef[defName='Target']</xpath><value><stackLimit>20</stackLimit></value></li>
  <li Class="PatchOperationReplace"><xpath>/Defs/ThingDef[defName='Target']/stackLimit</xpath><value><stackLimit>30</stackLimit></value></li>
</operations></Operation></Patch>
""")
        good = self.tool("rwcheck", "patch", patch)
        self.assertEqual(good.returncode, 0, good.stdout)
        patch.write_text(patch.read_text().replace("/stackLimit</xpath>", "/missing</xpath>"))
        bad = self.tool("rwcheck", "patch", patch)
        self.assertEqual(bad.returncode, 1, bad.stdout)
        self.assertIn("XPath matches nothing", bad.stdout)

    def patch_history_fixture(self):
        defs = self.target / "Defs"
        defs.mkdir()
        (defs / "Thing.xml").write_text(
            "<Defs><ThingDef><defName>Target</defName><stackLimit>10</stackLimit></ThingDef>"
            "<ThingDef><defName>Other</defName><stackLimit>20</stackLimit></ThingDef></Defs>")
        self.later = self.add_mod("local.later", "Mods/Later")
        cfg = Path(self.env["RIMWORLD_MODSCONFIG"])
        cfg.write_text(cfg.read_text().replace("</activeMods>", "<li>local.later</li></activeMods>"))

    def patch_file(self, mod, klass, xpath, value="", name="Patch"):
        base = mod / "Patches"
        base.mkdir(exist_ok=True)
        path = base / f"{name}.xml"
        path.write_text(f'<Patch><Operation Class="{klass}"><xpath>{xpath}</xpath>'
                        f'{value}</Operation></Patch>')
        return path

    def replacement(self, mod, xpath, value, name="Patch"):
        return self.patch_file(mod, "PatchOperationReplace", xpath,
                               f"<value><stackLimit>{value}</stackLimit></value>", name)

    def history(self, candidate, *args, exitcode=0):
        result = self.tool("rwcheck", "patch", candidate, "--json", "--history", *args)
        self.assertEqual(result.returncode, exitcode, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_xml_history_tracks_live_nodes_across_mods_and_selectors(self):
        self.patch_history_fixture()
        first = self.replacement(self.target, "/Defs/ThingDef[defName='Target']/stackLimit", 20)
        later = self.replacement(self.later, '/Defs/ThingDef[defName="Target"]/stackLimit', 30)
        candidate = self.replacement(self.root, "/Defs/ThingDef[stackLimit=30]/stackLimit", 999)
        report = self.history(candidate, "--package", "local.candidate", "--expect-matches", 1)
        history = report["patch_history"]
        self.assertEqual([row["source_file"] for row in history], list(map(str, (first, later, candidate))))
        self.assertEqual([row["load_order"] for row in history], [3, 4, 5])
        self.assertEqual([row["source_line"] for row in history], [1, 1, 1])
        self.assertEqual([row["actual_matches"] for row in history], [1, 1, 1])
        self.assertEqual(history[-1]["expected_matches"], {"exact": 1})
        values = [row["selected_nodes"][0] for row in history]
        self.assertEqual([v["before"]["xml"] for v in values],
                         [f"<stackLimit>{n}</stackLimit>" for n in (10, 20, 30)])
        self.assertEqual([v["after"]["xml"] for v in values],
                         [f"<stackLimit>{n}</stackLimit>" for n in (20, 30, 999)])
        node_id = values[0]["id"]
        self.assertEqual({v["id"] for v in values}, {node_id})
        self.assertEqual(report["last_values"][node_id]["value"]["xml"], "<stackLimit>999</stackLimit>")
        pairs = {(spot["kind"], *spot["operations"]) for spot in report["hotspots"]}
        self.assertIn(("overwrite", history[0]["evidence_id"], history[1]["evidence_id"]), pairs)
        self.assertIn(("overwrite", history[1]["evidence_id"], history[2]["evidence_id"]), pairs)
        self.assertEqual(report, self.history(candidate, "--package", "local.candidate", "--expect-matches", 1))
        limited = self.history(candidate, "--history-limit", 1, "--package", "local.candidate")
        self.assertTrue(limited["truncated"])
        self.assertEqual(limited["history_truncation"]["patch_history"]["found"], 3)
        self.assertEqual(limited["history_truncation"]["patch_history"]["returned"], 1)
        self.assertEqual(limited["patch_history"][0]["evidence_id"], history[0]["evidence_id"])
        mismatch = self.history(candidate, "--expect-matches", 2, exitcode=1)
        self.assertEqual(mismatch["patch_history"][-1]["actual_matches"], 1)
        self.assertEqual(mismatch["patch_history"][-1]["selected_nodes"][0]["after"]["xml"], "<stackLimit>30</stackLimit>")
        self.assertIn("expected 2, found 1", mismatch["error"])

    def test_xml_history_separates_same_result_reversion_and_disjoint_xpath(self):
        self.patch_history_fixture()
        path = "/Defs/ThingDef[defName='Target']/stackLimit"
        self.replacement(self.target, path, 20)
        candidate = self.replacement(self.later, path, 20)
        report = self.history(candidate)
        self.assertEqual([spot["kind"] for spot in report["hotspots"]], ["same_result"])
        self.assertIs(report["patch_history"][1]["changed"], False)
        self.replacement(self.later, path, 10)
        report = self.history(candidate)
        self.assertEqual([spot["kind"] for spot in report["hotspots"]], ["conflicting_result"])
        self.assertEqual(report["hotspots"][0]["operations"],
                         [row["evidence_id"] for row in report["patch_history"]])
        self.replacement(self.later, "/Defs/ThingDef[stackLimit][1]/stackLimit", 30)
        self.patch_file(self.target, "PatchOperationRemove", "/Defs/ThingDef[stackLimit][1]/stackLimit")
        report = self.history(candidate)
        self.assertEqual([spot["kind"] for spot in report["hotspots"]], ["different_target"])
        self.assertEqual(report["patch_history"][0]["selected_nodes"][0]["after"]["xml"], "")
        self.assertEqual(report["patch_history"][1]["selected_nodes"][0]["path"], "/Defs/ThingDef[2]/stackLimit")

    def test_xml_history_order_insert_and_unchecked_prefix(self):
        self.patch_history_fixture()
        first = self.patch_file(self.target, "PatchOperationInsert",
                                "/Defs/ThingDef[1]/stackLimit",
                                "<value><customMarker>probe</customMarker></value>")
        later = self.replacement(self.later, "/Defs/ThingDef[customMarker]/stackLimit", 30)
        report = self.history(later)
        selected = report["patch_history"][0]["selected_nodes"][0]
        self.assertEqual(selected["before"]["xml"], "<stackLimit>10</stackLimit>")
        self.assertEqual(selected["after"]["xml"], "<customMarker>probe</customMarker><stackLimit>10</stackLimit>")
        self.assertTrue(selected["changed"])
        self.assertEqual(report["patch_history"][1]["selected_nodes"][0]["id"], selected["id"])
        cfg = Path(self.env["RIMWORLD_MODSCONFIG"])
        original = cfg.read_text()
        cfg.write_text(original.replace("<li>local.target</li>", "<li>local.later</li>", 1)
                       .replace("<li>local.later</li></activeMods>", "<li>local.target</li></activeMods>"))
        report = self.history(first, exitcode=2)
        self.assertEqual([row["status"] for row in report["patch_history"]], ["failed", "checked"])
        cfg.write_text(original)
        self.patch_file(self.target, "SpecialOperation", "/Defs/ThingDef[customMarker]/stackLimit")
        report = self.history(later, exitcode=2)
        self.assertEqual(report["status"], "unchecked")
        self.assertEqual(report["unchecked_operations"][0]["operation_type"], "SpecialOperation")
        self.assertEqual(report["hotspots"][0]["kind"], "unchecked")
        self.assertEqual(report["patch_history"][1]["actual_matches"], 0)

    def test_rwtest_keeps_inactive_extra(self):
        result = self.tool("rwtest", self.target, "--dry", "--with", "local.dependency")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("'local.dependency'", result.stdout)

    @FAKE_POSIX
    def test_clean_log_cannot_hide_early_process_failure(self):
        self.fake_game()
        result = self.tool("rwtest", self.target, FAKE_MODE="early-crash")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("code 17", result.stdout)
        self.assertIn("0 error groups", result.stdout)

    @FAKE_POSIX
    def test_startup_requires_configured_marker(self):
        self.fake_game()
        args = ("rwtest", self.target, "--idle", 1, "--max", 5, "--ready")
        result = self.tool(*args, "ready marker", FAKE_MODE="clean-idle")
        self.assertEqual(result.returncode, 0, result.stdout)
        result = self.tool(*args, "other marker", FAKE_MODE="clean-idle")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("missing readiness marker", result.stdout)

    @FAKE_POSIX
    def test_rimlogging_error_rejects_stable_startup_log(self):
        self.fake_game()
        result = self.tool("rwtest", self.target, "--idle", 1, "--max", 5, FAKE_MODE="rimlogging-error")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("Mod did not load any content", result.stdout)

    @FAKE_POSIX
    def test_pickle_requires_the_named_passing_scenario(self):
        self.fake_game()
        args = ("rwtest", self.target, "--pickle", "door", "--expect", "Door policy")
        result = self.tool(*args, FAKE_MODE="pickle-passed")
        self.assertEqual(result.returncode, 0, result.stdout)
        for mode in ("pickle-wrong-scenario", "pickle-no-report"):
            result = self.tool(*args, FAKE_MODE=mode)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("FAIL Pickle", result.stdout)

    @FAKE_POSIX
    def test_rwtest_json_reports_startup_without_runtime_claim(self):
        self.fake_game()
        result = self.tool("rwtest", self.target, "--json", "--idle", 1,
                           "--max", 5, FAKE_MODE="clean-idle")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwtest.run")
        self.assertEqual(report["status"], "found")
        run = report["results"][0]
        self.assertTrue(run["process_started"])
        self.assertTrue(run["startup_idle"])
        self.assertTrue(run["load_tested"])
        self.assertFalse(run["runtime_tested"])
        self.assertIsNone(run["save_reload_passed"])
        snapshot = self.tool("rwlog", "--last-test", "--json")
        self.assertEqual(snapshot.returncode, 0, snapshot.stderr)
        self.assertIn(run["log_hash"], snapshot.stdout)

    def test_rwtest_json_missing_profile_is_classified(self):
        result = self.tool("rwtest", self.target, "--json", "--dry",
                           RIMWORLD_MODSCONFIG=self.root / "missing.xml")
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "profile_missing")

    def test_rwtest_json_malformed_profile_is_classified(self):
        config = self.root / "malformed.xml"
        config.write_text("<ModsConfigData>")
        result = self.tool("rwtest", self.target, "--json", "--dry",
                           RIMWORLD_MODSCONFIG=config)
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "profile_missing")

    def test_rwtest_json_malformed_loadfolders_is_tool_failure(self):
        (self.target / "LoadFolders.xml").write_text("<loadFolders>")
        result = self.tool("rwtest", self.target, "--json", "--dry")
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "tool_failure")

    def test_rwlog_json_uses_versioned_envelope(self):
        log = self.root / "Player.log"
        log.write_text("Initialize engine version 1\nError: fixture failure\n")
        result = self.tool("rwlog", log, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = __import__("json").loads(result.stdout)
        self.assertEqual(report["schema"], 1)
        self.assertEqual(report["operation"], "rwlog.summary")
        self.assertEqual(report["status"], "found")
        self.assertEqual(report["result_count"], 1)
        self.assertEqual(report["groups"], report["results"])
        self.assertEqual(report["results"][0]["attribution"], "unverified")
        self.assertTrue(report["input_sha256"])

    def test_rwcheck_json_input_error_uses_envelope(self):
        result = self.tool("rwcheck", "--json", "cs", self.root / "missing.cs")
        self.assertEqual(result.returncode, 1)
        report = __import__("json").loads(result.stdout)
        self.assertEqual(report["schema"], 1)
        self.assertEqual(report["operation"], "rwcheck.cs")
        self.assertEqual(report["status"], "invalid_input")
        self.assertFalse(report["ok"])

    def test_rwlog_json_marks_capped_evidence_incomplete(self):
        log = self.root / "Player.log"
        log.write_text("Error: fixture failure\n" + "at Fixture.Method()\n" * 100)
        result = self.tool("rwlog", log, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = __import__("json").loads(result.stdout)
        self.assertTrue(report["incomplete"])
        self.assertTrue(report["results"][0]["incomplete"])
        self.assertFalse(report["changed_during_read"])

    def test_rwlog_json_does_not_mark_complete_eighty_line_event(self):
        log = self.root / "Player.log"
        log.write_text("Error: fixture failure\n" + "at Fixture.Method()\n" * 79 + "\n")
        result = self.tool("rwlog", log, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = __import__("json").loads(result.stdout)
        self.assertFalse(report["incomplete"])
        self.assertFalse(report["results"][0]["incomplete"])

    def test_rwfind_json_type_lookup_and_source_provenance(self):
        source = self.root / "decomp"
        source.mkdir()
        (source / "Thing.cs").write_text(
            "namespace Fixture;\n"
            "public class FixtureThing {\n"
            "\tpublic int Value;\n"
            "}\n")
        result = self.tool("rwfind", "--json", "FixtureThing",
                           RIMWORLD_DECOMP=source)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwfind.type")
        self.assertEqual(report["status"], "found")
        self.assertEqual(report["result_count"], 1)
        self.assertEqual(report["results"][0]["type"], "FixtureThing")
        self.assertEqual(report["results"][0]["source_kind"], "decomp")
        self.assertTrue(report["results"][0]["evidence_id"])

    def test_rwfind_json_suggestions_and_source_missing(self):
        source = self.root / "decomp"
        source.mkdir()
        (source / "Thing.cs").write_text(
            "public class FixtureThing {\n"
            "}\npublic class FixtureThingComp {\n}\n")
        missing = self.tool("rwfind", "--json", "Fixture",
                            RIMWORLD_DECOMP=source)
        self.assertEqual(missing.returncode, 1)
        report = json.loads(missing.stdout)
        self.assertEqual(report["status"], "not_found")
        self.assertIn("FixtureThing", report["suggestions"])

        no_source = self.tool("rwfind", "--json", "FixtureThing",
                              RIMWORLD_DECOMP=self.root / "absent")
        self.assertEqual(no_source.returncode, 1)
        self.assertEqual(json.loads(no_source.stdout)["status"], "source_missing")

    def test_rwfind_json_member_lookup_reports_truncation(self):
        source = self.root / "decomp"
        source.mkdir()
        members = "\n".join(f"\tpublic int Value{i};" for i in range(95))
        (source / "Many.cs").write_text(f"public class Many {{\n{members}\n}}\n")
        result = self.tool("rwfind", "--json", "Many.Value",
                           RIMWORLD_DECOMP=source)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwfind.member")
        self.assertTrue(report["truncated"])
        self.assertEqual(report["result_count"], 90)

        exact = self.root / "decomp-exact"
        exact.mkdir()
        members = "\n".join(f"\tpublic int Value{i};" for i in range(90))
        (exact / "Exact.cs").write_text(f"public class Exact {{\n{members}\n}}\n")
        result = self.tool("rwfind", "--json", "Exact.Value",
                           RIMWORLD_DECOMP=exact)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["truncated"])

    def activate(self, *packages):
        (self.root / "ModsConfig.xml").write_text(
            "<ModsConfigData><version>1.6.4871 rev598</version><activeMods>"
            + "".join(f"<li>{pid}</li>" for pid in
                      ("brrainz.harmony", "ludeon.rimworld", "local.target", *packages))
            + "</activeMods></ModsConfigData>")

    def add_source_package(self, pid, relative, type_name):
        mod = self.add_mod(pid, relative)
        (mod / "1.6/Source").mkdir(parents=True)
        (mod / "1.6/Source" / f"{type_name}.cs").write_text(f"public class {type_name} {{\n}}\n")
        (mod / "1.6/Defs").mkdir(parents=True)
        (mod / "1.6/Defs/Defs.xml").write_text(
            f"<Defs><ThingDef><defName>{type_name}Def</defName></ThingDef></Defs>")
        return mod

    def test_rwfind_json_labels_source_package_provenance(self):
        # A configured source package is found by packageId in the active
        # profile, here installed from the Workshop.
        self.env["RIMKIT_SOURCE_PACKAGES"] = "author.extra"
        workshop = self.root / "steam/workshop/content/294100"
        workshop.mkdir(parents=True)
        self.game, game = workshop, self.game
        try:
            self.add_source_package("author.extra", "2009463077", "ExtraOnly")
        finally:
            self.game = game
        self.activate("author.extra")
        result = self.tool("rwfind", "--json", "ExtraOnly",
                           RIMWORLD_DECOMP=self.root / "absent")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "found")
        self.assertEqual(report["results"][0]["source_kind"], "package_source")
        self.assertEqual(report["results"][0]["package"], "author.extra")
        self.assertEqual(report["source_packages"], ["author.extra"])
        found = self.tool("rwfind", "--json", "-d", "ExtraOnlyDef")
        self.assertEqual(json.loads(found.stdout)["status"], "found", found.stdout)

        # Inactive default packages are not searched.
        self.activate()
        result = self.tool("rwfind", "--json", "ExtraOnly", RIMWORLD_DECOMP=self.root / "absent")
        self.assertEqual(json.loads(result.stdout)["status"], "source_missing")
        # --with-source uses an inactive package too, with a warning.
        result = self.tool("rwfind", "--json", "--with-source", "author.extra", "ExtraOnly",
                           RIMWORLD_DECOMP=self.root / "absent")
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "found")
        self.assertTrue(any("not active" in w for w in report["warnings"]))

    def test_rwfind_source_packages_are_configurable(self):
        self.add_source_package("other.framework", "Mods/Other", "OtherOnly")
        self.activate("other.framework")
        absent = self.root / "absent"
        default = self.tool("rwfind", "--json", "OtherOnly", RIMWORLD_DECOMP=absent)
        self.assertEqual(json.loads(default.stdout)["status"], "source_missing")
        explicit = self.tool("rwfind", "--json", "--with-source", "other.framework", "OtherOnly",
                             RIMWORLD_DECOMP=absent)
        self.assertEqual(json.loads(explicit.stdout)["results"][0]["package"], "other.framework")
        configured = self.tool("rwfind", "--json", "OtherOnly", RIMWORLD_DECOMP=absent,
                               RIMKIT_SOURCE_PACKAGES="other.framework")
        self.assertEqual(json.loads(configured.stdout)["status"], "found")
        missing = self.tool("rwfind", "--json", "--with-source", "not.installed", "OtherOnly",
                            RIMWORLD_DECOMP=absent)
        self.assertTrue(any("not installed" in w for w in json.loads(missing.stdout)["warnings"]))
        bad = self.tool("rwfind", "--json", "--with-source")
        self.assertEqual(json.loads(bad.stdout)["status"], "invalid_input")

    def test_rwcheck_cs_resolves_source_package_assemblies(self):
        source = self.root / "Probe.cs"
        source.write_text("public class Probe {}\n")
        missing = self.tool("rwcheck", "--json", "cs", source, "--with-source", "not.installed")
        report = json.loads(missing.stdout)
        self.assertEqual(report["status"], "source_missing")
        self.assertIn("not.installed is not installed", report["warnings"][0])
        mod = self.add_source_package("author.extra", "Mods/Extra-Fork", "ExtraOnly")
        self.activate("author.extra")
        empty = json.loads(self.tool("rwcheck", "--json", "cs", source, "--with-source", "author.extra").stdout)
        self.assertIn("author.extra has no assemblies", empty["warnings"][0])
        (mod / "1.6/Assemblies").mkdir()
        (mod / "1.6/Assemblies/Extra.dll").write_bytes(b"fixture")
        found = json.loads(self.tool("rwcheck", "--json", "cs", source, "--with-source", "author.extra").stdout)
        # Fixture game has no Managed DLLs; the package DLL is resolved, the game ones are missing.
        self.assertEqual(found["status"], "source_missing")
        self.assertNotIn("Extra.dll", found["warnings"][0])
        self.assertIn("Assembly-CSharp.dll", found["warnings"][0])

    def test_rwfind_json_context_reports_profile_provenance(self):
        result = self.tool("rwfind", "--json", "--context", self.target)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwfind.context")
        self.assertEqual(report["status"], "found")
        self.assertEqual(report["results"][0]["mod"], "local.target")
        self.assertTrue(report["results"][0]["profile"])

    def test_rwfind_json_context_missing_profile_is_classified(self):
        result = self.tool("rwfind", "--json", "--context", self.target,
                           RIMWORLD_MODSCONFIG=self.root / "missing.xml")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "profile_missing")

    def test_rwfind_json_context_argument_error_is_invalid_input(self):
        result = self.tool("rwfind", "--json", "--context")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "invalid_input")

    def test_rwfind_json_scoped_source_search(self):
        source = self.target / "Source"
        source.mkdir()
        (source / "Thing.cs").write_text("public class ScopedThing {}\n")
        result = self.tool("rwfind", "--json", "--in", "local.target",
                           "-s", "ScopedThing")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwfind.scoped")
        self.assertEqual(report["status"], "found")
        self.assertEqual(report["results"][0]["line"], 1)

    def test_rwfind_json_scoped_def_lookup(self):
        defs = self.target / "Defs"
        defs.mkdir()
        (defs / "Thing.xml").write_text(
            "<Defs><ThingDef Name='ScopedThing' Abstract='True'/></Defs>")
        result = self.tool("rwfind", "--json", "--in", "local.target",
                           "-d", "ScopedThing")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwfind.scoped_def")
        self.assertEqual(report["results"][0]["name"], "ScopedThing")

    def test_rwcheck_json_patch_uses_common_envelope(self):
        defs = self.target / "Defs"
        defs.mkdir()
        (defs / "Thing.xml").write_text(
            "<Defs><ThingDef><defName>Target</defName></ThingDef></Defs>")
        patch = self.root / "Patch.xml"
        patch.write_text(
            "<Patch><Operation Class='PatchOperationAdd'>"
            "<xpath>/Defs/ThingDef[defName='Target']</xpath>"
            "<value><stackLimit>30</stackLimit></value>"
            "</Operation></Patch>")
        result = self.tool("rwcheck", "--json", "patch", patch)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwcheck.patch")
        self.assertEqual(report["status"], "checked")
        self.assertTrue(report["syntax_valid"])
        self.assertIsNone(report["compiled"])

    def test_rwcheck_json_failure_keeps_diagnostics_in_envelope(self):
        defs = self.target / "Defs"
        defs.mkdir()
        (defs / "A.xml").write_text(
            "<Defs><ThingDef><defName>Duplicate</defName></ThingDef></Defs>")
        (defs / "B.xml").write_text(
            "<Defs><ThingDef><defName>Duplicate</defName></ThingDef></Defs>")
        result = self.tool("rwcheck", "--json", "mod", self.target)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "invalid_input")
        self.assertTrue(any("duplicate" in warning for warning in report["warnings"]))

    def test_rwcheck_json_mod_does_not_claim_references(self):
        (self.target / "About/About.xml").write_text(
            "<ModMetaData><name>Target</name><author>Fixture</author>"
            "<packageId>local.target</packageId><description>Fixture</description>"
            "<supportedVersions><li>1.6</li></supportedVersions></ModMetaData>")
        result = self.tool("rwcheck", "--json", "mod", self.target)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertIsNone(report["references_valid"])
        self.assertIn("references_valid", report["unchecked"])

    def test_rwcheck_json_unchecked_patch_has_structured_status(self):
        patch = self.root / "Unchecked.xml"
        patch.write_text(
            "<Patch><Operation Class='UnsupportedOperation'>"
            "</Operation></Patch>")
        result = self.tool("rwcheck", "--json", "patch", patch)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "unchecked")
        self.assertTrue(report["warnings"])

    def test_rwfind_json_dll_reports_hash(self):
        dll = self.root / "fixture.dll"
        dll.write_bytes(b"not-a-real-dll")
        result = self.tool("rwfind", "--json", "--dll", dll, "Fixture.Type")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwfind.dll")
        self.assertEqual(report["status"], "tool_failure")

    def test_rwfind_json_signature_missing_dll_is_structured(self):
        result = self.tool("rwfind", "--json", "--signature",
                           self.root / "missing.dll", "Fixture.Type", "Run")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwfind.signature")
        self.assertEqual(report["status"], "source_missing")

    @FAKE_POSIX
    def test_rwfind_json_dll_result_count_counts_records(self):
        helper = self.root / ".dotnet/tools/ilspycmd"
        helper.parent.mkdir(parents=True)
        helper.write_text(
            "#!/bin/sh\n"
            "printf '# Fixture.Type | ILSpy C#\\nsha256: helper-hash\\nline one\\nline two\\n'\n")
        helper.chmod(0o700)
        dll = self.root / "fixture.dll"
        dll.write_bytes(b"fixture")
        result = self.tool(
            "rwfind", "--json", "--dll", dll, "Fixture.Type",
            HOME=self.root, PATH=f"{self.root}{os.pathsep}{os.environ['PATH']}")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["result_count"], 1)
        self.assertEqual(len(report["results"]), 1)

    def test_rimtrace_json_preserves_unknowns(self):
        source = self.target / "Source"
        source.mkdir()
        (source / "Thing.cs").write_text("public class TraceThing {}\n")
        result = self.tool("rimtrace.py", "trace", "local.target", "TraceThing")
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rimcode.trace")
        self.assertEqual(report["status"], "unchecked")
        trace = report["results"][0]
        self.assertEqual(trace["possible_owner"]["status"], "UNKNOWN")
        self.assertTrue(trace["unknowns"])

    def test_rimtrace_json_propagates_scoped_not_found(self):
        source = self.target / "Source"
        source.mkdir()
        (source / "Thing.cs").write_text("public class TraceThing {}\n")
        result = self.tool("rimtrace.py", "trace", "local.target", "MissingTerm")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "not_found")

    def test_rimreceipt_collects_hashed_command_reports(self):
        report = self.root / "rwfind.json"
        source = self.root / "decomp"
        source.mkdir()
        (source / "Thing.cs").write_text("public class FixtureThing {}\n")
        lookup = self.tool("rwfind", "--json", "FixtureThing", RIMWORLD_DECOMP=source)
        self.assertEqual(lookup.returncode, 0, lookup.stderr)
        report.write_text(lookup.stdout)
        output = self.root / "receipt.json"
        result = self.tool(
            "rimreceipt.py", "--request", "fixture task", "--task-id", "t-1",
            "--result", f"rwfind.type={report}", "--command", "rwfind --json",
            "--output", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(output.read_text())
        self.assertEqual(receipt["schema"], 1)
        self.assertEqual(receipt["results"][0]["operation"], "rwfind.type")
        self.assertEqual(len(receipt["results"][0]["sha256"]), 64)

    @STRICT_POSIX
    def test_rimallow_accepts_only_allowed_workspace_paths(self):
        policy = self.root / "policy.json"
        policy.write_text(json.dumps({
            "allowed_files": ["Mods/Test/Patches/Steel.xml"],
            "forbidden_paths": ["game", "Workshop"],
            "required_checks": ["rwcheck patch", "rwtest"],
        }))
        good = self.tool(
            "rimallow.py", "--policy", policy, "--workspace", self.root,
            "--path", self.root / "Mods/Test/Patches/Steel.xml")
        self.assertEqual(good.returncode, 0)
        self.assertEqual(json.loads(good.stdout)["status"], "found")
        bad = self.tool(
            "rimallow.py", "--policy", policy, "--workspace", self.root,
            "--path", self.root / "game/Core.dll")
        self.assertEqual(bad.returncode, 1)
        report = json.loads(bad.stdout)
        self.assertEqual(report["status"], "approval_required")
        self.assertTrue(report["results"][0]["violations"])

    @STRICT_POSIX
    def test_rimallow_rejects_non_object_policy_as_json_error(self):
        policy = self.root / "bad-policy.json"
        policy.write_text("null")
        result = self.tool(
            "rimallow.py", "--policy", policy, "--workspace", self.root)
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "invalid_input")

    def test_rwfind_json_def_tag_and_fuzzy_modes(self):
        source = self.root / "decomp"
        source.mkdir()
        (source / "Thing.cs").write_text("public class FuzzyFixture {}\n")
        result = self.tool("rwfind", "--json", "-f", "Fuzzy",
                           RIMWORLD_DECOMP=source)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["operation"], "rwfind.fuzzy")

        defs = self.game / "Data/Core/Defs"
        defs.mkdir(parents=True)
        (defs / "Thing.xml").write_text(
            "<Defs><ThingDef><defName>JsonDef</defName><stackLimit>1</stackLimit></ThingDef>"
            "</Defs>")
        result = self.tool("rwfind", "--json", "-d", "JsonDef")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["operation"], "rwfind.def")
        result = self.tool("rwfind", "--json", "-t", "stackLimit")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["operation"], "rwfind.tag")

    def test_rwfind_json_rejects_malformed_basic_arguments(self):
        for args in (("-d",), ("-t",), ("-f",), ("-s", "term"),
                     ("-d", "x", "extra"), ("Type", "extra")):
            result = self.tool("rwfind", "--json", *args)
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            self.assertEqual(report["status"], "invalid_input", args)

    @STRICT_POSIX
    def test_rimplan_validates_xpath_matches_and_allowlist(self):
        source = self.root / "Steel.xml"
        source.write_text(
            "<Defs><ThingDef><defName>Steel</defName><stackLimit>75</stackLimit>"
            "</ThingDef></Defs>")
        plan = self.root / "plan.json"
        plan.write_text(json.dumps({
            "schema": 1,
            "target": {"def": "ThingDef", "defName": "Steel", "source": str(source)},
            "operation": "replace",
            "xpath": "/Defs/ThingDef[defName='Steel']/stackLimit",
            "expected_matches": 1,
            "evidence": ["ev-steel"],
        }))
        result = self.tool("rimplan.py", "validate", plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "found")
        plan.write_text(plan.read_text().replace('"expected_matches": 1', '"expected_matches": 2'))
        result = self.tool("rimplan.py", "validate", plan)
        self.assertEqual(json.loads(result.stdout)["status"], "invalid_input")
        policy = self.root / "plan-policy.json"
        policy.write_text(json.dumps({
            "workspace": str(self.root), "allowed_files": ["Steel.xml"]}))
        plan.write_text(plan.read_text().replace('"expected_matches": 2', '"expected_matches": 1'))
        result = self.tool("rimplan.py", "validate", plan, "--allowlist", policy)
        self.assertEqual(json.loads(result.stdout)["status"], "found")
        outside = self.root.parent / "outside.xml"
        outside.write_text(source.read_text())
        plan.write_text(plan.read_text().replace(str(source), str(outside)))
        result = self.tool("rimplan.py", "validate", plan, "--allowlist", policy)
        self.assertEqual(json.loads(result.stdout)["status"], "approval_required")

    @STRICT_POSIX
    def test_rimplan_rejects_bad_types_and_allowlist(self):
        plan = self.root / "bad-plan.json"
        plan.write_text(json.dumps({
            "schema": 1, "target": {"source": str(self.root / "x.xml")},
            "operation": "replace", "xpath": "/Defs", "expected_matches": True,
            "evidence": [7]}))
        result = self.tool("rimplan.py", "validate", plan)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["status"], "invalid_input")
        source = self.root / "x.xml"
        source.write_text("<Defs/>")
        plan.write_text(json.dumps({
            "schema": 1, "target": {"source": str(source)},
            "operation": "replace", "xpath": "/Defs", "expected_matches": 1,
            "evidence": ["ev"]}))
        policy = self.root / "null-policy.json"
        policy.write_text("null")
        result = self.tool(
            "rimplan.py", "validate", plan, "--allowlist", policy)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["status"], "invalid_input")

    def test_rwpeindex_missing_dll_is_structured(self):
        result = self.tool("rwpeindex.py", "build", self.root / "missing.dll")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwpeindex.build")
        self.assertEqual(report["status"], "tool_failure")

    def test_rwpeindex_search_missing_index_is_structured(self):
        result = self.tool("rwpeindex.py", "search", "Missing.Type",
                           "--index", self.root / "missing.json")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["operation"], "rwpeindex.search")
        self.assertEqual(report["status"], "not_found")

    def test_rwpeindex_search_finds_type_and_member(self):
        index = self.root / "index.json"
        index.write_text(json.dumps({
            "schema": 1, "assembly_sha256": "fixture",
            "types": [{"name": "Fixture.Type",
                       "methods": [{"name": "Run"}, {"name": "Stop"}]}]}))
        result = self.tool("rwpeindex.py", "search", "Run", "--index", index)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "found")
        self.assertEqual(report["results"][0]["type"], "Fixture.Type")
        self.assertEqual(report["results"][0]["member"], "Run")

    def test_rwpeindex_search_not_found_suggests_names(self):
        index = self.root / "index.json"
        index.write_text(json.dumps({
            "schema": 1, "types": [{"name": "Fixture.Type",
                                    "methods": [{"name": "Run"}]}]}))
        result = self.tool("rwpeindex.py", "search", "Rnu", "--index", index)
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "not_found")
        self.assertIn("Run", report["suggestions"])

    def test_rwpeindex_search_rejects_malformed_records(self):
        for value in ("null", "[null]", '[{"name": "T", "methods": null}]'):
            index = self.root / "malformed-pe.json"
            index.write_text(json.dumps({"schema": 1, "types": json.loads(value)}))
            result = self.tool(
                "rwpeindex.py", "search", "Run", "--index", index)
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            self.assertEqual(report["status"], "tool_failure")

    def test_rwindex_build_and_stale_status(self):
        defs = self.target / "Defs"
        defs.mkdir()
        source = defs / "Thing.xml"
        source.write_text(
            "<Defs><ThingDef ParentName='Base'><defName>IndexedThing</defName>"
            "</ThingDef></Defs>")
        index = self.root / "index.json"
        build = self.tool("rwindex.py", "build", "--json", "--output", index)
        self.assertEqual(build.returncode, 0, build.stderr)
        report = json.loads(build.stdout)
        self.assertEqual(report["operation"], "rwindex.build")
        self.assertEqual(report["result_count"], 1)
        status = self.tool("rwindex.py", "status", "--json", "--output", index)
        self.assertEqual(json.loads(status.stdout)["status"], "found")
        source.write_text(source.read_text().replace("IndexedThing", "ChangedThing"))
        status = self.tool("rwindex.py", "status", "--json", "--output", index)
        self.assertEqual(json.loads(status.stdout)["status"], "stale_index")
        source.write_text(source.read_text().replace("ChangedThing", "IndexedThing"))
        build = self.tool("rwindex.py", "build", "--json", "--output", index)
        self.assertEqual(build.returncode, 0)
        (defs / "Added.xml").write_text(
            "<Defs><ThingDef><defName>AddedThing</defName></ThingDef></Defs>")
        status = self.tool("rwindex.py", "status", "--json", "--output", index)
        self.assertEqual(json.loads(status.stdout)["status"], "stale_index")

    def test_rwindex_search_and_inspect_index_records(self):
        index = self.root / "index.json"
        index.write_text(json.dumps({
            "schema": 1,
            "records": [
                {"tag": "ThingDef", "defName": "IndexedThing", "Name": None,
                 "ParentName": "Base", "file": "Thing.xml", "line": 1},
                {"tag": "ThingDef", "defName": None, "Name": "Base",
                 "ParentName": None, "file": "Base.xml", "line": 2},
            ],
        }))
        found = self.tool("rwindex.py", "search", "thing", "--json", "--output", index)
        self.assertEqual(found.returncode, 0, found.stderr)
        report = json.loads(found.stdout)
        self.assertEqual(report["status"], "found")
        self.assertEqual(report["results"][0]["defName"], "IndexedThing")
        inspected = self.tool("rwindex.py", "inspect", "IndexedThing",
                              "--json", "--output", index)
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        report = json.loads(inspected.stdout)
        self.assertEqual(report["results"][0]["ParentName"], "Base")
        self.assertEqual(report["inheritance"][0]["ParentName"], "Base")
        self.assertIn("not resolved", report["unknowns"][0])
        missing = self.tool("rwindex.py", "search", "missing", "--output", index)
        self.assertEqual(json.loads(missing.stdout)["status"], "not_found")

    def test_rwindex_query_rejects_missing_and_malformed_index(self):
        missing = self.tool("rwindex.py", "search", "Thing",
                            "--output", self.root / "missing.json")
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(json.loads(missing.stdout)["status"], "not_found")
        malformed = self.root / "malformed.json"
        malformed.write_text("{")
        result = self.tool("rwindex.py", "inspect", "Thing",
                           "--output", malformed)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["status"], "invalid_input")


if __name__ == "__main__":
    unittest.main()
