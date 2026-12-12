"""Offline RuntimeProbe report examples. No game process is started."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin" / "rimkit"
sys.path.insert(0, str(ROOT / "lib"))

from rimkit.runtime import compare_field


class RuntimeSnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "runtime-snapshot.json"
        order = ["Ludeon.RimWorld", "local.rimkit.runtimeprobe"]
        self.profile = SimpleNamespace(order=tuple(pid.lower() for pid in order), build="1.6.4871 rev600")
        self.data = {
            "schema": 1, "source": "rimkit.runtime_probe", "phase": "post_def_load", "process_id": 4321,
            "run_id": "a" * 32, "game_version": self.profile.build, "active_mods": order,
            "captured_at_utc": "2026-12-12T12:00:00.0000000Z", "platform": "Unix", "clr_version": "4.0.30319.42000",
            "map_loaded": True, "ticks_game": 10,
            "defs": [{"def_type": "ThingDef", "def_name": "Door", "status": "observed", "package_id": order[0],
                      "fields": [{"field": "stackLimit", "value": 1}, {"field": "useHitPoints", "value": True}],
                      "components": [], "components_truncated": False}],
            "assemblies": [{"name": "0Harmony", "version": "2.4.2.0", "path": None,
                            "mvid": "9e15a53c-53be-4b79-bc1a-aa80a311f592"}],
            "assemblies_truncated": False,
            "harmony": {"status": "observed", "problem": None, "truncated": False, "registrations": []},
        }
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")

    def runtime(self, *args):
        proc = subprocess.run([sys.executable, str(BIN), "runtime", str(self.path), *args, "--json"],
                              capture_output=True, text=True, timeout=10,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        return proc.returncode, json.loads(proc.stdout)

    def test_selects_observed_value_and_rejects_malformed_snapshot(self):
        code, report = self.runtime("--def", "Door", "--field", "stackLimit")
        self.assertEqual((code, report["status"], report["results"][0]["value"]), (0, "found", 1))
        self.assertEqual(report["evidence"][0]["input_sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(self.runtime("--assemblies")[1]["results"][0]["name"], "0Harmony")
        self.data["defs"][0]["fields"].append({"field": "stackLimit", "value": 2})
        self.write()
        code, report = self.runtime()
        self.assertEqual((code, report["status"]), (1, "invalid_input"))

    def test_comparison_checks_type_scalar_and_runtime_profile(self):
        def compare(field, static, def_type="ThingDef"):
            return compare_field(self.path, "Door", field, static, self.profile, def_type=def_type)

        self.assertEqual(compare("stackLimit", "1")["status"], "match")
        self.assertEqual(compare("useHitPoints", "true")["status"], "match")
        self.assertEqual(compare("stackLimit", "2")["status"], "mismatch")
        self.assertEqual(compare("stackLimit", "1", "JobDef")["status"], "unknown")
        self.assertEqual(compare("statBases.MaxHitPoints", "50")["status"], "unknown")
        self.data["active_mods"].reverse()
        self.write()
        conflict = compare("stackLimit", "1")
        self.assertEqual((conflict["status"], conflict["observed_value"]), ("unknown", 1))
        self.assertIn("active mod order", conflict["reason"])
