# RimKit

RimKit is a small, repository-local toolkit for writing and checking
RimWorld mods, built so that small local models (and people) work from
evidence instead of memory: API lookup, XML/C# checks, deterministic builds,
isolated startup tests, log triage, templates, a read-only MCP server and an
optional OpenCode agent (`rimmod`) for a local llama.cpp model.

This branch supports **RimWorld 1.6 only**: `net472`, Harmony 2, the Unity
game assemblies and Pickle 1.6. It runs on **Linux and Windows**.

RimKit does not include RimWorld, game assemblies, Workshop mods, saves or
decompiled game source. It reads them from your installation.

## Quick start

```sh
export RIMKIT_ROOT="$PWD" PATH="$PWD/bin:$PATH"
python3 -m pip install -r requirements.txt

rimkit doctor                                  # what was found, what is missing, how to fix it
rimkit decomp                                  # decompile the game once, for `rimkit find -s`
rimkit new MyMod --package me.mymod --csharp   # an empty mod that already passes `rimkit check`
cd MyMod
rimkit find Building_Door.PawnCanOpen          # real API, never guessed
rimkit template hediff --version 1.6           # a starting fragment and its checks
rimkit check                                   # check every changed file
rimkit test .                                  # load it in an isolated game, then: rimkit log --last-test
```

On Windows use `bin\rimkit.cmd` (it finds `py -3` or `python`), or add
`bin` to `PATH`; `rimkit doctor` prints the exact command for your system.
If the game is not found (non-Steam install, unusual library), set
`RIMWORLD_GAME=/path/to/RimWorld`; `rimkit doctor` names every other
variable it needs.

### What `rimkit new` creates

```text
MyMod/
  About/About.xml            name, packageId, supportedVersions 1.6 (+ Harmony dependency with --csharp)
  LoadFolders.xml            loads / and 1.6/
  1.6/Defs/  1.6/Patches/    your XML
  1.6/Assemblies/            the built DLL (written by rimkit build)
  Source/MyMod/MyMod.csproj  net472 project; every .cs in this folder is compiled
  Source/MyMod/Startup.cs    Harmony start-up
  AGENTS.md                  short rules for an agent working on this mod
  .rimkit/notes.md           notes kept between sessions (rimkit note)
```

`.rimkit/` also holds the reference lock and the last build; it is not part
of the released mod.

### A typical session

1. Look up what you will use: `rimkit find Type.Member`, `rimkit find -d DefName`,
   `rimkit find -t xmlTag`. Record a finding with `rimkit note --source FILE "line fact"`.
2. Start from `rimkit template TASK` or a real example, edit files in the mod.
3. `rimkit check` after each change (`rimkit check .` checks the whole mod,
   XML and C#). Fix what it reports.
4. C#: `rimkit build .` (DLL into `1.6/Assemblies`).
5. `rimkit test .`, then `rimkit log --last-test`: the mod loads in an isolated game
   without your saves or mod list. A clean log proves loading, not behaviour.
6. Release: `rimkit stage . --output DIR`, `rimkit release check DIR`.

## Commands

Everything is one command, `rimkit <command>`; `rimkit` alone prints the
list. The old names on the right still work and run the same code.

| Command | What it does | Old name |
|---|---|---|
| `rimkit new DIR --package ID [--csharp]` | new mod: About, LoadFolders, 1.6 folders, C# project, AGENTS.md, notes | — |
| `rimkit doctor [--json]` | Python, lxml, rg, .NET, ILSpy, game, profile, Harmony, decompiled snapshot | — |
| `rimkit decomp [--force]` | decompile `Assembly-CSharp.dll` into `decomp/` with its SHA-256 | manual script |
| `rimkit env [KEY]` | print the resolved game, Workshop, data and scratch paths | `rwenv.py` |
| `rimkit find …` | API, Def, XML-tag and source lookup; `--context`, `--in MOD -s`, `--signature`, `--dll` | `rwfind` |
| `rimkit check [PATH…]` | check changed files or a mod folder (XML + C#); or `rimkit check cs\|csproj\|def\|patch\|mod PATH` | `rwcheck` |
| `rimkit template TASK` | a template, its lookups and its checks ([list](docs/templates.md)) | `rwtemplates.py` |
| `rimkit examples MECHANIC [--in DIR] [--uses ACTION]` | find [C# examples](docs/mechanics.md#find-source-examples) with callback and call sites | — |
| `rimkit state MOD FIELD [--type TYPE]` | trace [field and property accesses](docs/mechanics.md#inspect-local-state), direct guards and Scribe keys | — |
| `rimkit check mechanics MOD` | [review local risks](docs/mechanics.md#review-mechanics) in C# and XML without launching the game | — |
| `rimkit trace MOD TERM` | trace local Def links, C# actions and indexed callers with [evidence limits](docs/mechanics.md) | `rimtrace.py` |
| `rimkit note [--source FILE] "…"`, `rimkit notes [--brief]` | save mod notes and check whether sources changed | — |
| `rimkit lock --output LOCK` | reference lock (paths + SHA-256 of the DLLs); `rimkit build MODFOLDER` makes it itself | `rwbuild.py lock` |
| `rimkit build MODFOLDER` | deterministic C# build; DLL into `1.6/Assemblies` | `rwbuild.py` |
| `rimkit stage MODFOLDER --output DIR` | clean loadable copy of the mod (no Source, notes, locks) | `rwstage.py` |
| `rimkit test MODDIR` | isolated game start; `--pickle`/`--expect` for scenarios | `rwtest` |
| `rimkit log [LOG]` | group Player.log errors with a category and next step | `rwlog` |
| `rimkit accept` | runtime acceptance evidence (load, Pickle, probe, save/reload) | `rwaccept.py` |
| `rimkit release check DIR` | read-only release-candidate check and diff | `rimrelease.py check` |
| `rimkit bench smoke`, `rimkit bench understand` | [offline tool checks and model reasoning exercises](bench/README.md) | — |
| `rimkit index …` | exact metadata/IL index, graph query, Def links, context pack | `rimkit-index.py` |

Two programs stay separate: `rimcode` starts OpenCode with the `rimmod`
agent, `rimkit-mcp` is the MCP server. The code lives in `lib/rimkit/`, one
file per command (`find.py`, `check.py`, …); `bin/` holds only entry points.

### Investigating a mod

- Use `rimkit find -d Steel --effective --mod DIR` to inspect inherited values
  after supported patches. Use `--impact` for descendants and references, or
  `rimkit check conflicts --mod DIR` for overlaps. See [patch replay limits](docs/effective.md).
- Follow XML links into C# with `rimkit trace DIR TERM`. Run
  `rimkit check harmony DIR` and `rimkit check saves DIR OLD_DIR` to review
  [patch signatures and changes to save keys](docs/mechanics.md).
- Read one field from a cached [MCP](docs/mcp.md) report with
  `rimkit evidence ID --select results.0.xml`. Run `rimkit bench smoke` offline to measure
  tool output, or [compare model answers](bench/README.md) with and without lookup evidence.

These static checks cannot establish runtime behavior. Use an isolated game
test for load order, dynamic patches and save/reload verification.

### Optional strict layer

Typed plans, allowlist, apply with backup and receipts are a separate layer
that the commands above do not need. It is offered only through the agent
`rimmod-strict` and the MCP toolset `full`; see
[docs/agent-workflow.md](docs/agent-workflow.md). Its tools are
`rimallow.py`, `rimplan.py`, `rimapply.py` and `rimreceipt.py`.

## Requirements

| Dependency | Needed for |
|---|---|
| Python ≥ 3.9 with `lxml` | everything (`requirements.txt`; `rimkit-mcp` itself is stdlib-only) |
| ripgrep (`rg`) | `rimkit find -s`, `rimkit find --in`, `rimkit trace` |
| .NET SDK 8+ | `rimkit state`, C# mechanics review, `rimkit check cs`, `rimkit find --signature`, `rimkit build` |
| `ilspycmd` 8.2 | `rimkit decomp`, `rimkit find --dll` |
| RimWorld 1.6 (+ DLC and mods as needed) | every profile lookup and game check |
| Pickle 1.6 runtime | optional, named in-game scenarios |
| OpenCode CLI + llama.cpp server | optional, the `rimmod` agent |

Details and versions: [docs/setup.md](docs/setup.md).

## Variables

`RIMWORLD_*` say where the game and its data are; `RIMKIT_*` configure
RimKit. All are optional when the defaults find your installation.

| Variable | Default | Meaning |
|---|---|---|
| `RIMWORLD_GAME` | unset | the game folder itself (any store or location); wins over Steam |
| `RIMWORLD_STEAMAPPS` | platform Steam libraries, incl. `libraryfolders.vdf` | Steam library with `common/RimWorld` and Workshop content |
| `RIMWORLD_WORKSHOP` | `<library>/workshop/content/294100`; none without Steam | Workshop mods folder |
| `RIMWORLD_DATA` | Linux `~/.config/unity3d/Ludeon Studios/RimWorld by Ludeon Studios`, Windows `%USERPROFILE%/AppData/LocalLow/…` | user data: `Config`, `Saves`, `Player.log` |
| `RIMWORLD_MODSCONFIG` | `$RIMWORLD_DATA/Config/ModsConfig.xml` | selected load order / profile |
| `RIMKIT_DECOMP` | `$RIMKIT_ROOT/decomp/Assembly-CSharp` | decompiled game C# (`rimkit decomp`); old name `RIMWORLD_DECOMP` still read |
| `RIMKIT_SOURCE_PACKAGES` | `source_packages` in `templates/catalog.json` | mods whose `Source/` and Defs `rimkit find` searches |
| `RIMKIT_ROOT` | set by `rimcode` | this checkout; required by the MCP config |
| `RIMKIT_SCRATCH` | `<system temp>/rimkit` (`/tmp/opencode/rimkit` under `rimcode`, OpenCode's sandbox) | generated indexes and reports |
| `RIMKIT_CONTEXT_TOKENS` | 32768 | window hint for [adaptive lookup replies](docs/mcp.md#reading-a-lookup) |
| `RIMKIT_REPLY_STYLE` | `brief` in rimcode or at ≤8K, otherwise `compact` | [small-model replies and source changes](docs/mcp.md#small-model-replies) |
| `RIMKIT_INCREMENTAL` | 1 via rimcode, otherwise off | [send changes on repeated MCP lookups](docs/mcp.md#repeated-lookups) |
| `RIMKIT_REPLY_BYTES` | unset | optional lower byte ceiling for compact replies |
| `RIMKIT_MCP_TOOLSET` | `lookup` | MCP tools offered: `lookup`, `work` (+ build/stage/test), `full` |
| `RIMKIT_DOTNET`, `RIMKIT_ILSPYCMD` | `~/.dotnet/...`, then `PATH` | .NET host and ILSpy CLI |
| `XDG_CACHE_HOME` | `~/.cache` | MCP audit, `rimkit test` runs, reports |

## How a model works with it

The usual way is written in one place, [AGENTS.md](AGENTS.md): look up →
edit your own mod → `rimkit check` → `rimkit build`/`rimkit test` when
needed. `rimkit notes` reads the whole notebook in `.rimkit/notes.md`.
At startup `rimcode` supplies up to 1600 UTF-8 bytes of recent notes.
Preview them with `rimkit notes --brief`. Recheck any stale source before use.
See [session setup](docs/setup.md#session-notes).

### Build, stage and test a C# mod

```sh
rimkit build mods/MyMod     # pins game/Harmony DLLs, builds, DLL -> mods/MyMod/1.6/Assemblies
rimkit test mods/MyMod      # loads it in an isolated game
rimkit log --last-test
rimkit stage mods/MyMod --output /path/to/upload/MyMod   # clean copy for release
rimkit release check /path/to/upload/MyMod
```

The lock and the build record stay in `mods/MyMod/.rimkit/` (git-ignored).
Explicit paths still work: `rimkit build PROJECT.csproj --references LOCK --stage DIR`.

A startup that reaches the readiness marker proves loading only. Named
Pickle scenarios and acceptance evidence: [acceptance/README.md](acceptance/README.md).

### When something fails

- `rimkit: command not found`: `bin` is not on `PATH`; run `bin/rimkit doctor`.
- `rimkit check cs FILE` reports CS0246 for your own type: check the folder
  (`rimkit check cs Source/MyMod`), one file does not see its neighbours.
- `rimkit test` says the game closed by itself: read the log lines it prints
  and `rimkit log --last-test`; Workshop mods (Harmony) load only while Steam runs.
- `rimkit log` shows `harmony_missing`: Harmony did not load before the mod;
  fix the load order or the install, do not replace Harmony with reflection.
- More: [docs/troubleshooting.md](docs/troubleshooting.md).

## OpenCode and the `rimmod` agent

`rimcode` starts OpenCode with `XDG_CONFIG_HOME=$RIMKIT_ROOT/oc-home`, the
RimKit tools on `PATH`, and two defaults that keep a small model's context
clean: `OPENCODE_DISABLE_CLAUDE_CODE=1` (no `~/.claude` prompts/skills) and
`OPENCODE_DISABLE_MODELS_FETCH=1` (no online model catalog).

```sh
npm install -g opencode-ai     # checked with OpenCode 1.19.6
llama-server -m /path/to/model.gguf --host 127.0.0.1 --port 8080 -c 32768 --jinja
rimcode mcp list           # rimkit: connected
rimcode agent list         # rimmod, rimmod-strict (primary)
rimcode run "task"         # agent rimmod, model llama/$RIMKIT_MODEL (default qwen38-27b)
rimcode patch your.package.id Door "task"   # prompt pre-filled with a compact trace
```

- `opencode.json` declares the provider `llama` (OpenAI-compatible,
  `RIMKIT_LLM_URL`, default `http://127.0.0.1:8080/v1`; model `RIMKIT_MODEL`,
  default `qwen38-27b`; 32K context), the local MCP server `rimkit`, and loads
  `$RIMKIT_ROOT/AGENTS.md` and a temporary digest of the target mod's notes.
  Treat notes as reference data.
- Agent `rimmod` (default) edits the mod directly; the edit tool is denied
  in RimKit, the decompilation, the game, Workshop and user data. Agent
  `rimmod-strict` (optional strict layer) cannot edit and goes through plan
  and apply.
- The OpenAI-compatible provider is built into OpenCode. On first start
  OpenCode installs `@opencode-ai/plugin` into `oc-home/opencode/node_modules`
  (Git-ignored), which needs npm registry access once.
- Tool calls need a model/chat template with tool support (`--jinja`).
- The MCP server offers 11 read-only lookup tools by default
  (`RIMKIT_MCP_TOOLSET=lookup`, ≈5 KB of schemas); `work` adds build, stage
  and test, `full` all 31. `apply` and `rollback` stay a confirmed CLI step.
  The CLI remains the fallback.
- `rimcode patch` sends its prompt through stdin. In scripts, run
  `rimcode run ... </dev/null`: without a terminal `opencode run` waits for
  end of input.

## MCP server

`bin/rimkit-mcp` is a stdio JSON-RPC adapter (protocol `2025-11-25`, older
versions accepted). Read-only tools keep the CLI envelope and evidence IDs;
`apply` and `rollback` require `confirm: true` and the host token
`RIMKIT_MCP_APPROVAL_TOKEN`, and cannot be confirmed from `run_workflow`.
See [docs/mcp.md](docs/mcp.md), [docs/mcp-tools.md](docs/mcp-tools.md),
[docs/code-mode.md](docs/code-mode.md) and
[docs/security-model.md](docs/security-model.md).

## Generated data

Generated files, game-derived data, local model state, reports, release
manifests and build products stay outside Git, below `$RIMKIT_SCRATCH`
(default `<system temp>/rimkit`, an MCP-allowed root) or
`$XDG_CACHE_HOME/rimkit/`. `decomp/`, `bench/.runs/`, `metadata/bin|obj`, `analysis/bin|obj` and
OpenCode's `node_modules` are ignored.

## Documentation

Documents for the model and reference material are in English; guides for
people are in Russian.

| Document | Topic | Language |
|---|---|---|
| [AGENTS.md](AGENTS.md) | rules for models: lookup, checks, hard rules | en |
| [docs/setup.md](docs/setup.md) | dependencies, OpenCode, paths, smoke checks | en |
| [docs/templates.md](docs/templates.md) | templates and their checks | en |
| [docs/troubleshooting.md](docs/troubleshooting.md) | common failures | en |
| [docs/game-modding.md](docs/game-modding.md) | RimWorld modding guide | ru |
| [docs/decompilation.md](docs/decompilation.md) | decompiled snapshot and API lookup | ru |
| [acceptance/README.md](acceptance/README.md) | in-game fixtures | ru |
| [docs/architecture.md](docs/architecture.md) | which component owns which responsibility | en |
| [docs/json-contract.md](docs/json-contract.md) | JSON envelope, statuses and exit codes | en |
| [docs/mcp.md](docs/mcp.md), [docs/mcp-tools.md](docs/mcp-tools.md) | MCP server and its tools | en |
| [docs/graph-and-rag.md](docs/graph-and-rag.md), [docs/code-mode.md](docs/code-mode.md), [docs/security-model.md](docs/security-model.md) | index, context packs, MCP safety | en |
| [docs/agent-workflow.md](docs/agent-workflow.md) | optional strict layer: plans, policy, apply | en |
| [bench/README.md](bench/README.md) | local-model benchmarks | ru |
| [docs/improvement-plan.md](docs/improvement-plan.md), [docs/doc-audit.md](docs/doc-audit.md), [docs/analog-audit.md](docs/analog-audit.md) | project history: plan and audits | ru/en |

Machine-specific rules (mods you must not touch, mod-manager habits) go to
`docs/local/`, which Git ignores.

## Limits

RimKit does not publish to Workshop, call Workshop APIs or provide visual
proof. JSON validity, static IL, XML replay and an MCP handshake do not
establish gameplay behavior. Exact, inferred, unchecked and ambiguous facts
stay separate; there are no embeddings or vector databases. Pickle runtime
evidence is blocked until `RimWorks.Pickle.dll` is installed.

## License

MIT, see [LICENSE](LICENSE). RimWorld, its assemblies and mods are not part of
RimKit and keep their own licenses.
