"""rimkit new, rimkit decomp and the template catalog, without the game."""

import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
CATALOG = json.loads((ROOT / "templates/catalog.json").read_text(encoding="utf-8"))

FAKE_ILSPY = """#!/bin/sh
if [ "$1" = --version ]; then echo "ilspycmd 8.2.0"; exit 0; fi
while [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done
mkdir -p "$out/Verse" && echo "public class Pawn {}" > "$out/Verse/Pawn.cs"
echo run >> "$(dirname "$0")/runs"
"""


def run(*argv, env=None):
    return subprocess.run([sys.executable, *map(str, argv)], capture_output=True, text=True,
                          env={**os.environ, **(env or {})}, timeout=60)


class NewModTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def test_csharp_mod_passes_mod_check(self):
        target = self.root / "Glow Lamps"
        result = run(BIN / "rimkit", "new", target, "--package", "me.glowlamps", "--csharp")
        self.assertEqual(result.returncode, 0, result.stderr)
        about = ElementTree.parse(target / "About/About.xml").getroot()
        self.assertEqual(about.findtext("packageId"), "me.glowlamps")
        self.assertEqual(about.findtext("author"), "me")
        self.assertEqual([li.text for li in about.findall("supportedVersions/li")], ["1.6"])
        self.assertEqual(about.findtext("modDependencies/li/packageId"), "brrainz.harmony")
        project = (target / "Source/GlowLamps/GlowLamps.csproj").read_text()
        self.assertIn("<TargetFramework>net472</TargetFramework>", project)
        # MSBuild rejects "--" inside an XML comment (MSB4025); the SDK globs .cs files itself.
        ElementTree.fromstring(project)
        for comment in re.findall(r"<!--(.*?)-->", project, re.S):
            self.assertNotIn("--", comment)
        self.assertNotIn("<Compile", project)
        self.assertIn(".rimkit/build/", (target / ".gitignore").read_text())
        self.assertIn('new Harmony("me.glowlamps")', (target / "Source/GlowLamps/Startup.cs").read_text())
        for folder in ("1.6/Defs", "1.6/Patches", "1.6/Assemblies", ".rimkit"):
            self.assertTrue((target / folder).is_dir(), folder)
        check = run(BIN / "rwcheck", "mod", target)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn("0 warning(s)", check.stdout)

    def test_vanilla_texpath_from_bundles_is_not_a_warning(self):
        game = self.root / "game"
        (game / "Data/Core/Defs").mkdir(parents=True)
        (game / "Data/Core/Defs/Items.xml").write_text(
            "<Defs><ThingDef><graphicData><texPath>Things/Item/Resource/Medicine/MedicineIndustrial"
            "</texPath></graphicData></ThingDef></Defs>")
        target = self.root / "med"
        self.assertEqual(run(BIN / "rimkit", "new", target, "--package", "me.med").returncode, 0)
        (target / "1.6/Defs/Kit.xml").write_text(
            "<Defs><ThingDef><defName>Me_Kit</defName><graphicData>"
            "<texPath>Things/Item/Resource/Medicine/MedicineIndustrial</texPath></graphicData></ThingDef>"
            "<ThingDef><defName>Me_Odd</defName><graphicData><texPath>Things/Nowhere</texPath>"
            "</graphicData></ThingDef></Defs>")
        check = run(BIN / "rwcheck", "mod", target, env={"RIMWORLD_GAME": str(game)})
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertNotIn("MedicineIndustrial", check.stdout)
        self.assertIn("texPath 'Things/Nowhere'", check.stdout)

    def test_log_names_missing_harmony_and_rejects_reflection(self):
        log = self.root / "Player.log"
        log.write_text("RimWorld 1.6.4871 rev598\nCould not resolve type with token 01000012 (from typeref, "
                       "class/assembly HarmonyLib.HarmonyPatch, 0Harmony, Version=2.3.6.0)\n")
        result = run(BIN / "rimkit", "log", log)
        self.assertIn("harmony_missing", result.stdout)
        self.assertIn("Do not replace Harmony calls with reflection", result.stdout)

    def test_xml_only_mod_has_no_csharp(self):
        target = self.root / "xml"
        self.assertEqual(run(BIN / "rimkit", "new", target, "--package", "me.xml", "--name", "XML & More").returncode, 0)
        self.assertFalse((target / "Source").exists())
        self.assertIsNone(ElementTree.parse(target / "About/About.xml").getroot().find("modDependencies"))
        self.assertEqual(ElementTree.parse(target / "About/About.xml").getroot().findtext("name"), "XML & More")

    def test_rejects_bad_package_and_nonempty_folder(self):
        result = run(BIN / "rimkit", "new", self.root / "a", "--package", "nodot")
        self.assertEqual(result.returncode, 1)
        self.assertIn("author.modname", result.stderr)
        (self.root / "b").mkdir()
        (self.root / "b/keep.txt").write_text("mine")
        result = run(BIN / "rimkit", "new", self.root / "b", "--package", "me.b")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(sorted(p.name for p in (self.root / "b").iterdir()), ["keep.txt"])


@unittest.skipIf(os.name == "nt", "the fake ilspycmd is a shell script")
class DecompTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.managed = self.root / "game/Managed"
        self.managed.mkdir(parents=True)
        (self.managed / "Assembly-CSharp.dll").write_bytes(b"dll v1")
        (self.root / "game/Version.txt").write_text("1.6.4871 rev598\r\n")
        self.ilspy = self.root / "tools/ilspycmd"
        self.ilspy.parent.mkdir()
        self.ilspy.write_text(FAKE_ILSPY)
        self.ilspy.chmod(0o755)
        sys.path.insert(0, str(ROOT / "lib"))
        self.addCleanup(sys.path.remove, str(ROOT / "lib"))
        from rimkit import decomp
        self.decomp = decomp

    def make(self, force=False):
        return self.decomp.decompile(self.root / "out", force, ilspy=self.ilspy,
                                     managed=self.managed, game=self.root / "game")

    def runs(self):
        return len((self.ilspy.parent / "runs").read_text().split())

    def test_snapshot_is_pinned_and_reused_until_the_dll_changes(self):
        output, sha, made = self.make()
        self.assertTrue(made)
        self.assertTrue((output / "Assembly-CSharp/Verse/Pawn.cs").is_file())
        self.assertEqual((output / "assembly.sha256").read_text().split()[0], sha)
        self.assertEqual((output / "Version.txt").read_text(), "1.6.4871 rev598\n")
        self.assertEqual((output / "ilspy-version.txt").read_text(), "ilspycmd 8.2.0\n")
        self.assertFalse(self.make()[2])
        self.assertEqual(self.runs(), 1)
        (self.managed / "Assembly-CSharp.dll").write_bytes(b"dll v2")
        _, new_sha, made = self.make()
        self.assertTrue(made)
        self.assertNotEqual(new_sha, sha)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["game", "out", "tools"])

    def test_failed_decompile_keeps_the_old_snapshot(self):
        output, sha, _ = self.make()
        self.ilspy.write_text("#!/bin/sh\necho broken >&2\nexit 3\n")
        with self.assertRaisesRegex(ValueError, "broken"):
            self.make(force=True)
        self.assertEqual((output / "assembly.sha256").read_text().split()[0], sha)
        self.assertTrue((output / "Assembly-CSharp/Verse/Pawn.cs").is_file())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["game", "out", "tools"])


class CatalogTests(unittest.TestCase):
    def test_every_template_file_has_a_route_and_parses(self):
        files = {entry["file"] for entry in CATALOG["templates"].values()}
        on_disk = {p.name for p in (ROOT / "templates").iterdir() if p.suffix in (".cs", ".xml")}
        self.assertEqual(files, on_disk)
        for task, entry in CATALOG["templates"].items():
            with self.subTest(task=task):
                text = (ROOT / "templates" / entry["file"]).read_text(encoding="utf-8")
                for token in entry["adapt"].values():
                    self.assertIn(token, text)
                if entry["file"].endswith(".xml"):
                    root = ElementTree.fromstring(text.encode("utf-8"))
                    expected = {"def": "Defs", "patch": "Patch", "language": "LanguageData"}[entry["xml"]]
                    self.assertEqual(root.tag, expected)
                else:
                    self.assertIn("namespace MyMod", text)

    def test_language_templates_route_without_a_profile(self):
        result = run(BIN / "rwtemplates.py", "translation-keyed", "--version", "1.6", "--set", "prefix=Glow")
        self.assertEqual(result.returncode, 0, result.stderr)
        route = json.loads(result.stdout)
        self.assertEqual(route["required_checks"], [])
        self.assertIn("<Glow_Greeting>", route["content"])


if __name__ == "__main__":
    unittest.main()


class DispatcherTests(unittest.TestCase):
    def test_lists_every_command(self):
        result = run(BIN / "rimkit")
        self.assertEqual(result.returncode, 2)
        sys.path.insert(0, str(ROOT / "lib"))
        self.addCleanup(sys.path.remove, str(ROOT / "lib"))
        from rimkit.cli import COMMANDS
        for name, (module, _, _) in COMMANDS.items():
            self.assertIn(f"  {name} ", result.stdout)
            self.assertTrue((ROOT / "lib/rimkit" / f"{module}.py").is_file(), module)
        self.assertEqual(run(BIN / "rimkit", "--help").returncode, 0)

    def test_unknown_command(self):
        result = run(BIN / "rimkit", "fnid", "Pawn")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown command 'fnid'", result.stderr)

    def test_new_and_old_names_run_the_same_code(self):
        with tempfile.TemporaryDirectory() as folder:
            mod = Path(folder) / "m"
            self.assertEqual(run(BIN / "rimkit", "new", mod, "--package", "me.m").returncode, 0)
            new = run(BIN / "rimkit", "check", "mod", mod)
            old = run(BIN / "rwcheck", "mod", mod)
            self.assertEqual((new.returncode, new.stdout), (old.returncode, old.stdout))
            self.assertIn("Next: rimkit test", new.stdout)
            auto = run(BIN / "rimkit", "check", mod / "About/About.xml")
            self.assertNotIn("unknown command", auto.stderr)
        game = run(BIN / "rimkit", "env", "game", env={"RIMWORLD_GAME": str(ROOT)})
        self.assertEqual(game.stdout.strip(), str(ROOT))
        self.assertEqual(run(BIN / "rwenv.py", "game", env={"RIMWORLD_GAME": str(ROOT)}).stdout, game.stdout)

    def test_subcommand_in_front_is_added_once(self):
        for argv in (("trace",), ("trace", "trace")):
            result = run(BIN / "rimkit", *argv)
            self.assertEqual(result.returncode, 2)
            self.assertIn("usage: rimkit trace MOD TERM", result.stderr)

    def test_old_module_names_still_import(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import rwenv, rwjson; "
                "from rimkit import env, report; print(rwenv is env and rwjson is report)")
        result = run("-c", code, BIN)
        self.assertEqual(result.stdout.strip(), "True", result.stderr)
