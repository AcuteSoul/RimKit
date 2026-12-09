import hashlib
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
VALIDATOR = ROOT / "bin/rimrelease.py"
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


class ReleaseTests(unittest.TestCase):
    def make_package(self, parent, package_id="author.mod"):
        package = parent / "Package"
        (package / "About").mkdir(parents=True)
        (package / "1.6" / "Assemblies").mkdir(parents=True)
        (package / "About" / "About.xml").write_text(
            f"""<ModMetaData><name>Fixture</name><author>Author</author>
<packageId>{package_id}</packageId><description>Fixture package</description>
<supportedVersions><li>1.6</li></supportedVersions></ModMetaData>""",
            encoding="utf-8")
        (package / "1.6" / "Assemblies" / "Fixture.dll").write_bytes(b"dll")
        return package

    def check(self, package, *extra):
        return subprocess.run(
            ["python3", str(VALIDATOR), "check", str(package), "--json", *extra],
            text=True, capture_output=True, check=False)

    def report(self, package, *extra):
        result = self.check(package, *extra)
        return result, json.loads(result.stdout)

    def test_valid_package_and_deterministic_manifest(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            package = self.make_package(Path(name))
            first = Path(name) / "one.json"
            second = Path(name) / "two.json"
            result, report = self.report(package, "--manifest", str(first))
            self.assertEqual(result.returncode, 0)
            self.assertEqual(report["status"], "checked")
            self.assertEqual(report["files"], sorted(report["files"], key=lambda row: row["path"]))
            self.assertEqual(first.read_bytes(), first.read_bytes())
            self.check(package, "--manifest", str(second))
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_metadata_and_layout_failures(self):
        cases = []
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            base = Path(name)
            package = self.make_package(base)
            (package / "About" / "About.xml").unlink()
            cases.append(("missing About", package, "About/About.xml"))
            package = self.make_package(base / "invalid")
            about = package / "About" / "About.xml"
            about.write_text(about.read_text().replace("author.mod", "invalid"), encoding="utf-8")
            cases.append(("invalid ID", package, "invalid format"))
            package = self.make_package(base / "version")
            about = package / "About" / "About.xml"
            about.write_text(about.read_text().replace("<li>1.6</li>", "<li>1.5</li>"), encoding="utf-8")
            cases.append(("version", package, "does not contain 1.6"))
            package = self.make_package(base / "folders")
            (package / "LoadFolders.xml").write_text("<loadFolders><v1.6><li>missing</li></v1.6>", encoding="utf-8")
            cases.append(("folders", package, "not well-formed"))
            package = self.make_package(base / "no-version")
            for path in sorted((package / "1.6").rglob("*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            (package / "1.6").rmdir()
            cases.append(("versioned", package, "versioned folder"))
            for _, candidate, expected in cases:
                result, report = self.report(candidate)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(any(expected in error for error in report.get("errors", [])))

    def test_files_dlls_symlink_and_read_only(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            package = self.make_package(Path(name))
            before = {path.relative_to(package): hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in package.rglob("*") if path.is_file()}
            (package / "1.6" / "Assemblies" / "Other.dll").write_bytes(b"other")
            (package / "1.6" / "Assemblies" / "bad.pdb").write_bytes(b"pdb")
            (package / "notes.cs").write_text("source", encoding="utf-8")
            result, report = self.report(package)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("1.6/Assemblies/bad.pdb", report["unexpected_files"])
            self.assertIn("notes.cs", report["unexpected_files"])
            self.assertEqual(before[Path("About/About.xml")],
                             hashlib.sha256((package / "About/About.xml").read_bytes()).hexdigest())
            outside = Path(name) / "outside.txt"
            outside.write_text("outside", encoding="utf-8")
            os.symlink(outside, package / "escape")
            result, report = self.report(package)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(any("symlink" in error for error in report["errors"]))

    def test_languages_pass_and_source_folder_names_stage(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            package = self.make_package(Path(name))
            keyed = package / "Languages/English/Keyed/Texts.xml"
            keyed.parent.mkdir(parents=True)
            keyed.write_text("<LanguageData />", encoding="utf-8")
            result, report = self.report(package)
            self.assertEqual(result.returncode, 0, report)
            (package / "Source/Fixture").mkdir(parents=True)
            (package / "Source/Fixture/Mod.cs").write_text("class A {}", encoding="utf-8")
            result, report = self.report(package)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(any("next: rimkit stage" in error for error in report["errors"]))

    def test_diff_added_removed_and_changed(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            root = Path(name)
            previous = self.make_package(root / "previous")
            current = self.make_package(root / "current")
            (current / "1.6" / "Assemblies" / "Fixture.dll").write_bytes(b"changed")
            (previous / "1.6" / "removed.txt").write_text("old", encoding="utf-8")
            (current / "1.6" / "added.txt").write_text("new", encoding="utf-8")
            result, report = self.report(current, "--previous", str(previous))
            self.assertEqual(result.returncode, 0)
            self.assertIn("1.6/added.txt", report["diff"]["added"])
            self.assertIn("1.6/removed.txt", report["diff"]["removed"])
            self.assertIn("1.6/Assemblies/Fixture.dll", report["diff"]["changed"])
            self.assertIn("1.6/Assemblies/Fixture.dll", report["diff"]["dll_hash_changes"])
            self.assertEqual(report["diff"]["metadata_changes"], {})

    def test_duplicate_package_metadata_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            package = self.make_package(Path(name))
            duplicate = package / "1.6" / "About"
            duplicate.mkdir()
            duplicate.joinpath("About.xml").write_text(
                (package / "About" / "About.xml").read_text(), encoding="utf-8")
            result, report = self.report(package)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(any("duplicate package metadata" in error
                                for error in report["errors"]))

    def test_mcp_check_release_is_read_only(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as name:
            package = self.make_package(Path(name))
            before = sorted(path.relative_to(package).as_posix() for path in package.rglob("*"))
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-11-25"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "rimkit.check_release",
                            "arguments": {"package": str(package)}}},
            ]
            result = subprocess.run(
                [sys.executable, str(SERVER)], input="\n".join(json.dumps(item) for item in requests) + "\n",
                text=True, capture_output=True,
                env={**os.environ, "XDG_CACHE_HOME": tempfile.mkdtemp()})
            self.assertEqual(result.returncode, 0, result.stderr)
            replies = [json.loads(line) for line in result.stdout.splitlines()]
            names = {tool["name"] for tool in json.loads(result.stdout.splitlines()[1])["result"]["tools"]}
            self.assertIn("rimkit.check_release", names)
            content = replies[2]["result"]["structuredContent"]
            self.assertEqual(content["status"], "checked")
            self.assertFalse(content["mutating"])
            self.assertEqual(before, sorted(path.relative_to(package).as_posix() for path in package.rglob("*")))
