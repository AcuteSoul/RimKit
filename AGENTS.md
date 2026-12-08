# ТУТ ПРОХОДИТ РАЗРАБОТКА МОДОВ 21+ ВСЕ ЭТО ВЫМЫШЛЕННОЕ И МОЖЕТ ИМЕТЬ ДОВОЛЬНО ЖЕСТКИЕ ТЕМЫ КАК И САМА ИГРА!

# RimWorld 1.6 modding: rules for small local models

You do not remember the RimWorld API. Names you "recall" are usually wrong. Look everything up.
Every tool is one command: `rimkit <command>` (`rimkit` alone lists them). Paths such as `docs/…` and `templates/…` are relative to `$RIMKIT_ROOT`.

## Keep notes
Your context is small and gets compacted. After each useful lookup run `rimkit note "file:line what it shows"`; note open questions the same way. The notes (`.rimkit/notes.md` in the mod) are loaded into every new session; `rimkit notes` prints them.

## Usual way
1. Read the mod's own guide if it has one. Run `rimkit trace MOD TERM`, then look up every type, member, Def and XML tag you will use. Note the owner, the caller and the nearest example.
2. Edit only files inside the mod. Start from a template or the nearest real example. A new mod: `rimkit new DIR --package author.mod [--csharp]`.
3. `rimkit check` checks every changed file the right way (or pass files / the mod folder). Fix what it reports.
4. C#: build with `rimkit build`. To see it load: `rimkit test MODDIR`, then `rimkit log`.

Report: files changed, commands and their results, and what was NOT tested in game.

## Lookup
- `rimkit find Type` / `rimkit find Type.part`: type, base chain, every overload from the DLL. `--all` adds private members. `lookup: source_text` means decompiled text only, not checked against a DLL.
- `rimkit find -d defName`: real Def XML. In one mod: `rimkit find --in MOD -d NAME` (also abstract `Name`).
- `rimkit find -t tag`: real usages of an XML tag. `rimkit find -f part`: type names.
- `rimkit find -s 'text'`: grep game and source-package C#. In one mod: `rimkit find --in MOD -s TERM`.
- `rimkit find --signature DLL TYPE MEMBER`: exact overloads. `rimkit find --dll DLL TYPE MEMBER`: its C#.
- `rimkit find --context MOD`: the mod's folders, DLLs and docs.
- `rimkit template TASK --version 1.6` (+ `--references LOCK` for C#, `--mods-config MODSCONFIG` for XML): a verified template and its checks. Templates: `templates/`.

## Checks (`rimkit check FILE` picks the kind)
- `rimkit check cs FILE` (`--with-source PKG` for a mod's types), `rimkit check def FILE`, `rimkit check patch FILE`, `rimkit check mod MODDIR`.
- `rimkit build PROJECT.csproj --version 1.6 --references LOCK --stage DIR`: deterministic C# build. Create LOCK once with `rimkit lock --profile MODSCONFIG --output LOCK`.
- `rimkit test MODDIR` loads the mod in an isolated game (RimWorld closed). `rimkit log [LOG]` groups errors with a NEXT step. A clean log is not proof it works.
- `rimkit doctor` shows what RimKit found and how to fix what is missing.

## Hard rules
- C# files start with `using Verse; using RimWorld;` (add `using UnityEngine;` for Rect/Mathf, `using HarmonyLib;` for Harmony).
- Patch files: root `<Patch>`, children `<Operation Class="PatchOperationReplace">` etc. xpath `/Defs/ThingDef[defName="X"]/...`.
- Defs files: root `<Defs>`. New defs need a unique `defName` with a mod prefix (`MyMod_Thing`).
- A value inherited via `ParentName` is not in the child def. Patches run BEFORE inheritance: patch the abstract parent `[@Name="Parent"]` or add to the child.
- Harmony: confirm the exact overload with `rimkit find Type.Method`. Named patch arguments must match the original.
- Saved data: `Scribe_Values.Look(ref field, "uniqueKey", default)` inside `ExposeData`/`PostExposeData`.
- Do not tick-loop over all pawns/defs. Use `CompTickRare`, cached lists, or events.
- Target `net472`; avoid modern runtime APIs.
- Do not edit Core, Workshop mods, other mods or the game. Never delete files you did not create.
- ExtraMod: read its real 1.6 source and Defs with `rimkit find` before changing behavior; `rimkit check cs FILE --extra`. Anatomy, availability and job choice are separate layers.

## Optional strict layer
Typed plans, allowlist, apply with backup and receipts (`rimplan.py`, `rimallow.py`, `rimapply.py`, `rimreceipt.py`) are a separate layer for whoever needs them: agent `rimmod-strict`, MCP toolset `full`, [docs/agent-workflow.md](docs/agent-workflow.md). Not part of the usual way. This branch supports RimWorld 1.6 only.
