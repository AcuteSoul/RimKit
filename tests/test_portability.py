"""Windows support: locks, the running-game check, directory publishing and rimcode."""

from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import rwenv  # noqa: E402
import rwstage  # noqa: E402


def environment(platform, game):
    return rwenv.Environment.from_environ({"RIMWORLD_GAME": str(game), "HOME": str(game)}, platform)


class LockTests(unittest.TestCase):
    def test_second_non_blocking_holder_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sub/.lock"
            with rwenv.file_lock(path):
                code = ("import sys; sys.path.insert(0, sys.argv[1]); import rwenv\n"
                        "try:\n"
                        "    with rwenv.file_lock(sys.argv[2], blocking=False): sys.exit(0)\n"
                        "except BlockingIOError: sys.exit(3)\n")
                held = subprocess.run([sys.executable, "-c", code, str(ROOT / "bin"), str(path)])
                self.assertEqual(held.returncode, 3)
            free = subprocess.run([sys.executable, "-c", code, str(ROOT / "bin"), str(path)])
            self.assertEqual(free.returncode, 0)


class GameRunningTests(unittest.TestCase):
    def check(self, platform, returncode, stdout=""):
        with tempfile.TemporaryDirectory() as folder:
            env = environment(platform, Path(folder))
            result = subprocess.CompletedProcess([], returncode, stdout, "")
            with mock.patch.object(rwenv.subprocess, "run", return_value=result) as run:
                return rwenv.game_running(env), run.call_args.args[0]

    def test_windows_reads_tasklist(self):
        listed = '"RimWorldWin64.exe","4242","Console","1","1,200,000 K"\n'
        running, argv = self.check("win32", 0, listed)
        self.assertTrue(running)
        self.assertEqual(argv[0], "tasklist")
        self.assertIn("IMAGENAME eq RimWorldWin64.exe", argv)
        absent = "INFO: No tasks are running which match the specified criteria.\n"
        self.assertFalse(self.check("win32", 0, absent)[0])

    def test_linux_uses_exact_process_name(self):
        running, argv = self.check("linux", 1)
        self.assertFalse(running)
        self.assertEqual(argv, ["pgrep", "-x", "RimWorldLinux"])
        self.assertTrue(self.check("linux", 0)[0])

    def test_unknown_answer_is_an_error(self):
        with self.assertRaises(ValueError):
            self.check("linux", 2)
        with self.assertRaises(ValueError):
            self.check("win32", 1)


class PublishTests(unittest.TestCase):
    def test_fallback_rename_never_replaces(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(rwstage, "_renameat2", return_value=None):
            pending, output = Path(folder) / "pending", Path(folder) / "output"
            pending.mkdir()
            (pending / "About").mkdir()
            rwstage.rename_no_replace(pending, output)
            self.assertTrue((output / "About").is_dir())
            pending.mkdir()
            output_before = sorted(p.name for p in output.iterdir())
            with self.assertRaises(FileExistsError):
                rwstage.rename_no_replace(pending, output)
            self.assertEqual(sorted(p.name for p in output.iterdir()), output_before)

    @unittest.skipUnless(sys.platform.startswith("linux"), "renameat2 is Linux only")
    def test_linux_refuses_an_empty_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            pending, output = Path(folder) / "pending", Path(folder) / "output"
            pending.mkdir()
            output.mkdir()
            with self.assertRaises(FileExistsError):
                rwstage.rename_no_replace(pending, output)


class RimcodeTests(unittest.TestCase):
    def setUp(self):
        loader = SourceFileLoader("rimcode_module", str(ROOT / "bin/rimcode"))
        self.rimcode = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(self.rimcode)

    def test_shims_cover_every_python_command(self):
        names = {path.name for path in self.rimcode.python_commands()}
        self.assertTrue({"rwfind", "rwcheck", "rwlog", "rwtest", "rimkit", "rimkit-mcp",
                         "rwbuild.py", "rwtemplates.py", "rimtrace.py"} <= names)
        self.assertFalse(any(name.endswith(".cmd") for name in names))
        with tempfile.TemporaryDirectory() as folder:
            shims = self.rimcode.write_shims(Path(folder))
            text = (shims / "rwfind").read_bytes()
            self.assertTrue(text.startswith(b"#!/bin/sh\nexec "))
            self.assertNotIn(b"\r", text)
            self.assertNotIn(b"\\", text)
            self.assertIn(b"/bin/rwfind\" \"$@\"", text)

    def test_environment_is_exported(self):
        keep = dict(os.environ)
        try:
            with tempfile.TemporaryDirectory() as folder:
                os.environ.update({"RIMWORLD_GAME": folder, "RIMKIT_SCRATCH": folder})
                self.rimcode.prepare_environment()
                self.assertEqual(os.environ["RIMKIT_PYTHON"], sys.executable)
                self.assertEqual(os.environ["RIMKIT_PROTECT_GAME"], os.path.realpath(folder))
                self.assertEqual(os.environ["PYTHONUTF8"], "1")
                self.assertIn(str(ROOT / "bin"), os.environ["PATH"].split(os.pathsep))
        finally:
            os.environ.clear()
            os.environ.update(keep)


class McpPathTests(unittest.TestCase):
    def test_windows_paths_are_checked_against_the_allowlist(self):
        loader = SourceFileLoader("rimkit_mcp_module", str(ROOT / "bin/rimkit-mcp"))
        server = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(server)
        for value in ("C:\\Users\\me\\Player.log", "logs\\Player.log", "./Player.log", "/tmp/Player.log"):
            self.assertTrue(server.looks_like_path(value), value)
        for value in ("brrainz.harmony", "Verse.Thing", "Player.log"):
            self.assertFalse(server.looks_like_path(value), value)


class LauncherTests(unittest.TestCase):
    def test_cmd_launchers_match_commands(self):
        for launcher in (ROOT / "bin").glob("*.cmd"):
            script = launcher.with_suffix("")
            self.assertTrue(script.is_file(), launcher)
            text = launcher.read_text(encoding="utf-8")
            self.assertIn(f'"%~dp0{script.name}"', text)


if __name__ == "__main__":
    unittest.main()
