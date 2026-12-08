"""Receipt assembly tests with reports and outputs under temporary directories."""

import os
import json
import unittest
import subprocess
from pathlib import Path

from tests.test_json_contract import JsonFixture, digest

STRICT_POSIX = unittest.skipIf(os.name == "nt", "strict layer (rimplan/rimallow/rimapply/rimreceipt) is POSIX-only")


@STRICT_POSIX
class ReceiptTests(JsonFixture):
    def save_report(self, label, name, *args, **env):
        result = self.tool(name, *args, **env)
        payload = json.loads(result.stdout)
        path = self.write(f"reports/{label}.json", result.stdout)
        return path, payload, result.returncode

    def receipt_args(self, *reports):
        return ("--request", "fixture task", "--task-id", "contract-1",
                *(arg for label, path in reports for arg in ("--result", f"{label}={path}")))

    def test_receipt_aggregates_real_reports_and_hashes(self):
        self.fake_compiler()
        source = self.write("decomp/Thing.cs", "public class ReceiptThing {}\n")
        log = self.write("Player.log", "Error: fixture diagnostic\n")
        find_path, find, _ = self.save_report("find", "rwfind", "--json", "ReceiptThing")
        context_path, context, _ = self.save_report("context", "rwfind", "--json", "--context", self.mod)
        check_path, check, _ = self.save_report("compile", "rwcheck", "--json", "cs", source)
        log_path, triage, _ = self.save_report("log", "rwlog", log, "--json")
        self.write(self.mod / "Source/Thing.cs", source.read_bytes())
        trace_path, trace, _ = self.save_report("trace", "rimtrace.py", "trace", self.mod, "ReceiptThing")
        reports = list(zip(("rwfind.type", "rwfind", "rwcheck", "rwlog.summary", "rimtrace"),
                           (find_path, context_path, check_path, log_path, trace_path)))
        output = self.root / "output" / "receipt.json"
        args = (*self.receipt_args(*reports), "--output", output, "--unknown", "user-supplied unknown",
                "--changed-file", "Some.cs", "--command", "rwcheck --json cs Some.cs")
        receipt = self.report("rimreceipt.py", *args, "--json", status="collected")
        self.assertEqual(json.loads(output.read_text()), receipt)
        self.assertEqual(receipt["profile"], context["results"][0]["provenance"]["profile"])
        self.assertEqual(receipt["dll_hashes"], check["dll_hashes"])
        self.assertEqual(receipt["changed_files"], ["Some.cs"])
        self.assertEqual(receipt["commands"], ["rwcheck --json cs Some.cs"])
        self.assertIn("user-supplied unknown", receipt["unknowns"])
        self.assertIn(trace["unknowns"][0], receipt["unknowns"])
        self.assertIn("rimcode.trace: unchecked", receipt["unknowns"])
        self.assertIn("no report supplied for rwtest_result", receipt["unknowns"])
        self.assertEqual(receipt["rwlog_groups"], triage["groups"])
        self.assertEqual(receipt["task_trace"]["report"], trace)
        self.assertEqual(receipt["rwcheck_results"][0]["report"], check)
        self.assertIn(find["evidence"][0], receipt["evidence_ids"])
        for row, (label, path) in zip(receipt["results"], reports, strict=True):
            self.assertEqual(row["operation"], label)
            self.assertEqual(row["file"], str(path.resolve()))
            self.assertEqual(row["sha256"], digest(path.read_bytes()))
            self.assertEqual(row["report"], json.loads(path.read_text()))
        self.assertRegex(receipt["git_revision"], r"^[a-f0-9]{40,64}$")
        self.assertRegex(receipt["diff_hash"], r"^[a-f0-9]{64}$")
        self.assert_levels(receipt, "syntax_valid", "references_valid", "compiled")

    def test_receipt_checks_rwbuild_staging_bytes(self):
        dll = self.write("stage/Assemblies/Fixture.dll", b"fixture assembly")
        build = self.write("stage/manifest.json", json.dumps({
            "schema": 1, "game_version": "1.6", "target_framework": "net472",
            "command": ["rwbuild.py"], "input_dlls": {},
            "mod_dll": {"name": dll.name, "sha256": digest(dll.read_bytes())},
        }))
        args = (*self.receipt_args(("rwbuild", build)), "--output", self.root / "receipt.json", "--json")
        self.assert_levels(self.report("rimreceipt.py", *args, status="collected"), "compiled")
        dll.write_bytes(b"changed assembly")
        receipt = self.report("rimreceipt.py", *args, status="collected")
        self.assert_levels(receipt)
        self.assertTrue(any("build staging could not be verified" in line for line in receipt["unknowns"]))

    def test_receipt_requires_run_specific_observations(self):
        self.fake_game()
        args = ("--json", self.mod, "--idle", "1", "--max", "5", "--ready", "fixture ready", "--keep")
        path, run, _ = self.save_report("startup", "rwtest", *args)
        output = self.root / "receipt.json"
        receipt = self.report("rimreceipt.py", *self.receipt_args(("rwtest", path)),
                              "--output", output, "--json", status="collected")
        self.assert_levels(receipt, "load_tested")
        row = run["results"][0]
        with (Path(row["artifact_path"]) / "Player.log").open("a") as live:
            live.write("late helper bytes\n")
        receipt = self.report("rimreceipt.py", *self.receipt_args(("rwtest", path)),
                              "--output", output, "--json", status="collected")
        self.assert_levels(receipt, "load_tested")
        self.assertEqual(digest(Path(row["log_path"]).read_bytes()), row["log_hash"])
        pickle_path, pickle, _ = self.save_report("pickle", "rwtest", *args, "--pickle", "fixture",
                                                  "--expect", "Exact scenario", FIXTURE_GAME="pickle")
        receipt = self.report("rimreceipt.py", *self.receipt_args(("rwtest", pickle_path)),
                              "--output", output, "--json", status="collected")
        self.assert_levels(receipt, "runtime_tested")

        # A true flag, even with a successful envelope, needs the producer's observations.
        for payload in (run, pickle):
            row = payload["results"][0]
            row["startup_idle"] = False
            if row["pickle"]:
                row["pickle"]["matched_scenario"] = "Different scenario"
            for name in ("load_tested", "runtime_tested", "save_reload_tested", "visual_tested"):
                payload["evidence_levels"][name] = True
                row[name] = True
            row["save_reload_passed"] = True
            fake = self.write("forged.json", json.dumps(payload))
            receipt = self.report("rimreceipt.py", *self.receipt_args(("rwtest", fake)),
                                  "--output", output, "--json", status="collected")
            self.assert_levels(receipt)

    def test_receipt_collects_acceptance_and_requires_linked_save_reload_report(self):
        self.fake_game()
        verification, acceptance, code = self.save_report(
            "acceptance", "rwaccept.py", self.mod, "--profile", self.config, "--version", "1.6",
            "--ready", "fixture ready", "--idle", "1", "--max", "5", "--pickle-feature", "fixture",
            "--pickle-scenario", "Exact scenario", "--save-reload-report", "save-reload.json",
            FIXTURE_GAME="save")
        self.assertEqual(code, 0)
        self.assertTrue(acceptance["save_reload_tested"])
        evidence = acceptance["save_reload"]["evidence"]
        save = Path(evidence["path"])
        output = self.root / "receipt.json"
        args = ("--output", output, "--json", "--assumed", "fixture version", "--blocked", "visual dependency")
        receipt = self.report("rimreceipt.py", *self.receipt_args(("rwaccept", verification)),
                              *args, status="collected")
        self.assert_levels(receipt, "load_tested", "runtime_tested")
        self.assertEqual(receipt["acceptance"]["report"], acceptance)
        self.assertEqual(receipt["assumed"], ["fixture version"])
        self.assertEqual(receipt["blocked"], ["visual dependency"])
        both = self.receipt_args(("rwaccept", verification), ("save_reload", save))
        receipt = self.report("rimreceipt.py", *both, *args, status="collected")
        self.assert_levels(receipt, "load_tested", "runtime_tested", "save_reload_tested")
        self.assertIn("save_reload_tested", receipt["observed"])
        Path(evidence["save_path"]).write_text("different bytes")
        receipt = self.report("rimreceipt.py", *both, *args, status="collected")
        self.assert_levels(receipt, "load_tested", "runtime_tested")
        self.assertNotIn("save_reload_tested", receipt["observed"])

    def test_receipt_save_report_without_run_cannot_establish_a_level(self):
        save = self.write("unlinked.json", json.dumps({
            "schema": 1, "save_reload_passed": True, "save_name": "receipt",
            "assertions": [{"name": "persisted", "expected": "42", "observed": "42"}],
        }))
        receipt = self.report("rimreceipt.py", *self.receipt_args(("save_reload", save)),
                              "--output", self.root / "receipt.json", "--json", status="collected")
        self.assert_levels(receipt)

    def test_receipt_uses_status_and_compiler_exit_as_well_as_reported_flags(self):
        self.fake_compiler()
        source = self.write("Source.cs", "public class Source {}\n")
        _, failed, code = self.save_report("fail", "rwcheck", "--json", "cs", source,
                                           FIXTURE_COMPILER_EXIT="3")
        self.assertEqual(code, 1)
        for key in ("syntax_valid", "references_valid", "compiled"):
            failed[key] = failed["evidence_levels"][key] = True
        report = self.write("failed.json", json.dumps(failed))
        output = self.root / "receipt.json"
        args = ("--output", output, "--json")
        receipt = self.report("rimreceipt.py", *self.receipt_args(("rwcheck", report)), *args,
                              status="collected")
        self.assert_levels(receipt)
        failed["ok"] = True
        report.write_text(json.dumps(failed))
        self.report("rimreceipt.py", *self.receipt_args(("rwcheck", report)), *args,
                    status="invalid_input", code=2)
        failed.update(ok=True, status="compiled", command_exit_code=0)
        report.write_text(json.dumps(failed))
        receipt = self.report("rimreceipt.py", *self.receipt_args(("rwcheck", report)), *args,
                              status="collected")
        self.assert_levels(receipt)

    def test_receipt_refuses_invalid_or_missing_report_without_partial_output(self):
        output = self.root / "fresh" / "receipt.json"
        valid, _, _ = self.save_report("log", "rwlog", self.write("Player.log", "clean fixture\n"), "--json")
        for raw in ("{", "null", "[]", '{"schema": 1, "operation": "rwfind.type"}',
                    '{"schema": 1, "schema": 1}', '{"schema": NaN}'):
            with self.subTest(raw=raw):
                invalid = self.write("invalid.json", raw)
                self.report("rimreceipt.py", *self.receipt_args(("rwlog", valid), ("rwfind", invalid)),
                            "--output", output, "--json", status="invalid_input", code=2)
                self.assertFalse(output.parent.exists())
        self.report("rimreceipt.py", *self.receipt_args(("rwfind", valid)), "--output", output,
                    "--json", status="invalid_input", code=2)
        self.assertFalse(output.exists())
        self.report("rimreceipt.py", *self.receipt_args(("rwfind", self.root / "missing.json")),
                    "--output", output, "--json", status="source_missing", code=2)
        self.assertFalse(output.parent.exists())
        prior = self.write(output, b"prior bytes")
        self.report("rimreceipt.py", *self.receipt_args(("rwfind", invalid)), "--output", prior,
                    "--json", status="invalid_input", code=2)
        self.assertEqual(prior.read_bytes(), b"prior bytes")

    def test_default_destination_is_outside_git_and_missing_proof_is_explicit(self):
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        result = self.tool("rimreceipt.py", *self.receipt_args(), XDG_CACHE_HOME=str(repo / "cache"))
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        path = Path(result.stdout.strip())
        self.assertTrue(path.is_file())
        self.assertTrue(path.is_relative_to(self.root))
        self.assertFalse(path.is_relative_to(repo))
        self.assertFalse((repo / "cache").exists())
        receipt = json.loads(path.read_text())
        self.assert_levels(receipt)
        self.assertIn("no report supplied for rwcheck_results", receipt["unknowns"])
        self.assertIn("no report supplied for rwtest_result", receipt["unknowns"])
        self.assertEqual(receipt["results"], [])

    def test_diff_hash_covers_listed_untracked_file_bytes(self):
        changed = self.write("untracked-mcp-tool.txt", "first")
        output = self.root / "receipt.json"
        args = (*self.receipt_args(), "--changed-file", changed,
                "--output", output, "--json")
        first = self.report("rimreceipt.py", *args, status="collected")
        changed.write_text("second")
        second = self.report("rimreceipt.py", *args, status="collected")
        self.assertNotEqual(first["diff_hash"], second["diff_hash"])
