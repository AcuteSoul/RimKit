"""The default path for small models: small prompt, small MCP toolset, one
written-down way of working whose commands exist, and the notes helper."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
SERVER = BIN / "rimkit-mcp"
LIB = ROOT / "lib/rimkit"
sys.path.insert(0, str(ROOT / "lib"))
from rimkit.cli import COMMANDS  # noqa: E402

PROMPTS = [ROOT / "AGENTS.md", *sorted((ROOT / "oc-home/opencode/agents").glob("*.md")), BIN / "rimcode"]


def mcp(toolset, *requests):
    env = {**os.environ, "XDG_CACHE_HOME": tempfile.mkdtemp(), "RIMKIT_MCP_TOOLSET": toolset}
    result = subprocess.run([sys.executable, str(SERVER)], input="".join(json.dumps(r) + "\n" for r in requests),
                            text=True, capture_output=True, timeout=30, env=env)
    return [json.loads(line) for line in result.stdout.splitlines()]


def handshake(toolset):
    replies = mcp(toolset,
                  {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                              "clientInfo": {"name": "test", "version": "1"}}},
                  {"jsonrpc": "2.0", "method": "notifications/initialized"},
                  {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert [r["id"] for r in replies] == [1, 2], replies
    return replies[1]["result"]["tools"]


def model_bytes(tools):
    return sum(len(json.dumps({k: t[k] for k in ("name", "description", "inputSchema")})) for t in tools)


class ToolsetTests(unittest.TestCase):
    def test_lookup_is_default_small_and_read_only(self):
        tools = handshake("")
        names = [t["name"] for t in tools]
        self.assertEqual(len(names), 11)
        self.assertIn("rimkit.find_type", names)
        self.assertIn("rimkit.find_def", names)
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))
        self.assertLess(len(json.dumps(tools)), 15 * 1024)
        self.assertLess(model_bytes(tools), 8 * 1024)
        descriptions = [t["description"] for t in tools]
        self.assertEqual(len(set(descriptions)), len(descriptions), "each tool needs its own description")

    def test_work_and_full(self):
        work = {t["name"] for t in handshake("work")}
        self.assertTrue({"rimkit.build", "rimkit.stage", "rimkit.test"} <= work)
        self.assertNotIn("rimkit.apply", work)
        full = {t["name"] for t in handshake("full")}
        self.assertTrue({"rimkit.apply", "rimkit.create_plan", "rimkit.run_workflow"} <= full)

    def test_tool_outside_toolset_names_the_toolset(self):
        reply = mcp("lookup", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "rimkit.apply", "arguments": {}}})[0]
        self.assertEqual(reply["error"]["code"], -32602)
        self.assertIn("RIMKIT_MCP_TOOLSET", reply["error"]["data"]["hint"])

    def test_find_type_name_cannot_be_an_option(self):
        reply = mcp("lookup", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "rimkit.find_type", "arguments": {"name": "--all"}}})[0]
        content = reply["result"]["structuredContent"]
        self.assertEqual(content["status"], "invalid_input")

    def test_text_content_does_not_repeat_the_report(self):
        reply = mcp("lookup", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "rimkit.find_type", "arguments": {"name": "NeverExistingType"}}})[0]
        text = json.loads(reply["result"]["content"][0]["text"])
        self.assertNotIn("source_report", text)
        self.assertIn("result", text)
        content = reply["result"]["structuredContent"]
        report_path = Path(content["report_path"])
        self.assertEqual(__import__("hashlib").sha256(report_path.read_bytes()).hexdigest(), content["report_id"])


class ClientExampleTests(unittest.TestCase):
    def test_examples_start_the_stdio_server(self):
        folder = ROOT / "docs/mcp-clients"
        commands = [json.loads((folder / "claude-code.mcp.json").read_text())["mcpServers"]["rimkit"]["command"],
                    json.loads((folder / "cursor.mcp.json").read_text())["mcpServers"]["rimkit"]["command"],
                    tomllib.loads((folder / "codex.config.toml").read_text())["mcp_servers"]["rimkit"]["command"]]
        for command in commands:
            self.assertTrue(command.endswith("/bin/rimkit-mcp"), command)
        self.assertTrue(handshake("lookup"))

    def test_opencode_config(self):
        config = json.loads((ROOT / "oc-home/opencode/opencode.json").read_text())
        self.assertIn("{env:RIMKIT_NOTES_FILE}", config["instructions"])
        self.assertEqual(config["mcp"]["rimkit"]["environment"]["RIMKIT_MCP_TOOLSET"], "{env:RIMKIT_MCP_TOOLSET}")
        edit = config["permission"]["edit"]
        for name in ("RIMKIT_ROOT", "RIMKIT_DECOMP", "RIMKIT_PROTECT_GAME",
                     "RIMKIT_PROTECT_WORKSHOP", "RIMKIT_PROTECT_DATA"):
            self.assertEqual(edit[f"{{env:{name}}}/**"], "deny")
        rimcode = (BIN / "rimcode").read_text()
        for name in ("RIMKIT_MODEL", "RIMKIT_LLM_URL", "RIMKIT_MCP_TOOLSET", "RIMKIT_PROTECT_"):
            self.assertIn(name, rimcode)


class PromptTests(unittest.TestCase):
    def test_prompts_stay_small(self):
        always = (ROOT / "AGENTS.md").read_text() + (ROOT / "oc-home/opencode/agents/rimmod.md").read_text()
        self.assertLess(len(always), 5000)

    def test_way_of_working_is_written_once(self):
        numbered = re.compile(r"^\d+\. ", re.M)
        for path in PROMPTS[1:]:
            self.assertIsNone(numbered.search(path.read_text()), f"{path} repeats the steps of AGENTS.md")

    def test_every_command_in_the_prompts_exists_with_its_options(self):
        tools = {p.name for p in BIN.iterdir() if p.is_file()}
        checked = 0
        for path in PROMPTS + [ROOT / "docs/agent-workflow.md"]:
            for snippet in re.findall(r"`([^`\n]+)`", path.read_text()):
                words = snippet.split()
                if not words or words[0] not in tools:
                    continue
                source = (BIN / words[0]).read_text()
                shim = re.search(r'run_module\("(\w+)"', source)
                if shim:  # an old name: check the options of the module it runs
                    source = (LIB / f"{shim.group(1)}.py").read_text()
                if words[0] == "rimkit":
                    if len(words) > 1 and not words[1].startswith(("-", '"', "<")):
                        self.assertIn(words[1], COMMANDS, f"{path.name}: {snippet}")
                        module, _, _ = COMMANDS[words[1]]
                        source = (LIB / f"{module}.py").read_text()
                        if words[1] == "check":
                            source += (LIB / "notes.py").read_text()
                for word in words[1:]:
                    option = re.match(r"(--?[A-Za-z][\w-]*)", word)
                    if option and word not in ("-",):
                        self.assertIn(option.group(1), source, f"{path.name}: {snippet}")
                checked += 1
        self.assertGreater(checked, 20)

    def test_bare_tool_names_in_prompts_are_real(self):
        tools = {p.name for p in BIN.iterdir() if p.is_file()}
        for path in PROMPTS:
            for name in re.findall(r"`((?:rw|rim)[a-z-]+(?:\.py)?)\b", path.read_text()):
                if name.startswith("rimmod"):
                    continue  # agent names
                self.assertIn(name, tools, f"{path.name}: {name}")


class NotesTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.mod = Path(scratch.name) / "MyMod"
        (self.mod / "About").mkdir(parents=True)
        (self.mod / "About/About.xml").write_text("<ModMetaData><packageId>me.mod</packageId></ModMetaData>")
        (self.mod / "Patches").mkdir()

    def rimkit(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(BIN / "rimkit"), *args], cwd=cwd or self.mod / "Patches",
                              text=True, capture_output=True, timeout=60)

    def test_notes_live_in_the_mod_and_are_not_repeated(self):
        self.assertEqual(self.rimkit("note", "Core/Defs/X.xml:3 X has no stackLimit").returncode, 0)
        self.rimkit("note", "Core/Defs/X.xml:3 X has no stackLimit")
        self.rimkit("note", "open: does X inherit from BaseItem?")
        notes = (self.mod / ".rimkit/notes.md").read_text()
        self.assertEqual(notes.count("stackLimit"), 1)
        self.assertIn("BaseItem", self.rimkit("notes").stdout)
        self.assertEqual((self.mod / ".rimkit/.gitignore").read_text(), "*\n")
        source = self.mod / "Patches/One.xml"
        source.write_text("<Patch/>")
        self.assertEqual(self.rimkit("note", "--source", "One.xml", "empty patch").returncode, 0)
        self.assertIn("[source unchanged: Patches/One.xml]", self.rimkit("notes", "--brief").stdout)
        source.write_text("<Patch>changed</Patch>")
        brief = self.rimkit("notes", "--brief", "--limit", "60").stdout
        self.assertIn("[STALE: Patches/One.xml]", brief)
        self.assertLessEqual(len(brief.encode()), 60)
        self.rimkit("notes", "--clear")
        self.assertFalse((self.mod / ".rimkit/notes.md").exists())

    def test_check_reports_broken_xml_and_skips_other_files(self):
        broken = self.mod / "Patches/Broken.xml"
        broken.write_text("<Patch><Operation")
        texture = self.mod / "Patches/readme.txt"
        texture.write_text("x")
        result = self.rimkit("check", "--json", str(broken), str(texture))
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 1)
        rows = {Path(r["path"]).name: r for r in report["results"]}
        self.assertIn("not well-formed", rows["Broken.xml"]["problems"][0])
        self.assertEqual(rows["readme.txt"]["status"], "skipped")

    def test_check_compiles_a_cs_file_with_its_project_folder(self):
        from rimkit import notes
        project = self.mod / "Source/Fixture"
        (project / "obj").mkdir(parents=True)
        (project / "Fixture.csproj").write_text("<Project />")
        (project / "obj/Generated.csproj").write_text("<Project />")
        (project / "Logic").mkdir()
        (project / "Logic/Calc.cs").write_text("class Calc {}")
        self.assertEqual(notes.check_argv(project / "Logic/Calc.cs"), ["cs", str(project)])
        self.assertEqual(notes.mod_projects(self.mod), [project])
        loose = self.mod / "Loose.cs"
        loose.write_text("class Loose {}")
        self.assertEqual(notes.check_argv(loose), ["cs", str(self.mod)])

    def test_check_without_paths_outside_git_says_what_to_pass(self):
        result = self.rimkit("check", cwd=self.mod)
        if result.returncode == 2 and "not a Git folder" in result.stderr:
            return
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
