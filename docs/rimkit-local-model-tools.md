---
name: rimkit-local-model-tools
description: ~/rimkit toolset for RimWorld modding with small local models (rwfind, rwcheck, rwlog, rwtest) and the reference repos it borrows from
metadata:
  type: reference
---

> Историческая запись из памяти Claude. Текущие пути репозитория и команды описаны в [README](../README.md).


This repository holds rules (`AGENTS.md`), tools in `bin/` (rwfind, rwcheck cs|def|patch|csproj|mod, rwlog, rwtest), templates, and an optional OpenCode runner (qwen38-27b via llama.cpp). Decompiled game source remains an external input.

- `rwlog` (added 2026-11-17): groups Player.log errors, category + next step, storm/noise handling; ideas from RimWorldForge and RimDiag.
- `rwtest` (added 2026-11-17): isolated headless load test (-savedatafolder, -logFile, minimal ModsConfig in the user's real order). Headless gives shader/texture-atlas errors; rwlog marks them as noise. Proves load only.
- Reference clones in `~/ref/`: mushroomTW/rimworld-mod-mcp (1.7 only, C#, in-game bridge idea), SenjuWoo/RimWorldForge (1.6/1.7 Python), OPFIMISS/RimDiag (log MCP).

**Why:** small models need mechanical checks; these cover lookup, compile, static check and log triage.
**How to apply:** when modding, run rwcheck then rwtest then read rwlog output before saying done. Real gameplay still needs the user in game.
