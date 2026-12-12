"""Protocol and safety tests for the local RimKit MCP adapter."""

import json
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

STRICT_POSIX = unittest.skipIf(os.name == "nt", "strict layer (rimplan/rimallow/rimapply/rimreceipt) is POSIX-only")


# These tests call strict-layer and index tools, which only the full toolset lists.
os.environ["RIMKIT_MCP_TOOLSET"] = "full"


ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "bin/rimkit-mcp"

SCRATCH = None
_SCRATCH_DIR = None
_PREVIOUS_SCRATCH = None


def setUpModule():
    # Fixtures write below RIMKIT_SCRATCH, which MCP allows; a fresh temporary
    # root per run keeps the tests independent of machine-specific paths.
    global SCRATCH, _SCRATCH_DIR, _PREVIOUS_SCRATCH
    _SCRATCH_DIR = tempfile.TemporaryDirectory(prefix="rimkit-scratch-")
    SCRATCH = _SCRATCH_DIR.name
    _PREVIOUS_SCRATCH = os.environ.get("RIMKIT_SCRATCH")
    os.environ["RIMKIT_SCRATCH"] = SCRATCH


def tearDownModule():
    if _PREVIOUS_SCRATCH is None:
        os.environ.pop("RIMKIT_SCRATCH", None)
    else:
        os.environ["RIMKIT_SCRATCH"] = _PREVIOUS_SCRATCH
    _SCRATCH_DIR.cleanup()


class McpTests(unittest.TestCase):
    def run_server(self, *requests, env=None):
        result = subprocess.run(
            [sys.executable, str(SERVER)],
            input="\n".join(json.dumps(item) for item in requests) + "\n",
            text=True, capture_output=True, timeout=20,
            env={**os.environ, "XDG_CACHE_HOME": tempfile.mkdtemp(),
                 "RIMKIT_MCP_APPROVAL_TOKEN": "fixture-host-token-123456", **(env or {})},
        )
        self.assertEqual(result.stderr, "")
        return result, [json.loads(line) for line in result.stdout.splitlines()]

    def test_initialize_notification_and_tools_list(self):
        _, replies = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        self.assertEqual([item["id"] for item in replies], [1, 2])
        names = {item["name"] for item in replies[1]["result"]["tools"]}
        self.assertIn("rimkit.get_context", names)
        self.assertIn("rimkit.run_workflow", names)
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        workflow = next(item for item in replies[1]["result"]["tools"]
                        if item["name"] == "rimkit.run_workflow")
        self.assertFalse(workflow["annotations"]["readOnlyHint"])
        self.assertFalse(workflow["annotations"]["destructiveHint"])
        self.assertEqual(workflow["x-rimkit"]["mutationLimit"],
                         "one shared runtime/build mutation per workflow")

    def test_protocol_errors_and_unknown_tool(self):
        result, replies = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "unknown"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "rimkit.nope", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 3, "method": "initialize",
             "params": {"protocolVersion": "1999-01-01"}},
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual([item["error"]["code"] for item in replies], [-32601, -32602, -32602])

    def test_list_templates_failure_keeps_cli_diagnostics(self):
        _, replies = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "rimkit.list_templates",
                        "arguments": {"task": "thing-comp"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            env={"RIMKIT_STRUCTURED": "compact"},
        )
        content = replies[0]["result"]["structuredContent"]
        self.assertTrue(replies[0]["result"]["isError"])
        self.assertEqual(content["status"], "tool_failure")
        self.assertNotIn("source_report", content)
        self.assertTrue(content["report_id"])
        self.assertIn("--references", "\n".join(content["warnings"]))
        _, legacy = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "rimkit.list_templates",
                        "arguments": {"task": "thing-comp"}}},
            env={"RIMKIT_STRUCTURED": ""},
        )
        self.assertIn("source_report", legacy[0]["result"]["structuredContent"])
        schema = next(item for item in replies[1]["result"]["tools"]
                      if item["name"] == "rimkit.list_templates")["inputSchema"]
        self.assertTrue({"references", "mods_config", "set"} <= set(schema["properties"]))

    def test_malformed_json_is_protocol_error_and_stdout_stays_json(self):
        result = subprocess.run([sys.executable, str(SERVER)], input="{\n", text=True,
                                capture_output=True, timeout=20,
                                env={**os.environ, "XDG_CACHE_HOME": tempfile.mkdtemp()})
        self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(result.stdout)["error"]["code"], -32700)

    def test_apply_requires_external_confirmation(self):
        _, replies = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "rimkit.apply",
                        "arguments": {"plan": str(ROOT / "missing.json"),
                                      "allowlist": str(ROOT / "missing-policy.json"),
                                      "ownership": str(ROOT / "missing-owner.json")}}},
        )
        content = replies[0]["result"]["structuredContent"]
        self.assertEqual(content["status"], "approval_required")
        self.assertTrue(content["confirmation_required"])

    def test_path_escape_is_rejected_without_cli(self):
        _, replies = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "rimkit.read_log", "arguments": {"log": "/etc/passwd"}}},
        )
        content = replies[0]["result"]["structuredContent"]
        self.assertEqual(content["status"], "invalid_input")
        self.assertIn("allowlist", content["source_report"]["warnings"][0])

    def test_workflow_blocks_code_and_mutation(self):
        _, replies = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "rimkit.run_workflow", "arguments": {
                 "steps": [{"tool": "rimkit.apply",
                            "arguments": {"plan": str(ROOT / "x"),
                                          "allowlist": str(ROOT / "a"),
                                          "ownership": str(ROOT / "o"),
                                          "confirm": True}}]}}},
        )
        content = replies[0]["result"]["structuredContent"]
        self.assertFalse(content["ok"])
        self.assertEqual(content["result"]["results"][0]["status"], "approval_required")

    def test_workflow_allows_preparation_tool(self):
        _, replies = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "rimkit.run_workflow", "arguments": {
                 "steps": [{"tool": "rimkit.collect_receipt",
                            "arguments": {"request": "workflow fixture",
                                          "task_id": "workflow-fixture"}}]}}},
        )
        content = replies[0]["result"]["structuredContent"]
        self.assertEqual(content["status"], "found")
        self.assertEqual(content["result"]["results"][0]["status"], "collected")

    @STRICT_POSIX
    def test_fixture_plan_dry_run_apply_and_rollback(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            root = Path(name)
            target = root / "owned.txt"
            target.write_text("old")
            owner = root / "owners.json"
            owner.write_text(json.dumps({"files": {"owned.txt": "fixture"}}))
            policy = root / "policy.json"
            policy.write_text(json.dumps({"schema": 1, "workspace": str(root),
                                          "allowed_files": ["owned.txt"],
                                          "forbidden_paths": [], "required_checks": []}))
            plan = root / "plan.json"
            plan.write_text(json.dumps({
                "schema": 1, "workspace": str(root), "owner": "fixture",
                "allowlist": str(policy), "ownership_manifest": str(owner),
                "evidence": ["ev-" + "0" * 64],
                "files": [{"path": "owned.txt",
                           "expected_sha256": hashlib.sha256(b"old").hexdigest(),
                           "content": "new"}]}))
            validated = root / "validated.json"
            report_dir = root / "reports"
            report_dir.mkdir()
            args = {"plan": str(plan), "allowlist": str(policy),
                    "ownership": str(owner), "output": str(validated),
                    "report_dir": str(report_dir)}
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "rimkit.create_plan", "arguments": args}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "rimkit.dry_run", "arguments": {
                     "plan": str(validated), "allowlist": str(policy),
                     "ownership": str(owner), "report_dir": str(report_dir)}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "rimkit.apply", "arguments": {
                     "plan": str(validated), "allowlist": str(policy),
                     "ownership": str(owner), "confirm": True,
                     "confirmation_token": "fixture-host-token-123456"}}},
            ]
            _, replies = self.run_server(*requests)
            self.assertEqual([row["result"]["structuredContent"]["status"]
                              for row in replies], ["validated", "dry_run", "applied"])
            self.assertEqual(target.read_text(), "new")
            applied = replies[-1]["result"]["structuredContent"]["source_report"]
            backup = applied["results"][0]["backup_location"]
            _, rollback = self.run_server(
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "rimkit.rollback",
                            "arguments": {"backup": backup, "confirm": True,
                                          "confirmation_token": "fixture-host-token-123456"}}},
            )
            self.assertEqual(rollback[0]["result"]["structuredContent"]["status"], "rolled_back")
            self.assertEqual(target.read_text(), "old")
