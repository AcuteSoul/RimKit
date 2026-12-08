#!/usr/bin/env python3
"""RimWorld modding benchmark for a local OpenAI-compatible server.
Usage: python3 -I bench.py <label> [samples]
XML tasks: well-formed + Core vocabulary / xpath match checks.
C# tasks: real compile against Assembly-CSharp, UnityEngine, 0Harmony.
"""
import glob, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.request
from lxml import etree

LABEL = sys.argv[1]
N = int(sys.argv[2]) if len(sys.argv) > 2 else 3
KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
RUNS = os.path.join(KIT, "bench", ".runs")
os.makedirs(RUNS, exist_ok=True)
ROOT = tempfile.mkdtemp(prefix="run-", dir=RUNS)
print(f"Run artifacts: {ROOT}", flush=True)
CSDIR = os.path.join(ROOT, "cs")
os.makedirs(CSDIR)
shutil.copy(f"{KIT}/bench/cs/t.csproj", CSDIR)
sys.path.insert(0, os.path.join(KIT, "bin"))
import rwenv  # noqa: E402
from rwprofile import mod_assembly  # noqa: E402
ENV = rwenv.environment()
CORE = f"{ENV.game}/Data/Core/Defs"
DOTNET = rwenv.dotnet()
# MSBuild reads these as $(Managed) and $(Harmony) in bench/cs/t.csproj.
BUILD_ENV = {**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "Managed": str(ENV.managed_dir),
             "Harmony": str(mod_assembly("brrainz.harmony", "0Harmony.dll", env=ENV) or "")}
URL = "http://127.0.0.1:8080/v1/chat/completions"

SYS = ("You are an expert RimWorld 1.6 modder. Answer with exactly one fenced code block "
       "and no explanation. Do not invent APIs: use only types and members that exist in the game.")

# ---- load Core defs once -------------------------------------------------
merged = etree.Element("Defs")
names, tags = set(), set()
for f in glob.glob(CORE + "/**/*.xml", recursive=True):
    try:
        r = etree.parse(f).getroot()
    except Exception:
        continue
    for el in r:
        merged.append(el)
for el in merged.iter():
    if isinstance(el.tag, str):
        tags.add(el.tag)
for el in merged:
    if isinstance(el.tag, str):
        if el.get("Name"): names.add(el.get("Name"))
        d = el.find("defName")
        if d is not None and d.text: names.add(d.text.strip())

def block(text):
    m = re.search(r"```[\w#+-]*\n(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()

# ---- checks ----------------------------------------------------------------
def check_def(code, expect_parent=True):
    try:
        root = etree.fromstring(code.encode())
    except Exception as e:
        return False, f"xml: {str(e)[:80]}"
    if root.tag != "Defs":
        return False, "root not Defs"
    bad = set()
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag not in tags and el.tag != "Defs":
            bad.add(el.tag)
    for el in root:
        p = el.get("ParentName")
        if p and p not in names:
            bad.add(f"ParentName={p}")
        if el.tag == "ThingDef" and el.find("defName") is None:
            bad.add("no defName")
    return (not bad), ("unknown: " + ",".join(sorted(bad)[:6])) if bad else "ok"

PATCH_OPS = {"PatchOperationAdd", "PatchOperationReplace", "PatchOperationRemove",
             "PatchOperationSet", "PatchOperationInsert", "PatchOperationAttributeAdd",
             "PatchOperationAttributeSet", "PatchOperationAttributeRemove",
             "PatchOperationSequence", "PatchOperationConditional", "PatchOperationFindMod",
             "PatchOperationTest"}

def check_patch(want_xpath_sub):
    def f(code):
        try:
            root = etree.fromstring(code.encode())
        except Exception as e:
            return False, f"xml: {str(e)[:80]}"
        if root.tag != "Patch":
            return False, "root not Patch"
        ops = [o for o in root.iter("Operation")]
        if not ops:
            return False, "no Operation"
        for o in ops:
            c = o.get("Class")
            if c not in PATCH_OPS:
                return False, f"bad class {c}"
        hit = False
        for o in ops:
            xp = o.findtext("xpath")
            if not xp:
                continue
            try:
                n = len(merged.xpath(xp.strip()))
            except Exception as e:
                return False, f"xpath err {xp[:50]}"
            if n == 0:
                return False, f"xpath no match: {xp.strip()[:70]}"
            if want_xpath_sub in xp:
                hit = True
        return (hit, "ok" if hit else f"xpath lacks {want_xpath_sub}")
    return f

def compile_cs(code):
    with open(CSDIR + "/Sample.cs", "w") as fh:
        fh.write(code)
    p = subprocess.run([DOTNET, "build", "-nologo", "-v", "q", "-clp:NoSummary"],
                       cwd=CSDIR, capture_output=True, text=True, timeout=180,
                       env=BUILD_ENV)
    errs = sorted({m.group(0) for m in re.finditer(r"error CS\d+: [^\[]+", p.stdout + p.stderr)})
    return (p.returncode == 0), ("ok" if p.returncode == 0 else "; ".join(errs[:2])[:200])

# ---- tasks -------------------------------------------------------------------
TASKS = [
  ("xml_thingdef", "Write a RimWorld 1.6 Defs XML file defining a new craftable melee weapon ThingDef "
   "'Obsidian Knife' (defName OBM_ObsidianKnife) that inherits from the Core knife base via ParentName, "
   "with sharp melee tools, costing 20 Steel, made at the TableMachining or similar bench through a RecipeDef too.",
   check_def),
  ("xml_patch_stack", "Write a RimWorld 1.6 XML Patch file using PatchOperationReplace that sets the Steel "
   "ThingDef stackLimit to 150.", check_patch('"Steel"')),
  ("xml_patch_research", "Write a RimWorld 1.6 XML Patch file using PatchOperationReplace that changes the "
   "baseCost of ResearchProjectDef Electricity to 500.", check_patch("Electricity")),
  ("xml_patch_add", "Write a RimWorld 1.6 XML Patch file using PatchOperationAdd that adds a new stat "
   "<Mass>0.5</Mass> inside statBases of ThingDef Steel only if it does not already exist "
   "(use PatchOperationConditional).", check_patch("Steel")),
  ("cs_harmony", "Write a single C# file (namespace BenchMod, net472, Harmony 2.x) with a Harmony Postfix "
   "on Verse.Pawn.Kill that logs the pawn's LabelShort with Verse.Log.Message. Include a [StaticConstructorOnStartup] "
   "class that calls new Harmony(\"bench.mod\").PatchAll().", compile_cs),
  ("cs_comp", "Write a single C# file (namespace BenchMod) with a CompProperties_Pulse and ThingComp CompPulse "
   "for RimWorld 1.6. CompPulse overrides CompTickRare and, when the parent is spawned, sends a Messages.Message "
   "with the parent's label once every 10 rare ticks. Store the counter and save it with PostExposeData.", compile_cs),
  ("cs_gamecomp", "Write a single C# file (namespace BenchMod) with a RimWorld 1.6 GameComponent subclass "
   "(constructor taking Game) that, every 60000 ticks in GameComponentTick, sends a Messages.Message "
   "stating how many free colonists the current map has. Save the last-fired tick in ExposeData.", compile_cs),
  ("cs_statpart", "Write a single C# file (namespace BenchMod) with a RimWorld 1.6 StatPart subclass "
   "StatPart_GoldBonus that multiplies the stat value by 1.1 if the Thing was made from Gold "
   "(Thing.Stuff), and provides an ExplanationPart string.", compile_cs),
  ("cs_settings", "Write a single C# file (namespace BenchMod) for RimWorld 1.6 with a ModSettings class "
   "holding a float multiplier (default 1) and a Verse.Mod subclass that draws a slider for it in "
   "DoSettingsWindowContents using Listing_Standard and returns a settings category name.", compile_cs),
]

LOOP = int(os.environ.get("LOOP", "0"))  # extra repair rounds with checker feedback

def ask(prompt, history=()):
    body = {"model": "x", "messages": [{"role": "system", "content": SYS},
            {"role": "user", "content": prompt}, *history], "max_tokens": 1800, "temperature": 0.6,
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=600))
    return r["choices"][0]["message"]["content"], r["timings"], time.time() - t

results, tot_tok, tot_t = [], 0, 0.0
for name, prompt, chk in TASKS:
    ok = 0
    notes = []
    for i in range(N):
        hist, rounds = [], 0
        while True:
            txt, tm, wall = ask(prompt, hist)
            code = block(txt)
            try:
                good, why = chk(code)
            except Exception as e:
                good, why = False, f"checker: {e}"
            tot_tok += tm["predicted_n"]; tot_t += tm["predicted_ms"] / 1000
            if good or rounds >= LOOP:
                break
            rounds += 1
            hist += [{"role": "assistant", "content": txt},
                     {"role": "user", "content": f"The check failed with: {why}. Fix it. Reply with one code block only."}]
        ok += good
        notes.append({"ok": good, "why": why, "rounds": rounds, "tok": tm["predicted_n"],
                      "tps": round(tm["predicted_per_second"], 1), "code": code})
        print(f"{name} #{i+1}: {'PASS' if good else 'FAIL'} {tm['predicted_per_second']:.1f} t/s {tm['predicted_n']} tok  {'' if good else why}", flush=True)
    results.append({"task": name, "pass": ok, "n": N, "samples": notes})

passed = sum(r["pass"] for r in results)
print(f"\n[{LABEL}] pass {passed}/{N*len(TASKS)}  avg tg {tot_tok/tot_t:.1f} t/s")
for r in results:
    print(f"  {r['task']:20s} {r['pass']}/{r['n']}")
json.dump(results, open(f"{ROOT}/results.json", "w"), ensure_ascii=False, indent=1)
