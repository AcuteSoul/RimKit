#!/usr/bin/env python3
"""Agentic RimWorld bench: real `rimcode run` (agent rimmod + rwfind/rwcheck + templates) per task.
The final verdict comes from an independent rwcheck run, not from the agent's own claim.
Usage: python3 -I agent_bench.py <label> [samples] [timeout_s]
"""
import json, os, subprocess, sys, tempfile, time

from lxml import etree

LABEL = sys.argv[1]
N = int(sys.argv[2]) if len(sys.argv) > 2 else 2
TMO = int(sys.argv[3]) if len(sys.argv) > 3 else 480
KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
RUNS = os.path.join(KIT, "bench", ".runs")
os.makedirs(RUNS, exist_ok=True)
ROOT = tempfile.mkdtemp(prefix="run-", dir=RUNS)
print(f"Run artifacts: {ROOT}", flush=True)

TASKS = [
  ("xml_thingdef", "obsidian_knife.xml", "def",
   "Write a RimWorld 1.6 Defs XML file defining a new craftable melee weapon ThingDef 'Obsidian Knife' "
   "(defName OBM_ObsidianKnife), inheriting from the Core knife base via ParentName, sharp melee tools, costing 20 stuff."),
  ("xml_patch_stack", "stack.xml", "patch",
   "Write a RimWorld 1.6 XML Patch file using PatchOperationReplace and XPath /Defs/ThingDef[defName=\"Steel\"]/stackLimit. The value element must contain <stackLimit>150</stackLimit>."),
  ("xml_patch_research", "research.xml", "patch",
   "Write a RimWorld 1.6 XML Patch file using PatchOperationReplace that changes the baseCost of ResearchProjectDef Electricity to 500."),
  ("xml_patch_add", "mass.xml", "patch",
   "Write a RimWorld 1.6 XML Patch file that adds <Flammability>0.1</Flammability> to the statBases of ThingDef Steel only if it does not already exist."),
  ("cs_harmony", "KillPatch.cs", "cs",
   "Write C# (namespace BenchMod): a Harmony Postfix on Verse.Pawn.Kill that logs the pawn's LabelShort with Log.Message, plus a startup class calling PatchAll."),
  ("cs_comp", "CompPulse.cs", "cs",
   "Write C# (namespace BenchMod): CompProperties_Pulse and ThingComp CompPulse. CompPulse overrides CompTickRare and, when the parent is spawned, "
   "sends a Messages.Message with the parent's label once every 10 rare ticks. Save the counter."),
  ("cs_gamecomp", "ColonistReport.cs", "cs",
   "Write C# (namespace BenchMod): a GameComponent that every 60000 ticks sends a Messages.Message with how many free colonists the current map has. Save the last-fired tick."),
  ("cs_statpart", "StatPartGold.cs", "cs",
   "Write C# (namespace BenchMod): StatPart_GoldBonus, a StatPart that multiplies the stat value by 1.1 if the Thing was made from Gold, with an explanation string."),
  ("cs_settings", "Settings.cs", "cs",
   "Write C# (namespace BenchMod): a ModSettings class with a float multiplier (default 1) and a Mod subclass drawing a slider for it in DoSettingsWindowContents, with a settings category name."),
]

def verdict(kind, path, d):
    if not os.path.isfile(path): return False, "no file written"
    args = {"def": ["def"], "patch": ["patch"], "cs": ["cs"]}[kind] + [path]
    p = subprocess.run([f"{KIT}/bin/rwcheck", *args], capture_output=True, text=True, timeout=300)
    out = (p.stdout + p.stderr).strip().splitlines()
    return p.returncode == 0, (out[0] if out else "")[:140]

def stack_semantic(path):
    # Validate the operation's target and replacement together. Substring
    # checks accepted unrelated operations that merely mentioned Steel/150.
    try:
        root = etree.parse(path).getroot()
    except (OSError, etree.XMLSyntaxError):
        return False
    if root.tag != "Patch" or len(root) != 1:
        return False
    expected = {
        '/Defs/ThingDef[defName="Steel"]/stackLimit',
        "/Defs/ThingDef[defName='Steel']/stackLimit",
    }
    return any(op.get("Class") == "PatchOperationReplace"
               and (op.findtext("xpath") or "").strip() in expected
               and (op.findtext("value/stackLimit") or "").strip() == "150"
               for op in root.findall("Operation"))

results = []
for name, fname, kind, task in TASKS:
    samples = []
    for i in range(N):
        d = f"{ROOT}/{name}-{i+1}"
        os.makedirs(d, exist_ok=True)
        prompt = f"{task} Save it as {fname} in the current directory. Verify it with rimkit check before you finish."
        t = time.time(); timed_out = False
        try:
            subprocess.run([f"{KIT}/bin/rimcode", "run", prompt], cwd=d, capture_output=True, timeout=TMO,
                           stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            timed_out = True
        wall = time.time() - t
        ok, why = verdict(kind, f"{d}/{fname}", d)
        if ok and name == "xml_patch_stack" and not stack_semantic(f"{d}/{fname}"):
            ok, why = False, "checks pass but does not set stackLimit 150 on Steel"
        samples.append({"ok": ok, "why": why, "wall_s": round(wall), "timeout": timed_out})
        print(f"{name} #{i+1}: {'PASS' if ok else 'FAIL'} {wall:.0f}s{' TIMEOUT' if timed_out else ''}  {'' if ok else why}", flush=True)
    results.append({"task": name, "pass": sum(s["ok"] for s in samples), "n": N, "samples": samples})

tot = sum(r["pass"] for r in results)
print(f"\n[{LABEL}] agentic pass {tot}/{N*len(TASKS)}  avg {sum(s['wall_s'] for r in results for s in r['samples'])/(N*len(TASKS)):.0f}s/task")
for r in results: print(f"  {r['task']:20s} {r['pass']}/{r['n']}")
json.dump(results, open(f"{ROOT}/results.json", "w"), indent=1)
