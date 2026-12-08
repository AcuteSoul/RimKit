"""Fixture-only tests for safe apply and runtime acceptance."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STRICT_POSIX = unittest.skipIf(os.name == "nt", "strict layer (rimplan/rimallow/rimapply/rimreceipt) is POSIX-only")
FAKE_POSIX = unittest.skipIf(os.name == "nt", "fake game and .NET executables here are POSIX scripts")


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"


class ApplyAcceptanceTests(unittest.TestCase):
    def run_tool(self, name, *args, env=None):
        return subprocess.run([sys.executable, str(BIN / name), *map(str, args)], text=True,
                              capture_output=True, env={**os.environ, **(env or {})},
                              timeout=20)

    @STRICT_POSIX
    def test_apply_dry_run_backup_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "owned.txt"
            target.write_bytes(b"old")
            owner = root / "owners.json"
            owner.write_text(json.dumps({"files": {"owned.txt": "fixture"}}))
            policy = self.write_policy(root)
            plan = root / "plan.json"
            plan.write_text(json.dumps({
                "schema": 1, "workspace": str(root), "owner": "fixture",
                "allowlist": str(policy), "ownership_manifest": str(owner),
                "evidence": ["ev-" + "0" * 64],
                "files": [{"path": "owned.txt",
                           "expected_sha256": hashlib.sha256(b"old").hexdigest(),
                           "content": "new"}]}))
            checked = self.run_tool("rimapply.py", "plan", plan)
            self.assertEqual(checked.returncode, 0, checked.stdout)
            before = target.read_bytes()
            dry = self.run_tool("rimapply.py", "dry-run", plan)
            self.assertEqual(dry.returncode, 0)
            self.assertEqual(target.read_bytes(), before)
            applied = self.run_tool("rimapply.py", "apply", plan)
            self.assertEqual(applied.returncode, 0, applied.stdout)
            backup = Path(json.loads(applied.stdout)["results"][0]["backup_location"])
            self.assertEqual(target.read_bytes(), b"new")
            rolled = self.run_tool("rimapply.py", "rollback", backup)
            self.assertEqual(rolled.returncode, 0, rolled.stdout)
            self.assertEqual(target.read_bytes(), before)

    @STRICT_POSIX
    def test_apply_rejects_allowlist_owner_and_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "owned.txt"
            target.write_bytes(b"old")
            owner = root / "owners.json"
            owner.write_text(json.dumps({"files": {"owned.txt": "other"}}))
            policy = self.write_policy(root)
            plan = root / "plan.json"
            plan.write_text(json.dumps({
                "schema": 1, "workspace": str(root), "owner": "fixture",
                "allowlist": str(policy), "ownership_manifest": str(owner),
                "evidence": ["ev-" + "0" * 64],
                "files": [{"path": "owned.txt", "expected_sha256": "0" * 64, "content": "new"}]}))
            result = self.run_tool("rimapply.py", "dry-run", plan)
            self.assertNotEqual(result.returncode, 0)

    def write_policy(self, root):
        policy = root / "policy.json"
        policy.write_text(json.dumps({"schema": 1, "workspace": str(root),
                                      "allowed_files": ["owned.txt"], "forbidden_paths": [],
                                      "required_checks": []}))
        return policy

    @FAKE_POSIX
    def test_acceptance_missing_runtime_is_blocked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            profile = root / "ModsConfig.xml"
            profile.write_text("<ModsConfigData/>")
            result = self.run_tool("rwaccept.py", root, "--profile", profile,
                                   "--version", "1.6",
                                   env={"RIMWORLD_STEAMAPPS": str(root / "missing")})
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)["status"], "BLOCKED")

    @FAKE_POSIX
    def test_acceptance_rejects_runtime_version_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            steamapps = root / "steamapps"
            game = steamapps / "common/RimWorld"
            game.mkdir(parents=True)
            (game / "RimWorldLinux").write_text("#!/bin/sh\n")
            (game / "Version.txt").write_text("1.5.4100 rev100\n")
            profile = root / "ModsConfig.xml"
            profile.write_text("<ModsConfigData><version>1.6.4871 rev598</version></ModsConfigData>")
            result = self.run_tool(
                "rwaccept.py", root, "--profile", profile, "--version", "1.6",
                env={"RIMWORLD_STEAMAPPS": str(steamapps)},
            )
            self.assertEqual(result.returncode, 2)
            report = json.loads(result.stdout)
            self.assertEqual(report["status"], "BLOCKED")
            self.assertIn("does not match required 1.6", report["reasons"][0])

if __name__ == "__main__":
    unittest.main()
