"""Resolution order of external tools and scratch roots in bin/rwenv.py."""

import json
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


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


class EnvTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root / "home"
        self.path_dir = self.root / "path"
        self.path_dir.mkdir()

    def environ(self, **extra):
        base = {"HOME": str(self.home), "PATH": str(self.path_dir)}
        return mock.patch.dict(os.environ, {**base, **extra}, clear=True)

    def test_explicit_variables_win(self):
        executable(self.home / ".dotnet/dotnet")
        with self.environ(RIMKIT_DOTNET="/opt/sdk/dotnet", RIMKIT_ILSPYCMD="/opt/ilspy"):
            self.assertEqual(rwenv.dotnet(), "/opt/sdk/dotnet")
            self.assertEqual(rwenv.ilspycmd(), Path("/opt/ilspy"))

    def test_home_dotnet_before_path(self):
        legacy = executable(self.home / ".dotnet/dotnet")
        executable(self.path_dir / "dotnet")
        with self.environ():
            self.assertEqual(rwenv.dotnet(), str(legacy))
            self.assertEqual(rwenv.dotnet_root(), str(legacy.parent.resolve()))

    def test_path_fallback(self):
        on_path = executable(self.path_dir / "dotnet")
        tool = executable(self.path_dir / "ilspycmd")
        with self.environ():
            self.assertEqual(rwenv.dotnet(), str(on_path))
            self.assertEqual(rwenv.ilspycmd(), tool)
            self.assertEqual(rwenv.ilspy_env()["DOTNET_ROOT"], str(self.path_dir.resolve()))

    def test_missing_tools_name_legacy_location(self):
        with self.environ():
            self.assertEqual(rwenv.dotnet(), str(self.home / ".dotnet/dotnet"))
            self.assertEqual(rwenv.ilspycmd(), self.home / ".dotnet/tools/ilspycmd")

    def test_scratch_root_variable_and_creation(self):
        target = self.root / "scratch/rimkit"
        with self.environ(RIMKIT_SCRATCH=str(target)):
            self.assertEqual(rwenv.scratch_root(create=True), target)
        self.assertTrue(target.is_dir())
        with self.environ():
            self.assertEqual(rwenv.scratch_root(), Path("/tmp/opencode/rimkit"))

    def test_mcp_accepts_paths_under_rimkit_scratch(self):
        scratch = self.root / "evidence"
        report = scratch / "rwlog-input.log"
        report.parent.mkdir()
        report.write_text("")
        outside = self.root / "outside.log"
        outside.write_text("")
        calls = [{"jsonrpc": "2.0", "id": index, "method": "tools/call",
                  "params": {"name": "rimkit.read_log", "arguments": {"log": str(path)}}}
                 for index, path in enumerate((report, outside), 1)]
        result = subprocess.run(
            [str(ROOT / "bin/rimkit-mcp")], text=True, capture_output=True, timeout=60,
            input="\n".join(json.dumps(call) for call in calls) + "\n",
            env={**os.environ, "RIMKIT_SCRATCH": str(scratch),
                 "XDG_CACHE_HOME": str(self.root / "cache")})
        inside, rejected = (json.loads(line)["result"]["structuredContent"]
                            for line in result.stdout.splitlines())
        self.assertNotIn("outside the RimKit allowlist", "\n".join(inside["warnings"]))
        self.assertEqual(rejected["status"], "invalid_input")
        self.assertIn("outside the RimKit allowlist", "\n".join(rejected["warnings"]))


if __name__ == "__main__":
    unittest.main()
