import json
import os
from pathlib import Path
import shutil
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

    def run_rimkit(self, command, *args, env=None):
        return subprocess.run(
            [sys.executable, str(ROOT / "bin/rimkit"), command, *map(str, args)],
            env={**os.environ, **(env or {})},
            text=True, capture_output=True, check=False)

    def compile_fixture(self, directory, source):
        dotnet = os.environ.get("RIMKIT_DOTNET") or shutil.which("dotnet")
        listed = subprocess.run([dotnet, "--list-sdks"], text=True, capture_output=True) if dotnet else None
        if listed is None or not any(line.startswith("8.") for line in listed.stdout.splitlines()):
            self.skipTest("requires .NET SDK 8")
        directory.mkdir()
        (directory / "Fixture.csproj").write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
            '<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>')
        (directory / "Demo.cs").write_text(source)
        proc = subprocess.run([dotnet, "build", "--nologo", "-v", "q", "-o", "out"],
                              cwd=directory, text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return directory / "out/Fixture.dll"

    def test_virtual_and_interface_callers_with_overloads_and_stale_index(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            root = Path(name)
            dll = self.compile_fixture(root / "relations", """
                namespace Demo;
                public interface IWorker { void Work(int n); }
                public class Base : IWorker {
                    public virtual void Work(int n) {}
                    public void Work(string s) {}
                }
                public class Child : Base {
                    public override void Work(int n) {}
                    public void Bypass() => base.Work(1);
                }
                public class Caller {
                    public void ByBase(Base x) => x.Work(1);
                    public void ByInterface(IWorker x) => x.Work(1);
                    public void WrongOverload(Base x) => x.Work("x");
                }
                """)
            index = root / "index.json"
            request = json.dumps({"assemblies": [str(dll)], "output": str(index)})
            env = {"XDG_CACHE_HOME": str(root / "cache"), "RIMKIT_INDEX_FILE": str(index)}
            for state in ("indexed", "reused"):
                result = self.run_rimkit("index", "index_build", "--request", request, env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["inputs"][0]["state"], state)
            result = self.run_rimkit("find", "Child.Work(int)", "--callers", "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = json.loads(result.stdout)["results"]
            self.assertEqual({row["from"]["member"] for row in rows}, {"ByBase", "ByInterface"})
            self.assertEqual({row["status"] for row in rows}, {"possible"})
            result = self.run_rimkit("find", "IWorker.Work", "--implementations", "--index", index, "--json")
            self.assertEqual({row["from"]["type"] for row in json.loads(result.stdout)["results"]},
                             {"Demo.Base", "Demo.Child"})
            result = self.run_rimkit("find", "Caller.ByBase", "--callees", "--json", env=env)
            rows = json.loads(result.stdout)["results"]
            self.assertEqual({row["status"] for row in rows}, {"exact", "possible"})
            dll.write_bytes(dll.read_bytes() + b"changed")
            result = self.run_rimkit("find", "Child.Work", "--callers", "--index", index, "--json")
            report = json.loads(result.stdout)
            self.assertEqual(report["status"], "stale_index")
            self.assertEqual(report["inputs"][0]["state"], "changed")
            self.assertFalse(any("kind" in row for row in report["results"]))

    def test_mod_diff_reports_api_xml_and_save_changes(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            root = Path(name)
            env = {"XDG_CACHE_HOME": str(root / "cache")}
            for version, method_type, key in (("old", "int", "oldKey"), ("new", "string", "newKey")):
                dll = self.compile_fixture(root / version, f"""
                    namespace Demo;
                    public class Worker {{
                        public void Work({method_type} x) {{}}
                        public void ExposeData() {{ int n = 0; Scribe_Values.Look(ref n, "{key}"); }}
                    }}
                    internal class Scribe_Values {{ internal static void Look(ref int n, string key) {{}} }}
                    """)
                mod = root / version
                (mod / "Assemblies").mkdir()
                dll.rename(mod / "Assemblies/Fixture.dll")
                (mod / "Defs").mkdir()
                (mod / "Defs/Thing.xml").write_text(
                    f"<Defs><ThingDef><defName>{version}Thing</defName></ThingDef></Defs>")
            result = self.run_rimkit("diff", "mod", root / "old", root / "new", "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = json.loads(result.stdout)["results"]
            self.assertTrue(any(row["kind"] == "pe_api" and row["change"] == "removed"
                                and "Work(System.Int32)" in row["key"] for row in rows))
            self.assertTrue(any(row["kind"] == "def_xml" and row["change"] == "removed"
                                and "migration_risk" in row for row in rows))
            self.assertTrue(any(row["change"] == "removed_save_key" and row["key"] == "oldKey"
                                and "migration_risk" in row for row in rows))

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
