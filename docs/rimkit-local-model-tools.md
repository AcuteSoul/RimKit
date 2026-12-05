---
name: rimkit-local-model-tools
description: ~/rimkit toolset for RimWorld modding with small local models (rwfind, rwcheck, rwlog, rwtest) and the reference repos it borrows from
metadata:
  type: reference
---

> Историческая запись из памяти Claude. Текущие пути репозитория и команды описаны в [README](../README.md).


This repository holds rules (`AGENTS.md`), tools in `bin/`, templates, and an
optional OpenCode runner. Decompiled game source and game/mod DLLs remain
external inputs.

- `rwlog` (added 2026-11-17): groups Player.log errors, category + next step, storm/noise handling; ideas from RimWorldForge and RimDiag.
- `rwtest` (added 2026-11-17): isolated headless load test (-savedatafolder, -logFile, minimal ModsConfig in the user's real order). Headless gives shader/texture-atlas errors; rwlog marks them as noise. Proves load only.
- Reference clones in `~/ref/`: mushroomTW/rimworld-mod-mcp (1.7 only, C#, in-game bridge idea), SenjuWoo/RimWorldForge (1.6/1.7 Python), OPFIMISS/RimDiag (log MCP).

**Why:** small models need mechanical checks and explicit evidence levels.
**How to apply:** follow [agent-workflow.md](agent-workflow.md):
trace and lookup first, create a typed plan, check the allowlist, edit only
owned files, build/stage, run `rwcheck`, run `rwaccept` when runtime evidence
is required, inspect `rwlog`, and create a receipt. Real gameplay still needs
the game runtime and an explicit scenario.
