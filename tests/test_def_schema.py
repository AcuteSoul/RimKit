"""rwcheck def against Def classes from PE metadata (P5) and ParentName in patch replay (P6)."""

import hashlib
import json
from pathlib import Path
import sys
import unittest

from lxml import etree

import test_tools
from test_tools import BIN

sys.path.insert(0, str(BIN))
import rwschema  # noqa: E402


def cls(name, base="System.Object", fields=(), methods=(), kind="class"):
    return {"name": name, "short_name": name.rsplit(".", 1)[-1], "kind": kind, "access": "public",
            "base_type": base, "metadata_token": 0x02000000,
            "fields": [{"name": n, "field_type": t, "access": a, "metadata_token": 0x04000000}
                       for n, t, a in ((f + ("public",))[:3] for f in fields)],
            "properties": [], "events": [],
            "methods": [{"name": m, "member_kind": "method", "access": "public", "return_type": "System.Void",
                         "parameter_types": [], "metadata_token": 0x06000000} for m in methods]}


LIST = "System.Collections.Generic.List`1<{}>"
GAME_TYPES = [
    cls("Verse.Def", fields=[("defName", "System.String"), ("label", "System.String"),
                             ("modExtensions", LIST.format("Verse.DefModExtension")),
                             ("cachedLabelCap", "System.String", "private")]),
    cls("Verse.BuildableDef", "Verse.Def",
        fields=[("statBases", LIST.format("RimWorld.StatModifier")),
                ("costList", LIST.format("Verse.ThingDefCountClass"))]),
    cls("Verse.ThingDef", "Verse.BuildableDef",
        fields=[("comps", LIST.format("Verse.CompProperties")), ("graphicData", "Verse.GraphicData"),
                ("thingClass", "System.Type"), ("stackLimit", "System.Int32"),
                ("tradeTags", LIST.format("System.String")), ("building", "RimWorld.BuildingProperties")]),
    cls("Verse.PawnKindDef", "Verse.Def", fields=[("race", "Verse.ThingDef")]),
    cls("Verse.GraphicData", fields=[("texPath", "System.String"), ("drawSize", "UnityEngine.Vector2")]),
    cls("Verse.CompProperties", fields=[("compClass", "System.Type")]),
    cls("RimWorld.CompProperties_Glower", "Verse.CompProperties", fields=[("glowRadius", "System.Single")]),
    cls("RimWorld.StatModifier", fields=[("stat", "RimWorld.StatDef"), ("value", "System.Single")],
        methods=["LoadDataFromXmlCustom"]),
    cls("Verse.ThingDefCountClass", fields=[("thingDef", "Verse.ThingDef"), ("count", "System.Int32")],
        methods=["LoadDataFromXmlCustom"]),
    cls("Verse.DefModExtension"),
    cls("RimWorld.StatDef", "Verse.Def"),
]

CORE_DEFS = """<Defs>
  <ThingDef Name="BaseThing" Abstract="True">
    <statBases><MaxHitPoints>100</MaxHitPoints></statBases>
    <tradeTags><li>Base</li></tradeTags>
    <graphicData><texPath>Base/Tex</texPath></graphicData>
  </ThingDef>
  <ThingDef ParentName="BaseThing">
    <defName>Rock</defName>
    <tradeTags><li>Rock</li></tradeTags>
  </ThingDef>
  <ThingDef><defName>Plain</defName><stackLimit>5</stackLimit><oldAlias>1</oldAlias></ThingDef>
</Defs>
"""


class DefSchemaToolTests(unittest.TestCase):
    add_mod = test_tools.ToolTests.add_mod
    tool = test_tools.ToolTests.tool

    def setUp(self):
        test_tools.ToolTests.setUp(self)
        (self.game / "Data/Core/Defs").mkdir(parents=True)
        (self.game / "Data/Core/Defs/Things.xml").write_text(CORE_DEFS)
        managed = self.game / "RimWorldLinux_Data/Managed"
        managed.mkdir(parents=True)
        self.dll = managed / "Assembly-CSharp.dll"
        self.dll.write_bytes(b"fixture Assembly-CSharp")
        digest = hashlib.sha256(self.dll.read_bytes()).hexdigest()
        cache = self.root / "cache/rimkit/type-index"
        cache.mkdir(parents=True)
        (cache / f"{digest}.json").write_text(json.dumps(
            {"type_schema": 2, "assembly_sha256": digest, "types": GAME_TYPES}))

    def check(self, kind, body, *extra):
        path = self.root / f"{kind}.xml"
        path.write_text(body)
        result = self.tool("rwcheck", "--json", kind, path, *extra)
        return json.loads(result.stdout)

    def test_valid_def_uses_metadata_and_base_chain(self):
        report = self.check("def", """<Defs>
          <ThingDef ParentName="BaseThing">
            <defName>Fixture_Lamp</defName><label>lamp</label>
            <thingClass>Building</thingClass>
            <statBases><MaxHitPoints>50</MaxHitPoints></statBases>
            <costList><Steel>10</Steel></costList>
            <graphicData><texPath>Lamp</texPath><drawSize>(1,1)</drawSize></graphicData>
            <comps><li Class="CompProperties_Glower"><glowRadius>5</glowRadius><compClass>X</compClass></li></comps>
            <tradeTags><li>Lamp</li></tradeTags>
            <modExtensions><li Class="DefModExtension"/></modExtensions>
          </ThingDef>
        </Defs>""")
        self.assertEqual(report["status"], "checked", report)
        self.assertEqual(report["schema_source"], "pe_metadata")
        self.assertTrue(report["evidence_levels"]["references_valid"])
        self.assertIn("fields checked against DLL metadata", report["results"][0]["output"])

    def test_wrong_fields_are_named_with_class_and_suggestions(self):
        report = self.check("def", """<Defs>
          <ThingDef>
            <defName>Fixture_Bad</defName>
            <stackLimt>3</stackLimt>
            <DefName>dup</DefName>
            <comps><li Class="CompProperties_Glower"><glowRadus>5</glowRadus></li></comps>
            <tradeTags><tag>x</tag></tradeTags>
            <building><anything>1</anything></building>
          </ThingDef>
          <PawnKindDef><defName>Fixture_Kind</defName><stackLimit>1</stackLimit></PawnKindDef>
          <ThingDeff><defName>Fixture_Typo</defName></ThingDeff>
        </Defs>""")
        self.assertEqual(report["status"], "invalid_input", report)
        text = "\n".join(report["warnings"])
        self.assertIn("ThingDef has no field 'stackLimt'; closest: stackLimit", text)
        self.assertIn("ThingDef field is spelled 'defName'", text)
        self.assertIn("CompProperties_Glower has no field 'glowRadus'; closest: glowRadius", text)
        self.assertIn("list items of List<string> must be <li>", text)
        self.assertIn("PawnKindDef has no field 'stackLimit'", text)
        self.assertIn("no Def class 'ThingDeff'", text)
        self.assertIn("closest: ThingDef", text)
        # Types missing from the indexed assemblies are unknown, not errors.
        self.assertNotIn("anything", text)

    def test_unknown_nested_type_is_reported_as_unknown(self):
        report = self.check("def", "<Defs><ThingDef><defName>Fixture_B</defName>"
                                   "<building><isEdifice>true</isEdifice></building></ThingDef></Defs>")
        self.assertEqual(report["status"], "checked", report)
        self.assertTrue(any("BuildingProperties is not in the indexed assemblies" in item
                            for item in report["unknowns"]))

    def test_field_used_by_game_defs_is_unknown_not_error(self):
        report = self.check("def", "<Defs><ThingDef><defName>Fixture_A</defName><oldAlias>2</oldAlias>"
                                   "</ThingDef></Defs>")
        self.assertEqual(report["status"], "checked", report)
        self.assertTrue(any("LoadAlias" in item for item in report["unknowns"]))

    def test_parent_cycle(self):
        report = self.check("def", """<Defs>
          <ThingDef Name="A" ParentName="B" Abstract="True"/>
          <ThingDef Name="B" ParentName="A" Abstract="True"/>
        </Defs>""")
        self.assertEqual(report["status"], "invalid_input", report)
        self.assertIn("ParentName cycle", "\n".join(report["warnings"]))

    def test_patch_of_inherited_field_points_to_parent(self):
        report = self.check("patch", """<Patch><Operation Class="PatchOperationReplace">
          <xpath>/Defs/ThingDef[defName="Rock"]/statBases/MaxHitPoints</xpath>
          <value><MaxHitPoints>200</MaxHitPoints></value></Operation></Patch>""")
        self.assertEqual(report["status"], "invalid_input", report)
        text = "\n".join(report["warnings"])
        self.assertIn("XPath matches nothing in raw Defs", text)
        self.assertIn("inherited from 'BaseThing'", text)
        self.assertIn('Defs/ThingDef[@Name="BaseThing"]/statBases/MaxHitPoints', text)
        # A plain miss gets no inheritance hint.
        report = self.check("patch", """<Patch><Operation Class="PatchOperationRemove">
          <xpath>/Defs/ThingDef[defName="Plain"]/statBases</xpath></Operation></Patch>""")
        self.assertNotIn("inherit", "\n".join(report["warnings"]))
        # Patching the parent passes.
        report = self.check("patch", """<Patch><Operation Class="PatchOperationReplace">
          <xpath>/Defs/ThingDef[@Name="BaseThing"]/statBases/MaxHitPoints</xpath>
          <value><MaxHitPoints>200</MaxHitPoints></value></Operation></Patch>""")
        self.assertEqual(report["status"], "checked", report)

    def test_without_metadata_falls_back_to_corpus(self):
        self.dll.unlink()
        report = self.check("def", "<Defs><ThingDef><defName>X</defName><stackLimit>2</stackLimit>"
                                   "</ThingDef></Defs>")
        self.assertEqual(report["status"], "checked", report)
        self.assertEqual(report["schema_source"], "corpus_tags")
        self.assertFalse(report["evidence_levels"]["references_valid"])
        self.assertIn("references_valid", report["unchecked"])
        self.assertIsNone(report["references_valid"])

    def write_index(self, dll, types):
        digest = hashlib.sha256(dll.read_bytes()).hexdigest()
        (self.root / f"cache/rimkit/type-index/{digest}.json").write_text(json.dumps(
            {"type_schema": 2, "assembly_sha256": digest, "types": types}))

    def test_def_class_from_the_input_mods_own_assembly(self):
        mod = self.add_mod("local.own", "Mods/Own")
        (mod / "1.6/Assemblies").mkdir(parents=True)
        dll = mod / "1.6/Assemblies/Own.dll"
        dll.write_bytes(b"fixture own")
        self.write_index(dll, [cls("Own.FancyDef", "Verse.Def", fields=[("power", "System.Int32")]),
                               cls("Own.LibraryDef", "Lib.ExternalBase")])
        (mod / "Defs").mkdir()
        path = mod / "Defs/Own.xml"
        path.write_text("<Defs><Own.FancyDef><defName>Own_A</defName><power>2</power></Own.FancyDef>"
                        "<Own.LibraryDef><defName>Own_B</defName><libField>1</libField></Own.LibraryDef></Defs>")
        report = json.loads(self.tool("rwcheck", "--json", "def", path).stdout)
        self.assertEqual(report["status"], "checked", report)
        self.assertTrue(any("Lib.ExternalBase" in item for item in report["unknowns"]), report)
        path.write_text("<Defs><Own.FancyDef><defName>Own_A</defName><powr>2</powr></Own.FancyDef></Defs>")
        report = json.loads(self.tool("rwcheck", "--json", "def", path).stdout)
        self.assertIn("FancyDef has no field 'powr'; closest: power", "\n".join(report["warnings"]))
        self.assertEqual(report["schema_source"], "pe_metadata")

    def test_nested_field_used_by_game_defs_is_unknown(self):
        (self.game / "Data/Core/Defs/Alias.xml").write_text(
            "<Defs><ThingDef><defName>AliasUser</defName><graphicData><oldTex>a</oldTex></graphicData>"
            "</ThingDef></Defs>")
        report = self.check("def", "<Defs><ThingDef><defName>Fixture_G</defName><graphicData>"
                                   "<oldTex>b</oldTex></graphicData></ThingDef></Defs>")
        self.assertEqual(report["status"], "checked", report)
        self.assertTrue(any("graphicData/oldTex" in item for item in report["unknowns"]), report)

    def test_patch_guards_apply_to_sequence_items(self):
        report = self.check("patch", """<Patch>
          <Operation Class="PatchOperationSequence" MayRequire="missing.optional">
            <operations MayRequireAnyOf="missing.optional">
              <li Class="Unsupported" MayRequire="local.target,missing.optional"/>
              <li Class="Unsupported" MayRequireAnyOf="missing.one,missing.two"/>
              <li Class="PatchOperationConditional" MayRequire="local.target,ludeon.rimworld"
                  MayRequireAnyOf="missing.optional,Ludeon.RimWorld">
                <xpath>/Defs/ThingDef[defName='Plain']</xpath>
                <match Class="PatchOperationReplace" MayRequire="missing.optional">
                  <xpath>/Defs/ThingDef[defName='Plain']/stackLimit</xpath>
                  <value><stackLimit>10</stackLimit></value>
                </match>
              </li>
              <li Class="PatchOperationTest"><xpath>/Defs/ThingDef[stackLimit=10]</xpath></li>
            </operations>
          </Operation>
        </Patch>""")
        self.assertEqual(report["status"], "checked", report)
        history = report["patch_history"]
        self.assertEqual([row["status"] for row in history],
                         ["checked", "skipped", "skipped", "checked", "checked", "checked"])
        self.assertEqual(history[-1]["actual_matches"], 1)
        self.assertTrue(any("ignored on <Operation>" in warning for warning in history[0]["warnings"]))
        self.assertTrue(any("ignored on <operations>" in warning for warning in history[0]["warnings"]))
        self.assertTrue(any("ignored on <match>" in warning for warning in history[4]["warnings"]))
        self.assertFalse(report["unchecked_operations"])

    def test_compatibility_compares_dependencies_guards_folders_and_order(self):
        optional = self.add_mod("local.optional", "Mods/Optional")
        self.add_mod("ludeon.rimworld.biotech", "Data/Biotech")
        about = self.target / "About/About.xml"
        about.write_text(about.read_text().replace("</ModMetaData>", """
          <modDependencies><li><packageId>local.dependency</packageId></li></modDependencies>
        </ModMetaData>"""))
        cfg = Path(self.env["RIMWORLD_MODSCONFIG"])
        cfg.write_text(cfg.read_text().replace("<li>local.target</li>", """
          <li>ludeon.rimworld.biotech</li><li>local.dependency</li>
          <li>local.optional</li><li>local.target</li>"""))
        config_before = cfg.read_bytes()
        (self.target / "LoadFolders.xml").write_text("""<loadFolders><v1.6>
          <li>/</li><li IfModActive="local.optional">Extra</li>
        </v1.6></loadFolders>""")
        for folder, slots in ((self.target, 5), (self.target / "Extra", 10)):
            (folder / "Defs").mkdir(parents=True)
            (folder / "Defs/Thing.xml").write_text(f"""<Defs>
              <ThingDef ParentName="BaseThing"><defName>Fixture_Local</defName>
                <stackLimit>{slots}</stackLimit><tradeTags>
                  <li MayRequire="ludeon.rimworld.biotech">DLC</li>
                </tradeTags>
              </ThingDef>
              <ThingDef MayRequireAnyOf="missing.optional,ludeon.rimworld.biotech">
                <defName>Fixture_DLC</defName>
              </ThingDef>
            </Defs>""")
        for folder, value in ((optional, 20), (self.target, 30)):
            (folder / "Patches").mkdir()
            (folder / "Patches/Thing.xml").write_text(f"""<Patch>
              <Operation Class="PatchOperationReplace">
                <xpath>/Defs/ThingDef[defName='Plain']/stackLimit</xpath>
                <value><stackLimit>{value}</stackLimit></value>
              </Operation>
            </Patch>""")
        result = self.tool("rimkit", "check", "compatibility", self.target, "--profile", cfg,
                           "--without", "local.optional", "--order", "local.target,local.optional", "--json")
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        report = json.loads(result.stdout)
        scenarios = {row["scenario"]: row for row in report["results"]}
        self.assertEqual(set(report["required"]), {"ludeon.rimworld", "local.dependency", "local.target"})
        self.assertEqual(scenarios["required_only"]["removed"],
                         ["brrainz.harmony", "ludeon.rimworld.biotech", "local.optional"])
        self.assertEqual(scenarios["without_optional"]["removed"],
                         ["ludeon.rimworld.biotech", "local.optional"])
        self.assertEqual({row["name"]: row["change"] for row in scenarios["required_only"]["changes"]},
                         {"Fixture_DLC": "removed", "Fixture_Local": "changed"})
        self.assertEqual([row["name"] for row in scenarios["without_requested"]["changes"]], ["Fixture_Local"])
        self.assertEqual([row["name"] for row in scenarios["alternative_order_1"]["changes"]], ["Plain"])

        missing = self.tool("rimkit", "check", "compatibility", self.target,
                            "--without", "local.dependency", "--json")
        self.assertEqual(missing.returncode, 1, missing.stdout)
        scenario = next(row for row in json.loads(missing.stdout)["results"]
                        if row["scenario"] == "without_requested")
        self.assertIn("Required package local.dependency", scenario["issues"][0])

        patch = optional / "Patches/Thing.xml"
        patch.write_text(patch.read_text().replace("PatchOperationReplace", "Outside.StaticModel"))
        partial = self.tool("rimkit", "check", "compatibility", self.target, "--json")
        self.assertEqual(partial.returncode, 2, partial.stdout)
        scenarios = {row["scenario"]: row for row in json.loads(partial.stdout)["results"]}
        self.assertEqual(scenarios["selected"]["status"], "unchecked")
        self.assertEqual(scenarios["without_optional"]["status"], "checked")
        self.assertEqual(scenarios["without_optional"]["comparison_status"], "unchecked")
        self.assertEqual(cfg.read_bytes(), config_before)


class InheritanceTests(unittest.TestCase):
    def resolve(self, xml):
        resolved, origin = rwschema.resolve_inheritance(etree.fromstring(xml))
        return resolved, origin

    def test_merge_rules(self):
        resolved, origin = self.resolve("""<Defs>
          <ThingDef Name="Base" Abstract="True"><label>base</label>
            <tags><li>a</li></tags><stats><A>1</A><B>2</B></stats><comps><li>x</li></comps></ThingDef>
          <ThingDef Name="Mid" ParentName="Base" Abstract="True"><stats><B>3</B></stats></ThingDef>
          <ThingDef ParentName="Mid"><defName>C</defName><label>child</label><tags><li>b</li></tags>
            <comps Inherit="False" Class="ChildList"><li><nested><li>y</li></nested></li></comps></ThingDef>
        </Defs>""")
        child = resolved[2]
        self.assertEqual(child.findtext("label"), "child")
        self.assertEqual(child.xpath("tags/li/text()"), ["a", "b"])
        self.assertEqual(child.findtext("stats/A"), "1")
        self.assertEqual(child.findtext("stats/B"), "3")
        self.assertEqual(child.xpath("comps/li/nested/li/text()"), ["y"])
        self.assertEqual(child.find("comps").get("Class"), "ChildList")
        self.assertIsNone(child.get("Abstract"))
        self.assertIsNone(child.get("Name"))
        self.assertEqual(origin[child.find("stats/A")], "Base")
        self.assertEqual(origin[child.find("tags/li")], "Base")
        self.assertNotIn(child.find("defName"), origin)
        self.assertEqual(origin[resolved[1].find("stats/A")], "Base")
        self.assertEqual(origin[child.find("stats/B")], "Mid")  # Mid overrides Base
        self.assertNotIn(child.find("label"), origin)  # child overrides
        self.assertNotIn(child.find("comps/li"), origin)  # Inherit="False"

    def test_mixed_list_children_append_and_attributes_replaced(self):
        resolved, origin = self.resolve("""<Defs>
          <ThingDef Name="Base" Abstract="True" Class="A"><comps><li>a</li></comps>
            <graphicData Class="G"><x>1</x></graphicData></ThingDef>
          <ThingDef ParentName="Base"><defName>C</defName><comps><li>b</li><foo/></comps>
            <graphicData><y>2</y></graphicData></ThingDef>
        </Defs>""")
        child = resolved[1]
        self.assertEqual(child.xpath("comps/li/text()"), ["a", "b"])
        self.assertIsNone(child.get("Class"))
        self.assertIsNone(child.find("graphicData").get("Class"))
        self.assertEqual(child.findtext("graphicData/x"), "1")
        self.assertEqual(origin[child.find("comps/li")], "Base")

    def test_hint(self):
        tree = etree.fromstring("""<Defs><ThingDef Name="Base" Abstract="True"><stats><A>1</A></stats>
          </ThingDef><ThingDef ParentName="Base"><defName>C</defName></ThingDef></Defs>""")
        hint = rwschema.inherited_hint(tree, '/Defs/ThingDef[defName="C"]/stats/A')
        self.assertIn('Defs/ThingDef[@Name="Base"]/stats/A', hint)
        self.assertIsNone(rwschema.inherited_hint(tree, '/Defs/ThingDef[defName="C"]/missing'))
        overridden = etree.fromstring("""<Defs><ThingDef Name="P" Abstract="True"><stats><A>1</A></stats>
          </ThingDef><ThingDef ParentName="P"><defName>C</defName><stats><A>2</A><M>1</M></stats>
          </ThingDef></Defs>""")
        self.assertIsNone(rwschema.inherited_hint(overridden, '/Defs/ThingDef[defName="C"]/stats[M]/A'))


if __name__ == "__main__":
    unittest.main()
