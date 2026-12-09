"""rwfind type lookups answered from the PE type index (fixture indexes, no .NET needed)."""

import hashlib
import json
from pathlib import Path
import sys
import unittest

import test_tools
from test_tools import BIN

sys.path.insert(0, str(BIN))
import rwtypeindex  # noqa: E402


def method(name, access="public", returns="System.Void", params=(), names=(), token=0x06000001, **flags):
    return {"name": name, "member_kind": "method", "access": access, "return_type": returns,
            "parameter_types": list(params), "parameter_names": list(names), "generic_arity": 0,
            "metadata_token": token, **flags}


GAME_TYPES = [
    {"name": "Verse.Entity", "namespace": "Verse", "short_name": "Entity", "kind": "class",
     "access": "public", "is_abstract": True, "base_type": "System.Object", "interfaces": [],
     "generic_parameters": [], "metadata_token": 0x02000002,
     "fields": [], "properties": [
         {"name": "Label", "property_type": "System.String", "getter": "public", "setter": None,
          "is_abstract": True, "metadata_token": 0x17000001}],
     "methods": [method("SpawnSetup", params=["Verse.Map", "System.Boolean"],
                        names=["map", "respawningAfterLoad"], is_virtual=True, token=0x06000010),
                 method("get_Label", special_name=True, token=0x06000011)],
     "events": []},
    {"name": "Verse.Thing", "namespace": "Verse", "short_name": "Thing", "kind": "class",
     "access": "public", "base_type": "Verse.Entity", "interfaces": ["Verse.IExposable"],
     "generic_parameters": [], "metadata_token": 0x02000003,
     "fields": [
         {"name": "def", "field_type": "Verse.ThingDef", "access": "public", "metadata_token": 0x04000001},
         {"name": "stackCount", "field_type": "System.Int32", "access": "public", "metadata_token": 0x04000002},
         {"name": "mapIndexOrState", "field_type": "System.SByte", "access": "private",
          "metadata_token": 0x04000003},
         {"name": "<Cached>k__BackingField", "field_type": "System.Int32", "access": "private",
          "metadata_token": 0x04000004}],
     "properties": [],
     "methods": [
         method("TakeDamage", returns="Verse.DamageWorker+DamageResult", params=["Verse.DamageInfo"],
                names=["dinfo"], token=0x06000020),
         method("SpawnSetup", params=["Verse.Map", "System.Boolean"], names=["map", "respawningAfterLoad"],
                is_virtual=True, token=0x06000021),
         method("TakeDamage", access="private", returns="System.Void",
                params=["Verse.DamageInfo", "System.Single&"], names=["dinfo", "absorbed"],
                token=0x06000022),
         method(".ctor", special_name=True, token=0x06000023)],
     "events": []},
    {"name": "Verse.ThingWithComps+Nested", "namespace": "", "short_name": "Nested",
     "declaring_type": "Verse.ThingWithComps", "kind": "struct", "access": "public",
     "base_type": "System.ValueType", "metadata_token": 0x02000004,
     "fields": [], "properties": [], "methods": [], "events": []},
    {"name": "Verse.<>c", "namespace": "Verse", "short_name": "<>c", "kind": "class",
     "access": "private", "base_type": "System.Object", "metadata_token": 0x02000005,
     "fields": [], "properties": [], "methods": [], "events": []},
]

EXTRA_TYPES = [
    {"name": "extra.Hediff_PartBase", "namespace": "extra", "short_name": "Hediff_PartBase",
     "kind": "class", "access": "public", "base_type": "Verse.Thing", "metadata_token": 0x02000002,
     "fields": [{"name": "size", "field_type": "System.Single", "access": "public",
                 "metadata_token": 0x04000001}],
     "properties": [], "methods": [], "events": []},
]


class TypeIndexToolTests(unittest.TestCase):
    # Borrow the fixture game and profile without re-running ToolTests' own tests.
    add_mod = test_tools.ToolTests.add_mod
    tool = test_tools.ToolTests.tool
    activate = test_tools.ToolTests.activate

    def setUp(self):
        test_tools.ToolTests.setUp(self)
        managed = self.game / "RimWorldLinux_Data/Managed"
        managed.mkdir(parents=True)
        self.dll = managed / "Assembly-CSharp.dll"
        self.dll.write_bytes(b"fixture Assembly-CSharp")
        self.write_index(self.dll, GAME_TYPES)

    def write_index(self, dll, types):
        digest = hashlib.sha256(dll.read_bytes()).hexdigest()
        cache = self.root / "cache/rimkit/type-index"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / f"{digest}.json").write_text(json.dumps(
            {"type_schema": 2, "assembly_sha256": digest, "types": types}))
        return digest

    def report(self, *args, **env):
        result = self.tool("rwfind", "--json", *args, RIMWORLD_DECOMP=self.root / "absent", **env)
        return json.loads(result.stdout)

    def test_type_from_metadata_with_chain_and_modifiers(self):
        report = self.report("Thing")
        self.assertEqual(report["status"], "found", report)
        self.assertEqual(report["lookup"], "pe_metadata")
        row = report["results"][0]
        self.assertEqual(row["type"], "Verse.Thing")
        self.assertEqual(row["chain"], ["Verse.Thing", "Verse.Entity", "System.Object"])
        self.assertEqual(row["declaration"], "public class Thing : Entity, IExposable")
        self.assertEqual(row["provenance"]["source_kind"], "pe_metadata")
        self.assertEqual(row["provenance"]["metadata_token"], 0x02000003)
        self.assertEqual(row["provenance"]["assembly_sha256"],
                         hashlib.sha256(self.dll.read_bytes()).hexdigest())
        self.assertIn("public ThingDef def", row["members"])
        self.assertNotIn("<Cached>k__BackingField", json.dumps(row["members"]))
        self.assertEqual(report["hidden_members"], 2)
        # Namespace-qualified and abstract base lookups.
        self.assertEqual(self.report("Verse.Entity")["results"][0]["declaration"], "public abstract class Entity")
        nested = self.report("ThingWithComps.Nested")
        self.assertEqual(nested["results"][0]["type"], "Verse.ThingWithComps+Nested")

    def test_members_overloads_and_private_with_all(self):
        report = self.report("Thing.TakeDamage")
        self.assertEqual(report["operation"], "rwfind.member")
        self.assertEqual([r["signature"] for r in report["results"]],
                         ["public DamageWorker.DamageResult TakeDamage(DamageInfo dinfo)"])
        self.assertEqual(report["hidden_members"], 1)
        everything = self.report("--all", "Thing.TakeDamage")
        self.assertEqual(len(everything["results"]), 2)
        private = everything["results"][1]
        self.assertEqual(private["access"], "private")
        self.assertEqual(private["signature"],
                         "private void TakeDamage(DamageInfo dinfo, ref float absorbed)")
        self.assertEqual(private["provenance"]["metadata_token"], 0x06000022)
        # Base classes are searched for a member part; accessors are hidden behind properties.
        spawn = self.report("Thing.Spawn")
        self.assertEqual([r["type"] for r in spawn["results"]], ["Verse.Thing", "Verse.Entity"])
        self.assertEqual(spawn["results"][0]["signature"],
                         "public virtual void SpawnSetup(Map map, bool respawningAfterLoad)")
        label = self.report("Thing.Label")
        self.assertEqual([r["signature"] for r in label["results"]],
                         ["public abstract string Label { get; }"])

    def test_type_from_source_package_assembly(self):
        extra = self.add_mod("author.extra", "Mods/Extra")
        (extra / "1.6/Assemblies").mkdir(parents=True)
        dll = extra / "1.6/Assemblies/Extra.dll"
        dll.write_bytes(b"fixture Extra")
        self.write_index(dll, EXTRA_TYPES)
        self.activate("author.extra")
        self.env["RIMKIT_SOURCE_PACKAGES"] = "author.extra"
        report = self.report("Hediff_PartBase.size")
        self.assertEqual(report["status"], "found", report)
        row = report["results"][0]
        self.assertEqual(row["package"], "author.extra")
        self.assertEqual(row["assembly"], str(dll.resolve()))
        self.assertEqual(row["signature"], "public float size")
        chain = self.report("Hediff_PartBase")["results"][0]["chain"]
        self.assertEqual(chain, ["extra.Hediff_PartBase", "Verse.Thing", "Verse.Entity", "System.Object"])
        # Inactive configured package: its DLL is not indexed.
        self.activate()
        self.assertEqual(self.report("Hediff_PartBase")["status"], "not_found")

    def test_fuzzy_and_suggestions_from_index(self):
        fuzzy = self.report("-f", "hin")
        self.assertEqual(fuzzy["lookup"], "pe_metadata")
        self.assertEqual(fuzzy["results"], ["Thing"])
        missing = self.report("Thingg")
        self.assertEqual(missing["status"], "not_found")
        self.assertIn("Thing", missing["suggestions"])

    def test_stale_cache_is_not_used(self):
        self.dll.write_bytes(b"updated game")
        result = self.tool("rwfind", "--json", "Thing", RIMWORLD_DECOMP=self.root / "absent",
                           RIMKIT_DOTNET=str(self.root / "no-dotnet"))
        report = json.loads(result.stdout)
        self.assertEqual(report["lookup"], "source_text")
        self.assertTrue(any("metadata index unavailable" in item for item in report["unknowns"]))

    def test_text_fallback_is_labelled(self):
        source = self.root / "decomp"
        source.mkdir()
        (source / "Only.cs").write_text("public class SourceOnly {\n\tpublic int Value;\n}\n")
        report = json.loads(self.tool("rwfind", "--json", "SourceOnly", RIMWORLD_DECOMP=source).stdout)
        self.assertEqual(report["status"], "found")
        self.assertEqual(report["lookup"], "source_text")
        self.assertTrue(any("not verified against a DLL" in item for item in report["unknowns"]))

    def test_text_output(self):
        result = self.tool("rwfind", "Thing.TakeDamage", RIMWORLD_DECOMP=self.root / "absent")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Verse.Thing  (Assembly-CSharp.dll", result.stdout)
        self.assertIn("chain: Verse.Thing > Verse.Entity > System.Object", result.stdout)
        self.assertIn("public DamageWorker.DamageResult TakeDamage(DamageInfo dinfo)", result.stdout)
        self.assertIn("1 private/internal member(s) hidden", result.stdout)


class PrettyTests(unittest.TestCase):
    def test_generic_and_alias_spelling(self):
        self.assertEqual(rwtypeindex.pretty("System.Collections.Generic.List`1<Verse.Thing>"), "List<Thing>")
        self.assertEqual(rwtypeindex.pretty("!0", ["T"]), "T")
        self.assertEqual(rwtypeindex.pretty("System.Int32[]"), "int[]")
        self.assertEqual(rwtypeindex.pretty("System.Collections.Generic.Dictionary`2<System.String, "
                                            "RimWorld.Planet.Tile>"), "Dictionary<string, Planet.Tile>")


if __name__ == "__main__":
    unittest.main()
