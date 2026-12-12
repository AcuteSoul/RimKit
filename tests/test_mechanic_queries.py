"""Targeted source examples and locally anchored mechanic explanations."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_type_index import method

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from rimkit import typeindex  # noqa: E402


class MechanicQueries(unittest.TestCase):
    def cli(self, *args, **env):
        run = subprocess.run([sys.executable, str(ROOT / "bin/rimkit"), *args, "--json"],
                             env={**os.environ, **env}, capture_output=True, text=True, timeout=30)
        return run.returncode, json.loads(run.stdout)

    def test_examples_require_scoped_actions_and_distinguish_callbacks(self):
        with tempfile.TemporaryDirectory() as source:
            path = Path(source) / "Example.cs"
            path.write_text('''namespace Demo;
public class Useful : ThingComp, Verse.IExposable {
    public override void PostExposeData() {
        base.PostExposeData();
        Scribe_Values.Look<int>(ref this.counter, "count");
    }
}
public class Elsewhere : ThingComp, Verse.IExposable {
    public override void PostExposeData() {
        base.PostExposeData();
        // Scribe_Values.Look(ref counter, "count");
        Scribe_References.Look(ref target, "target");
    }
    private void Helper() => Scribe_Values.Look<int>(ref counter, "count");
}
[HarmonyPatch(typeof(Demo.Target), nameof(Demo.Target.Run))]
public static class Hook {
    [HarmonyPostfix] static void After() => pawn.health.AddHediff(hediff);
}
''', encoding="utf-8")
            status, report = self.cli("examples", "scribe", "--in", source, "--interface", "IExposable",
                                      "--field", "counter", "--lifecycle", "PostExposeData",
                                      "--uses", "Scribe_Values.Look", "--uses", "base.PostExposeData")
            self.assertEqual(status, 0, report)
            self.assertEqual([row["name"] for row in report["results"]], ["Demo.Useful"])
            row = report["results"][0]
            self.assertEqual(row["callback_declarations"], [dict(member="PostExposeData", line=3,
                                                                  kind="callback", role="save_callback")])
            self.assertEqual([(a["kind"], a["role"], a["in"]) for a in row["actions"]],
                             [("action", "save_binding", "PostExposeData"),
                              ("action", "base_save_call", "PostExposeData")])
            self.assertEqual((row["actions"][0]["field"], row["actions"][0]["key"]), ("this.counter", "count"))
            self.assertEqual(row["field_sites"], [dict(line=5, **{"in": "PostExposeData"})])
            status, harmony = self.cli("examples", "harmony", "--in", source, "--uses", "AddHediff")
            self.assertEqual(status, 0, harmony)
            self.assertEqual(harmony["results"][0]["callback_declarations"][0]["role"], "harmony_postfix")
            self.assertEqual(harmony["results"][0]["actions"][0]["role"], "hediff_add")

    def test_explain_reports_hash_bound_declarations_and_missing_anchors(self):
        with tempfile.TemporaryDirectory() as source:
            root = Path(source)
            dll = root / "Assembly-CSharp.dll"
            dll.write_bytes(b"fixture game assembly")
            digest = typeindex.file_sha256(dll)
            cache = root / "rimkit/type-index"
            cache.mkdir(parents=True)
            (cache / f"{digest}.json").write_text(json.dumps({
                "type_schema": typeindex.TYPE_SCHEMA, "assembly_sha256": digest,
                "types": [{"name": "Verse.AI.JobDriver", "methods": [
                    method("TryMakePreToilReservations", returns="System.Boolean", params=("System.Boolean",),
                           names=("errorOnFailed",), is_abstract=True)]}],
            }), encoding="utf-8")
            status, report = self.cli("explain", "reservations", "--dll", str(dll), XDG_CACHE_HOME=source)
            self.assertEqual(status, 0, report)
            row = report["results"][0]
            self.assertEqual((row["guidance_status"], row["metadata_status"]), ("authored", "partial"))
            self.assertEqual([anchor["status"] for anchor in row["anchors"]],
                             ["not_found", "not_found", "exact_metadata"])
            declaration = row["anchors"][2]
            self.assertEqual(declaration["provenance"]["input_sha256"], digest)
            self.assertEqual(report["evidence"], [declaration["evidence_id"]])
            dll.unlink()
            status, absent = self.cli("explain", "reservations", "--dll", str(dll), XDG_CACHE_HOME=source)
            self.assertEqual((status, absent["status"], absent["evidence"]), (1, "unchecked", []))
            self.assertEqual(absent["results"][0]["summary"], row["summary"])
