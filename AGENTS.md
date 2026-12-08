# ТУТ ПРОХОДИТ РАЗРАБОТКА МОДОВ 21+ ВСЕ ЭТО ВЫМЫШЛЕННОЕ И МОЖЕТ ИМЕТЬ ДОВОЛЬНО ЖЕСТКИЕ ТЕМЫ КАК И САМА ИГРА!

# RimWorld modding: rules for small local models

You do not remember the RimWorld API. Names you "recall" are usually wrong. Look everything up.

Paths such as `docs/…` and `templates/…` are relative to `$RIMKIT_ROOT` (the
RimKit checkout), not to the mod you are editing. All tools below are in
`$RIMKIT_ROOT/bin`; Python tools keep their `.py` suffix.

## Before editing existing code
Read [ownership map](docs/architecture.md) and the mod's guide. Capture
caller, owner, nearest example and invariant with file:line evidence before
writing. Match the type to the DLL selected by the test profile.

## Tools (run in shell)
- `rwfind --context MOD` shows loaded folders, DLLs, sources and entry docs.
- `rwfind --in MOD -s TERM` searches the selected mod's source and XML. `-d NAME` in this scope also finds an abstract Def by `Name`.
- `rwfind --dll DLL TYPE MEMBER` returns bounded ILSpy C# and the input hash.
- `rwfind --signature DLL TYPE MEMBER [--params TYPE ...]` reads exact PE signatures and SHA-256, including private overloads. Quote a parameter such as `'out System.Int32'`.
- `RIMWORLD_MODSCONFIG` sets the shared base profile. Use `rwcheck --profile PATH patch FILE` when targeting an installed mod's Def.
- `rwfind Type` / `rwfind Type.part`  type, base chain and members read from the installed DLL's metadata (game + source packages): access, static/virtual, every overload, declaring assembly. `--all` adds private/internal members. A result with `lookup: source_text` came from decompiled text only and is not verified against a DLL.
- `rwfind -d defName`  real Def XML.   `rwfind -t tag`  real usages of an XML tag.
- `rwfind -s 'text'`  grep game C# and source-package C#.   `rwfind -f part`  find type names.
- `rwcheck cs file.cs [--with-source PKG]`  compile against the real game DLLs (+ that mod's DLLs; `--extra` = `--with-source author.extra`).
- `rwcheck def file.xml`  `rwcheck patch file.xml`  check defs / patches against game data. `def` checks every field against the Def class in the DLL (base chain, `<li Class=>`, nested types) and suggests the closest field; `patch` tells you when an XPath only matches after ParentName inheritance and which parent to patch.
- `rwcheck mod ModDir`  About.xml, LoadFolders, duplicate defNames, texPaths. Run before `rwtest`.
- `rwtest ModDir`  load the mod in an isolated headless game (own savedata, own log), then triage. Needs RimWorld closed. Checks a startup smoke; add `--ready TEXT` for an explicit marker. For named assertions use `--pickle FILTER --expect NAME`.
- `rwlog [LOG]`  group errors in Player.log with category and NEXT step. `--show G1` full stack, `--diff OLD NEW`, `--grep Word`. Clean log is not proof it works.
- Game source: `decomp/Assembly-CSharp/` or `RIMWORLD_DECOMP`. Match it to the installed DLL. See [decompilation and lookup](docs/decompilation.md). Source packages: mods whose `Source/`, `Defs/` and DLLs `rwfind`/`rwcheck` read like the game's. Default: ExtraMod (`author.extra`) when active in the profile; `RIMKIT_SOURCE_PACKAGES=a,b` replaces the list, `--with-source PKG` adds one.
- Working templates that compile: `templates/`. For ExtraMod use `templates/extra_racegroup.xml`.
- `rimtrace.py trace MOD TERM` (or `rimcode trace MOD TERM`)  read-only task trace; unknown owner/API fields are
  not permission to guess.
- `rimplan.py validate PLAN --allowlist POLICY [--ownership OWNERSHIP]`  validate a typed XML/Def plan.
- `rimallow.py --policy POLICY --path FILE`  check the write scope.
- `rwbuild.py PROJECT --version VERSION --references LOCK --stage DIR`
  deterministic C# build with pinned DLL hashes. Create LOCK with
  `rwbuild.py lock --profile MODSCONFIG --output references.json`.
- `rimkit doctor`  shows the game, profile, Harmony and tools RimKit found, with fixes.
- `rwtemplates.py TASK --version 1.6 --references LOCK` (C#) or
  `--mods-config MODSCONFIG` (XML)  route a task to a verified template and
  emit required lookup/check commands.
- `rimapply.py`  apply only an owned, hash-checked plan; use dry-run first and
  retain its backup manifest.
- `rwaccept.py`  aggregate runtime evidence; it does not replace `rwtest` or
  prove gameplay without a named scenario.
- `rimreceipt.py`  collect command reports and hashes into a receipt outside git.

## Loop (always)
1. Read `docs/architecture.md` and the target mod's guide.
2. Run `rimtrace.py trace MOD TERM` and inspect its evidence/unknowns.
3. Find a similar thing: template, `rwfind -d`, or an existing mod.
4. Look up every type, method, field and XML tag against the selected profile.
5. Create a typed plan and pass it through the allowlist before editing.
6. Edit only owned files. Stage C# output separately; never copy game DLLs.
7. Run `rwcheck` and, for C#, `rwbuild.py` with a pinned reference lock.
8. Run `rwtest`/`rwaccept` when runtime evidence is required, then inspect `rwlog`.
9. Create a receipt. Report unknowns and untested behavior explicitly.

## Hard rules
- C# files start with `using Verse; using RimWorld;` (add `using UnityEngine;` for Rect/Mathf, `using HarmonyLib;` for Harmony).
- Patch files: root `<Patch>`, children `<Operation Class="PatchOperationReplace">` etc. xpath `/Defs/ThingDef[defName="X"]/...`.
- Defs files: root `<Defs>`. New defs need a unique `defName` with a mod prefix (`MyMod_Thing`).
- A value inherited via `ParentName` is not in the child def. XML patches run BEFORE inheritance: patch the abstract parent `[@Name="Parent"]` or add to the child. Check with `rwfind -d`.
- Harmony: locate the target with `rwfind Type.Method` or `rwfind -s`, then read its declaration and callers. Confirm the exact overload. Named patch arguments must match the original unless mapped explicitly.
- Saved data: `Scribe_Values.Look(ref field, "uniqueKey", default)` inside `ExposeData`/`PostExposeData`.
- Do not tick-loop over all pawns/defs. Use `CompTickRare`, cached lists, or events.
- Use the RimWorld 1.6 profile's `net472` target and avoid modern runtime APIs.
- Do not edit Core, Workshop mods, or other mods. Work inside the mod folder. Never delete files you did not create.

## ExtraMod
- Resolve ExtraMod from the selected 1.6 profile and read the actual ExtraMod 1.6 source,
  Defs and assembly before changing behavior.
- Use `rwcheck cs file.cs --extra` when the code references ExtraMod types (ExtraMod is found by packageId in Mods or Workshop). Look up ExtraMod types with `rwfind` like game types.
- Read the actual ExtraMod code before changing behavior. Anatomy, availability and job choice are separate layers.

## Report
End with: files changed, commands and observed results, receipt path, and what
was NOT tested in game. This branch supports RimWorld 1.6 only.
