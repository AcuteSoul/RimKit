import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


# These tests call strict-layer and index tools, which only the full toolset lists.
os.environ["RIMKIT_MCP_TOOLSET"] = "full"


ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "bin/rimkit-index.py"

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


class IndexToolTests(unittest.TestCase):
    def run_index(self, command, request):
        return subprocess.run(
            ["python3", str(INDEX), command, "--request", json.dumps(request)],
            text=True, capture_output=True, check=False)

    def test_def_links_preserve_resolution_states_and_provenance(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            root = Path(name)
            (root / "Defs").mkdir()
            source = root / "Defs/Test.xml"
            source.write_text(
                '<Defs><ThingDef Name="Parent" Abstract="True"><class>Fixture.Parent</class>'
                '<stackLimit>10</stackLimit></ThingDef>'
                '<ThingDef ParentName="Parent"><defName>Child</defName></ThingDef>'
                '<ThingDef><defName>Dup</defName></ThingDef>'
                '<ThingDef><defName>Dup</defName></ThingDef></Defs>')
            result = self.run_index("find_def_links", {
                "roots": [str(root)], "known_types": ["Fixture.Parent"],
                "known_members": [{"member_kind": "field", "type": "Fixture.Parent",
                                   "member": "stackLimit"}]})
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            rows = report["results"]
            self.assertIn("exact", {row["status"] for row in rows})
            self.assertIn("inferred", {row["status"] for row in rows})
            self.assertIn("ambiguous", {row["status"] for row in rows})
            self.assertTrue(all(row["evidence_id"].startswith("ev-") for row in rows))
            self.assertTrue(all(row["source_path"] == str(source) for row in rows))

    def test_context_pack_deduplicates_and_rejects_unproven_relations(self):
        result = self.run_index("build_context_pack", {
            "query": "Fixture", "max_bytes": 10000,
            "items": [{"priority": 1, "evidence_id": "ev-a", "source_path": "/x",
                       "line_range": [1, 1]}] * 2,
            "relations": [{"kind": "calls"}, {"kind": "calls", "evidence_id": "ev-b"}]})
        self.assertEqual(result.returncode, 0, result.stderr)
        pack = json.loads(result.stdout)["pack"]
        self.assertEqual(pack["returned"], 1)
        self.assertEqual(len(pack["relations"]), 1)
        self.assertTrue(pack["unknowns"])

    def test_mcp_lists_all_index_tools(self):
        requests = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-11-25"}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list",
                        "params": {}}),
        ]) + "\n"
        result = subprocess.run([sys.executable, str(ROOT / "bin/rimkit-mcp")], input=requests,
                                text=True, capture_output=True,
                                env={**os.environ, "XDG_CACHE_HOME": tempfile.mkdtemp()})
        self.assertEqual(result.returncode, 0, result.stderr)
        tools = json.loads(result.stdout.splitlines()[1])["result"]["tools"]
        names = {tool["name"] for tool in tools}
        expected = {"rimkit.index_build", "rimkit.index_status",
                    "rimkit.graph_query", "rimkit.find_def_links",
                    "rimkit.find_il_edges", "rimkit.patch_history",
                    "rimkit.search_local_examples", "rimkit.build_context_pack"}
        self.assertTrue(expected <= names)
        self.assertTrue(all(next(tool for tool in tools if tool["name"] == name)
                            ["annotations"]["readOnlyHint"] for name in expected))
