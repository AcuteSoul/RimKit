"""Exercise the RimKit 1.6 write gates with isolated filesystem fixtures."""

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

STRICT_POSIX = unittest.skipIf(os.name == "nt", "strict layer (rimplan/rimallow/rimapply/rimreceipt) is POSIX-only")


BIN = Path(__file__).resolve().parents[1] / "bin"
OLD = b"<Defs><value>old</value></Defs>\n"
NEW = "<Defs><value>new</value></Defs>\n"
TARGET = "1.6/Defs/Owned.xml"
EVIDENCE = "ev-" + "a" * 64


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


@STRICT_POSIX
class AllowlistWorkflowTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.workspace = self.root / "mod"
        self.target = self.write(self.workspace / TARGET, OLD)
        self.plan_path = self.root / "plan.json"
        self.policy_path = self.root / "policy.json"
        self.owner_path = self.root / "ownership.json"
        self.check_path = self.root / "check.json"
        self.receipt_path = self.root / "check-receipt.json"
        self.artifacts = self.root / "artifacts"
        self.policy = {"schema": 1, "workspace": str(self.workspace), "allowed_files": [TARGET],
                       "forbidden_paths": ["Core/", "Workshop/", "game/", "Saves/", ".git/", "private/"],
                       "required_checks": ["rwcheck", "rimreceipt"]}
        self.owners = {"schema": 1, "workspace": str(self.workspace), "files": {
            TARGET: {"owner": "local.fixture", "sha256": digest(OLD)}}}
        self.plan = {"schema": 1, "workspace": "mod", "owner": "local.fixture",
                     "version": "1.6", "allowlist": "policy.json", "ownership_manifest": "ownership.json",
                     "target": {"source": TARGET}, "operation": "replace", "xpath": "/Defs/value",
                     "expected_matches": 1, "evidence": [EVIDENCE],
                     "files": [{"path": TARGET, "expected_sha256": digest(OLD), "content": NEW}],
                     "required_checks": [
                         {"name": "rwcheck patch", "report": "check.json",
                          "accepted_statuses": ["checked", "compiled", "found"]},
                         {"name": "rimreceipt", "report": "check-receipt.json",
                          "accepted_statuses": ["collected"]},
                     ]}
        self.write_json(self.check_path, {"schema": 1, "operation": "rwcheck.patch",
                                          "status": "checked", "ok": True})
        self.write_json(self.receipt_path, {"schema": 1, "operation": "rimreceipt.collect",
                                            "status": "collected", "ok": True})
        self.sync()

    def write(self, path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw if isinstance(raw, bytes) else raw.encode())
        return path

    def write_json(self, path, payload):
        return self.write(path, json.dumps(payload) + "\n")

    def sync(self):
        self.write_json(self.plan_path, self.plan)
        self.write_json(self.policy_path, self.policy)
        self.write_json(self.owner_path, self.owners)

    def cli(self, tool, *args, status="found", code=0):
        result = subprocess.run([sys.executable, str(BIN / tool), *map(str, args)], cwd=self.root, timeout=20,
                                env={**os.environ, "RIMWORLD_DECOMP": str(self.root / "lookup"),
                                     "RIMWORLD_STEAMAPPS": str(self.root / "steamapps"),
                                     "RIMWORLD_MODSCONFIG": str(self.root / "profile/ModsConfig.xml"),
                                     "XDG_CACHE_HOME": str(self.root / "cache")},
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status, report)
        self.assertEqual(report["schema"], 1)
        self.assertIs(report["ok"], code == 0)
        self.assertEqual(report["command_exit_code"], code)
        self.assertTrue(report["operation"])
        self.assertEqual(report["result_count"], len(report["results"]))
        self.assertIsInstance(report["truncated"], bool)
        for key in ("results", "evidence", "warnings", "unknowns"):
            self.assertIsInstance(report[key], list)
        return report

    def allow(self, path, *args, **expected):
        return self.cli("rimallow.py", "--policy", self.policy_path, "--path", path, *args, **expected)

    def apply(self, command, *args, path=None, **expected):
        return self.cli("rimapply.py", command, path or self.plan_path, *args, **expected)

    def refuse(self, issue, command="apply", *, status="approval_required", code=1):
        report = self.apply(command, "--report-dir", self.artifacts, status=status, code=code)
        self.assertTrue(any(issue in item for item in report["violations"]), report)
        self.assertEqual(report["changed_files"], [])
        self.assertEqual(self.target.read_bytes(), OLD)
        self.assertFalse((self.workspace / ".rimkit-backups").exists())
        return report

    def add_target(self, relative, *, existent=False):
        if existent:
            self.write(self.workspace / relative, OLD)
        old_hash = digest(OLD) if existent else None
        self.policy["allowed_files"].append(relative)
        self.owners["files"][relative] = {"owner": "local.fixture", "sha256": old_hash}
        self.plan["files"].append({"path": relative, "expected_sha256": old_hash, "content": NEW,
                                   "target": {"source": relative}, "operation": "add",
                                   "xpath": "/Defs/value", "expected_matches": int(existent)})

    def test_allowed_normalized_path_and_envelopes(self):
        allowed = self.allow("./1.6//Defs/Owned.xml", "--json")
        self.assertEqual(allowed["results"][0]["checked_paths"], [TARGET])
        self.assertEqual(allowed["operation"], "rimallow.check")
        typed = self.cli("rimplan.py", "validate", self.plan_path, "--json")
        self.assertEqual(typed["operation"], "rimplan.validate")
        self.assertEqual(typed["results"][0]["actual_matches"], 1)
        self.assertEqual(typed["evidence"], [EVIDENCE])
        checked = self.apply("check", "--json", status="validated")
        self.assertEqual(checked["operation"], "rimapply.check")
        self.assertNotIn("validation", json.loads(self.plan_path.read_bytes()))
        self.assertEqual(self.target.read_bytes(), OLD)

    def test_forbidden_path_refuses_even_if_listed(self):
        for relative in ("Core/Defs/Owned.xml", "Workshop/a.xml", "game/a.xml",
                         "saves/a.xml", ".git/a.xml", "private/a.xml"):
            with self.subTest(relative=relative):
                self.policy["allowed_files"].append(relative)
                self.write_json(self.policy_path, self.policy)
                denied = self.allow(relative, "--report-dir", self.artifacts,
                                    status="approval_required", code=1)
                self.assertEqual(denied["violations"], [f"forbidden_path:{relative}"])
                self.assertTrue(Path(denied["report_path"]).is_file())
                self.assertEqual(json.loads(Path(denied["diff_artifact"]).read_text()), [{"path": relative}])
        self.plan["files"][0]["path"] = self.plan["target"]["source"] = "private/a.xml"
        self.sync()
        self.refuse("forbidden_path")

    def test_outside_workspace_and_path_traversal(self):
        outside = self.write(self.root / "other.xml", OLD)
        for value, issue in ((str(outside), "outside_workspace"), ("../other.xml", "path_traversal"),
                             ("1.6/../" + TARGET, "path_traversal")):
            with self.subTest(value=value):
                self.assertIn(issue, self.allow(value, status="approval_required", code=1)["violations"][0])
                self.plan["files"][0]["path"] = self.plan["target"]["source"] = value
                self.sync()
                self.refuse(issue)
                self.assertEqual(outside.read_bytes(), OLD)

    def test_symlink_escape_internal_symlink_and_directory(self):
        outside = self.write(self.root / "outside.xml", OLD)
        (self.workspace / "escape.xml").symlink_to(outside)
        (self.workspace / "inside.xml").symlink_to(self.target)
        (self.workspace / "escape-dir").symlink_to(self.root, target_is_directory=True)
        (self.workspace / "directory.xml").mkdir()
        for relative, issue in (("escape.xml", "outside_workspace"), ("inside.xml", "symlink"),
                                ("escape-dir/outside.xml", "outside_workspace"),
                                ("directory.xml", "not_regular_file")):
            with self.subTest(relative=relative):
                self.policy["allowed_files"].append(relative)
                self.plan["target"]["source"] = self.plan["files"][0]["path"] = relative
                self.sync()
                self.assertIn(issue, self.allow(relative, status="approval_required", code=1)["violations"][0])
                self.refuse(issue)
        self.assertEqual(outside.read_bytes(), OLD)

    def test_invalid_policy_is_invalid_input(self):
        for key, bad in (("schema", True), ("workspace", None), ("allowed_files", ["../other.xml"]),
                         ("allowed_files", [1]), ("forbidden_paths", 7), ("required_checks", [".."])):
            with self.subTest(key=key, bad=bad):
                self.write_json(self.policy_path, {**self.policy, key: bad})
                self.allow(TARGET, status="invalid_input", code=2)
                self.refuse("", status="invalid_input", code=2)

    def test_owner_conflict_and_missing_owner(self):
        for owner, issue in (("somebody.else", "ownership conflict"), (None, "missing owner")):
            with self.subTest(owner=owner):
                self.owners["files"] = {TARGET: owner} if owner else {}
                self.sync()
                self.allow(TARGET)
                self.refuse(issue)
                self.cli("rimplan.py", "validate", self.plan_path, status="approval_required", code=1)
        self.plan.pop("owner")
        self.sync()
        self.refuse("plan owner is required")

    def test_stale_source_hash_and_refusal_artifact(self):
        expected = "0" * 64
        self.plan["files"][0]["expected_sha256"] = expected
        self.sync()
        report = self.refuse("source hash mismatch")
        saved = json.loads(Path(report["report_path"]).read_text())
        self.assertEqual(saved, report)
        self.assertEqual(Path(saved["plan_artifact"]).read_bytes(), self.plan_path.read_bytes())
        self.assertEqual(saved["plan_hash"], digest(self.plan_path.read_bytes()))
        self.assertEqual(saved["policy_hash"], digest(self.policy_path.read_bytes()))
        self.assertEqual(saved["ownership_hash"], digest(self.owner_path.read_bytes()))
        self.assertEqual(saved["policy_path"], str(self.policy_path))
        self.assertEqual(saved["ownership_path"], str(self.owner_path))
        self.assertEqual(saved["expected_hashes"], {TARGET: expected})
        self.assertEqual(saved["actual_hashes"], {TARGET: digest(OLD)})
        self.assertEqual(json.loads(Path(saved["diff_artifact"]).read_text()), self.plan["files"])
        self.plan["files"][0]["expected_sha256"] = digest(OLD)
        self.owners["files"][TARGET]["sha256"] = expected
        self.sync()
        stale = self.refuse("ownership source hash mismatch")
        self.assertEqual(stale["ownership_expected_hashes"], {TARGET: expected})

    def test_required_check_missing_declaration_and_report(self):
        check = self.plan["required_checks"].pop(0)
        self.sync()
        self.refuse("missing required check declaration")
        self.plan["required_checks"].insert(0, check)
        self.sync()
        self.check_path.unlink()
        self.refuse("missing required check report")

    def test_refusal_retains_staged_bytes_and_protects_future_target_from_report(self):
        created = "1.6/Defs/Created.xml"
        self.add_target(created)
        staged = self.write(self.workspace / "staging/Owned.xml", NEW)
        change = self.plan["files"][0]
        del change["content"]
        change["source"] = "staging/Owned.xml"
        self.sync()
        self.check_path.unlink()
        report = self.refuse("missing required check report")
        saved = json.loads(Path(report["diff_artifact"]).read_text())[0]
        staged.unlink()
        self.assertEqual(base64.b64decode(saved["proposed_base64"]), NEW.encode())
        self.assertEqual(saved["proposed_sha256"], digest(NEW.encode()))
        # A report directory may not come into existence at a refused target,
        # even when the supplied target spelling uses blocked traversal.
        self.plan["files"][1]["path"] = "../mod/" + created
        self.sync()
        collision = self.apply("apply", "--report-dir", self.workspace / created,
                               status="approval_required", code=1)
        self.assertFalse((self.workspace / created).exists())
        self.assertNotIn("report_path", collision)
        self.assertTrue(any("artifact location overlaps" in item for item in collision["unknowns"]))

    def test_invalid_required_check_report(self):
        for raw in (b"{", b'{"schema": true, "operation": "rwcheck.patch", "status": "checked"}',
                    b'{"schema": 1, "status": "checked"}',
                    b'{"schema": 1, "operation": "rwcheck.patch", "status": "checked", "ok": 1}',
                    b'{"schema": 1, "schema": 1, "operation": "rwcheck.patch", "status": "checked"}'):
            with self.subTest(raw=raw):
                self.check_path.write_bytes(raw)
                self.refuse("invalid required check report", status="invalid_input", code=2)

    def test_failed_required_check_report(self):
        for operation, status, ok, code, issue in (
                ("rwcheck.patch", "checked", False, 0, "required check did not pass"),
                ("rwcheck.patch", "tool_failure", True, 0, "required check did not pass"),
                ("rwcheck.patch", "checked", True, 9, "required check did not pass"),
                ("rwcheck.def", "checked", True, 0, "required check operation mismatch")):
            with self.subTest(operation=operation, status=status, ok=ok, code=code):
                self.write_json(self.check_path, {"schema": 1, "operation": operation, "status": status,
                                                  "ok": ok, "command_exit_code": code})
                self.refuse(issue)

    def test_dry_run_apply_and_rollback_with_real_receipt_producer(self):
        receipt = self.cli("rimreceipt.py", "--request", "fixture", "--task-id", "before-apply",
                           "--output", self.receipt_path, "--json", status="collected")
        self.assertEqual(receipt["operation"], "rimreceipt.collect")
        before_plan = self.plan_path.read_bytes()
        dry = self.apply("dry-run", status="dry_run")
        self.assertEqual(self.target.read_bytes(), OLD)
        self.assertEqual(self.plan_path.read_bytes(), before_plan)
        self.assertFalse((self.workspace / ".rimkit-backups").exists())
        self.assertFalse(self.artifacts.exists())
        self.assertEqual([row["sha256"] for row in dry["required_checks"]],
                         [digest(self.check_path.read_bytes()), digest(self.receipt_path.read_bytes())])
        output = self.root / "validated" / "write.json"
        output.parent.mkdir()
        self.cli("rimplan.py", "validate", self.plan_path, "--output", output, status="validated")
        applied = self.apply("apply", "--report-dir", self.artifacts, path=output, status="applied")
        self.assertEqual(self.target.read_text(), NEW)
        self.assertEqual(applied["post_apply_hashes"], {TARGET: digest(NEW.encode())})
        self.assertEqual(applied["required_checks"][1]["report"], receipt)
        backup = Path(applied["results"][0]["backup_location"])
        manifest = json.loads((backup / "manifest.json").read_bytes())
        self.assertEqual(manifest["plan_hash"], digest(output.read_bytes()))
        self.assertEqual(manifest["policy_hash"], applied["policy_hash"])
        self.assertEqual(manifest["ownership_hash"], applied["ownership_hash"])
        self.assertEqual(manifest["owner"], self.plan["owner"])
        self.assertEqual(manifest["files"][0]["backup_sha256"], digest(OLD))
        self.assertEqual((backup / "files" / TARGET).read_bytes(), OLD)
        self.assertEqual(digest((backup / "manifest.json").read_bytes()), applied["backup_manifest_hash"])
        rolled = self.apply("rollback", path=backup, status="rolled_back")
        self.assertEqual(rolled["results"][0]["files"], [{"path": TARGET, "sha256": digest(OLD)}])
        self.assertEqual(self.target.read_bytes(), OLD)

    def test_multi_file_apply_and_rollback_existing_and_created(self):
        created = "1.6/Defs/fresh/Created.xml"
        self.add_target(created)
        self.sync()
        self.apply("plan", status="validated")
        result = self.apply("apply", status="applied")
        backup = Path(result["results"][0]["backup_location"])
        files = json.loads((backup / "manifest.json").read_bytes())["files"]
        self.assertIs(files[0]["existed"], True)
        self.assertIs(files[1]["existed"], False)
        self.assertIsNone(files[1]["backup_sha256"])
        self.assertFalse((backup / "files" / created).exists())
        self.assertEqual((self.workspace / created).read_text(), NEW)
        self.assertEqual(self.target.read_text(), NEW)
        self.apply("rollback", path=backup, status="rolled_back")
        self.assertFalse((self.workspace / created).exists())
        self.assertEqual(self.target.read_bytes(), OLD)

    def test_injected_second_write_failure_restores_first_and_keeps_backup(self):
        self.add_target("1.6/Defs/Other.xml")
        self.sync()
        self.apply("plan", status="validated")
        sys.path.insert(0, str(BIN))
        self.addCleanup(sys.path.remove, str(BIN))
        import rimapply

        original = rimapply.replace_file
        other = self.workspace / "1.6/Defs/Other.xml"

        def fail_second(workspace, path, before, after):
            if path.endswith("Other.xml"):
                self.assertEqual(self.target.read_text(), NEW)
                self.assertTrue(list(self.workspace.glob(".rimkit-backups/apply-*/manifest.sha256")))
                raise OSError("fixture second write failure")
            original(workspace, path, before, after)

        with patch.object(rimapply, "replace_file", side_effect=fail_second), patch.object(
                sys, "argv", ["rimapply.py", "apply", str(self.plan_path)]), patch("builtins.print") as seen:
            self.assertEqual(rimapply.main(), 1)
        report = json.loads(seen.call_args.args[0])
        self.assertIn("written files restored", report["violations"][0])
        self.assertEqual(self.target.read_bytes(), OLD)
        self.assertFalse(other.exists())
        self.assertTrue(Path(report["results"][0]["backup_location"]).is_dir())

    def test_rollback_preflights_every_file_and_rejects_tampered_backup(self):
        other = "1.6/Defs/Other.xml"
        self.add_target(other, existent=True)
        self.sync()
        self.apply("plan", status="validated")
        result = self.apply("apply", status="applied")
        backup = Path(result["results"][0]["backup_location"])
        manifest = backup / "manifest.json"
        old_manifest = manifest.read_bytes()
        self.write(manifest, old_manifest + b"\n")
        denied = self.apply("rollback", path=backup, status="approval_required", code=1)
        self.assertIn("manifest hash mismatch", denied["violations"][0])
        self.write(manifest, old_manifest)
        other_backup = backup / "files" / other
        self.write(other_backup, "corrupt")
        denied = self.apply("rollback", path=backup, status="approval_required", code=1)
        self.assertIn("backup bytes do not match", denied["violations"][0])
        self.assertEqual(self.target.read_text(), NEW)
        self.write(other_backup, OLD)
        self.write(self.workspace / other, "external change")
        denied = self.apply("rollback", path=backup, status="approval_required", code=1)
        self.assertIn("target changed after apply", denied["violations"][0])
        self.assertEqual(self.target.read_text(), NEW)
        self.assertEqual((self.workspace / other).read_text(), "external change")

    def test_apply_requires_validation_and_pins_reports_and_staged_bytes(self):
        self.refuse("plan has not been validated")
        staged = self.write(self.workspace / "staging/Owned.xml", NEW)
        change = self.plan["files"][0]
        del change["content"]
        change["source"] = "staging/Owned.xml"
        self.sync()
        self.apply("plan", status="validated")
        self.write(staged, "<Defs><value>different</value></Defs>")
        self.refuse("plan has not been validated")
        self.write(staged, NEW)
        self.write(self.check_path, self.check_path.read_bytes() + b"\n")
        self.refuse("plan has not been validated")

    def test_unallowlisted_second_file_cannot_change_first_or_second(self):
        other = "1.6/Defs/Other.xml"
        self.add_target(other, existent=True)
        self.sync()
        self.apply("plan", status="validated")
        self.policy["allowed_files"].remove(other)
        self.write_json(self.policy_path, self.policy)
        refused = self.refuse("outside_allowlist")
        self.assertEqual(refused["actual_hashes"], {TARGET: digest(OLD)})
        self.assertEqual((self.workspace / other).read_bytes(), OLD)

    def test_ownership_manifest_is_protected_as_target_and_output(self):
        self.owner_path = self.workspace / "ownership.json"
        self.plan["ownership_manifest"] = str(self.owner_path)
        self.add_target("ownership.json")
        self.sync()
        before = self.owner_path.read_bytes()
        self.refuse("workflow input cannot be a change target")
        self.assertEqual(self.owner_path.read_bytes(), before)
        self.plan["files"].pop()
        self.sync()
        self.apply("check", "--output", self.owner_path, status="approval_required", code=1)
        self.apply("plan", "--output", self.target, status="approval_required", code=1)
        self.assertEqual(self.target.read_bytes(), OLD)
        self.assertEqual(self.owner_path.read_bytes(), before)

    def test_missing_evidence_and_incompatible_profile_fail_validation(self):
        evidence = self.plan.pop("evidence")
        self.sync()
        self.refuse("plan evidence IDs", "plan", status="invalid_input", code=2)
        self.plan["evidence"] = evidence
        profile = self.write(self.root / "profile/ModsConfig.xml",
                             "<ModsConfigData><version>1.7.1</version></ModsConfigData>")
        self.plan["profile"] = {"path": str(profile), "sha256": digest(profile.read_bytes()),
                                "game_version": "1.6"}
        self.sync()
        self.refuse("profile does not declare RimWorld 1.6", "plan", status="invalid_input", code=2)
        self.write(profile, "<ModsConfigData><version>1.6.1</version></ModsConfigData>")
        self.refuse("profile hash mismatch", "plan")
        self.plan["profile"]["sha256"] = digest(profile.read_bytes())
        self.sync()
        self.apply("plan", status="validated")
        self.apply("dry-run", status="dry_run")

    def test_typed_xml_operations_and_xpath_must_select_nodes(self):
        for operation in ("add", "replace", "remove", "set", "insert"):
            with self.subTest(operation=operation):
                self.plan["operation"] = operation
                self.sync()
                self.cli("rimplan.py", "validate", self.plan_path)
        self.plan["expected_matches"] = 2
        self.sync()
        mismatch = self.cli("rimplan.py", "validate", self.plan_path, status="invalid_input", code=1)
        self.assertEqual(mismatch["results"][0]["actual_matches"], 1)
        self.plan["expected_matches"] = 1
        self.plan["xpath"] = "count(/Defs/value)"
        self.sync()
        self.refuse("XPath must return a node set", status="invalid_input", code=2)
        self.plan["xpath"] = "/Defs/value"
        self.add_target("created.xml")
        self.plan["files"][1]["xpath"] = "count(/Defs)"
        self.sync()
        self.refuse("XPath must return a node set", status="invalid_input", code=2)

    def test_read_only_lookup_has_no_policy_dependency(self):
        self.policy_path.unlink()
        source = self.write(self.root / "lookup/Fixture.cs", "public class ReadOnlyFixture {}\n")
        report = self.cli("rwfind", "--json", "ReadOnlyFixture")
        self.assertEqual(report["operation"], "rwfind.type")
        self.assertEqual(report["results"][0]["provenance"]["input_path"], str(source))
        self.assertFalse(self.artifacts.exists())


if __name__ == "__main__":
    unittest.main()
