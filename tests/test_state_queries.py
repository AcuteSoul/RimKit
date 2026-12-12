"""State CLI filters and Roslyn source evidence without RimWorld assemblies."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


RIMKIT = Path(__file__).resolve().parents[1] / "bin/rimkit"
SERVICE = """namespace Demo;
partial class Service {
    private static bool pending = false;
    public static bool Pending { get => pending; private set => pending = value; }
    internal static void Arm(bool value) => pending = value;
    internal static void Arm(string value) {}
    static void Shadow(bool pending) => pending = false;
    static void GameComponentTick() {
        if (!pending) return;
        pawn.health.AddHediff(effect);
    }
    static void MapComponentTick() {
        if (pending) {
            pawn.health.AddHediff(effect);
            Arm(false);
        }
    }
    public static void PostExposeData() {
        Scribe_Values.Look(ref pending, "serviceDue");
        Scribe_Values.Look(label: OtherKey, value: ref pending);
        Scribe_Values.Look(ref pending, GetKey());
        if (Scribe.mode == LoadSaveMode.PostLoadInit) pending = false;
    }
    const string OtherKey = "other";
}
"""
CALLER = """namespace Demo;
class Dispatcher {
    static void Run() {
        if (Ready) Service.Arm(true);
        Service.Arm("ignored overload");
    }
}
"""


class StateQueries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dotnet = os.environ.get("RIMKIT_DOTNET") or shutil.which("dotnet") or Path.home() / ".dotnet/dotnet"
        try:
            result = subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True, timeout=30)
        except FileNotFoundError:
            raise unittest.SkipTest(".NET SDK 8+ unavailable")
        majors = [line.partition(".")[0] for line in result.stdout.splitlines()]
        if not any(part.isdigit() and int(part) >= 8 for part in majors):
            raise unittest.SkipTest(".NET SDK 8+ unavailable")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for file, text in (("Service.cs", SERVICE), ("Caller.cs", CALLER)):
            (self.root / file).write_text(text, encoding="utf-8")

    def run_state(self, field, *args, code=0):
        result = subprocess.run([sys.executable, RIMKIT, "state", self.root, field, *args],
                                text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout) if "--json" in args else result.stdout

    def test_write_evidence_links_resolved_callers_and_lexical_lifecycle(self):
        report = self.run_state("pending", "--writes", "--json")
        self.assertEqual(report["storage"], "static")
        self.assertEqual(report["warnings"], [])
        rows = report["results"]
        self.assertFalse({"read", "excluded", "scribe"} & {row["kind"] for row in rows})
        callers = [row for row in rows if row["kind"] == "caller"]
        self.assertEqual({row["transition"] for row in callers}, {"Arm(false)", "Service.Arm(true)"})
        caller = next(row for row in callers if row["site"]["file"] == "Caller.cs")
        self.assertEqual((caller["guard"], caller["guard_site"]["line"]), ("Ready", 4))
        self.assertEqual(caller["related"]["sha256"], hashlib.sha256((self.root / "Service.cs").read_bytes()).hexdigest())
        self.assertIn(caller["evidence_id"], report["evidence"])

        reset, = [row for row in rows if row.get("reset_candidate")]
        self.assertEqual((reset["lifecycle"], reset["phase"], reset["transition"]),
                         ("PostExposeData", "PostLoadInit", "pending = false"))
        risk, = [row for row in rows if row["kind"] == "repeat_risk"]
        self.assertIn("GameComponentTick", risk["member"])
        self.assertEqual(risk["guard_kind"], "after_early_return")

    def test_read_and_save_filters_keep_property_and_scribe_evidence(self):
        report = self.run_state("pending", "--reads", "--json")
        self.assertEqual({row["kind"] for row in report["results"]}, {"read", "property_backing"})
        prop = self.run_state("Pending", "--json")
        self.assertEqual({(row["access"], row["backing_field"]) for row in prop["results"]
                          if row["kind"] == "property_backing"}, {("read", "Demo.Service.pending"),
                                                               ("write", "Demo.Service.pending")})

        bindings = self.run_state("pending", "--save-key", "--json")
        self.assertEqual([(r["kind"], r.get("value"), r["key_status"]) for r in bindings["results"]],
                         [("scribe", "serviceDue", "literal"), ("scribe", "other", "constant"),
                          ("scribe", None, "unresolved")])
        exact = self.run_state("pending", "--save-key", "other", "--limit", "1")
        self.assertIn('Scribe key "other" in Demo.Service.PostExposeData()', exact)
        self.assertNotIn("Partial report", exact)
        missing = self.run_state("pending", "--save-key", "Other", "--json", code=1)
        self.assertEqual((missing["status"], missing["results"]), ("not_found", []))
