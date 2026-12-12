# RimKit

Tools for developing **RimWorld 1.6** mods on Linux and Windows.
Inspect XML, follow a Def into C#, check a change, build a `net472` DLL
and investigate an isolated startup log. Each tool works from the command
line. [OpenCode](#opencode-and-the-rimmod-agent), [MCP](docs/mcp.md) and
[model benchmarks](bench/README.md) are optional.

**[Первый запуск на русском](docs/first-run.ru.md)** ·
[Setup](docs/setup.md) · [Commands](#commands) ·
[Mechanics](docs/mechanics.md) · [Troubleshooting](docs/troubleshooting.md)

The game, DLLs, Workshop content, decompiled source and models are external.
Use your own installation for game-specific answers.

## Quick start

Use the `development/1.6` checkout. Run one of the following blocks **from
the repository root**. Use Python 3.12 (the CI version) and install
[ripgrep](https://github.com/BurntSushi/ripgrep#installation) on PATH.
These examples keep the Python environment beside the checkout. See
[setup](docs/setup.md) for subsequent terminals and optional dependencies.

**Linux (Bash)**

```bash
python3 -m venv ../.venv-rimkit
source ../.venv-rimkit/bin/activate
python -m pip install -r requirements.txt
export RIMKIT_ROOT="$PWD" PATH="$PWD/bin:$PATH"
```

**Windows (PowerShell)**

```powershell
py -3 -m venv ..\.venv-rimkit
$env:RIMKIT_PYTHON = (Resolve-Path ..\.venv-rimkit\Scripts\python.exe).Path
& $env:RIMKIT_PYTHON -m pip install -r requirements.txt
$env:RIMKIT_ROOT = $PWD.Path
$env:Path = "$env:RIMKIT_ROOT\bin;$env:Path"
```

**Try it without the game** in the same shell, still at the repository root.

```sh
rimkit --help
rimkit bench smoke --output ../rimkit-smoke.json
rimkit examples jobs --in templates --uses Reserve
```

Expect seven passing checks and a call to `Reserve` in
`JobDriver_Inspect.TryMakePreToilReservations`. With .NET SDK 8+,
try `rimkit state templates pending`. It shows who sets and clears the
request and the save key `inspectionPending`. These examples read the
[starter code](templates/job_driver.cs). `rimkit explain reservations` also
works as a reading guide. Without the game DLL its local metadata check
reports `unchecked` and exits 1.

**Start a mod** in a new directory beside RimKit, outside the game and
Workshop. For an existing mod, go to the directory containing `About/`
and skip `new`.

```sh
rimkit new ../MyMod --package me.mymod
cd ../MyMod
rimkit check mod .
rimkit check .
```

This empty XML mod needs no game to pass these checks. For a C# starter,
add `--csharp` to `new` before creating the directory. Set up the
[game profile and Harmony](docs/setup.md#paths) before checking its C#.
`new` requires a new or empty directory and does not initialize Git.

**Connect your installation.** Run `rimkit env` and `rimkit doctor`.
Check the game version, profile and installed dependencies. Missing SDK
or game files can make the full diagnostic fail even when the offline
examples work. Then try `rimkit find --context .` from your mod and
`rimkit find -d Steel` for a game Def. Type lookups prefer DLL metadata. For game C# text searches, install
[ILSpy](docs/setup.md#game-source), run `rimkit decomp` once and try
`rimkit find -s 'PawnCanOpen('`.

### What `rimkit new` creates

The Assemblies and Source entries below are specific to `--csharp`.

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

### Which check should I run?

| Question | From the root of your mod |
|---|---|
| Is the mod layout valid? | `rimkit check mod .` |
| Where did one value come from? | `rimkit find -d Steel --field stackLimit --mod .` shows the declaring Def and related patches |
| Can I draft an XML patch safely? | `rimkit blueprint Steel --patch --field stackLimit --mod .` prints a [starter](docs/effective.md#draft-xml) to review |
| Which files did I change in this Git worktree? | `rimkit check` checks supported changes under the current directory |
| Do XML and project source checks pass? | `rimkit check .` runs the deep mod check and checks C# folders with projects under `Source/` |
| Did the patch select the intended nodes? | `rimkit check --json --history patch 1.6/Patches/MyPatch.xml` with a 1.6 profile, then [inspect inheritance](docs/effective.md) |
| Could a job repeat or saved state be lost? | `rimkit check mechanics .` and `rimkit state . FIELD` for [local evidence](docs/mechanics.md) |
| What will the isolated run load? | `rimkit test . --dry` lists the planned packages and any need for a temporary link |

Use explicit paths in a fresh directory or a clean worktree. Read warnings,
skips and unchecked items even when the command succeeds. C# project builds
and game tests can execute code. Use trusted projects and dependencies.

## Commands

Run `rimkit --help` for the command list. Replace uppercase placeholders
with your values. Square brackets mark optional arguments. The right
column lists older entry points for the underlying tools.

| Command | What it does | Old name |
|---|---|---|
| `rimkit new DIR --package ID [--csharp]` | new mod with optional C# project | — |
| `rimkit doctor [--json]` | Python, lxml, rg, .NET, ILSpy, game, profile, Harmony, decompiled snapshot | — |
| `rimkit decomp [--force]` | decompile `Assembly-CSharp.dll` into `decomp/` with its SHA-256 | — |
| `rimkit env [KEY]` | print the resolved game, Workshop, data and scratch paths | `rwenv.py` |
| `rimkit find …` | API, Def, XML-tag and source lookup; `--context`, `--in MOD -s`, `--signature`, `--dll` | `rwfind` |
| `rimkit find -d NAME --field PATH` | [effective XML](docs/effective.md#inspect-one-value), also `--parents`, `--children` or `--references` | — |
| `rimkit xpath EXPR` | select elements after supported patches and before inheritance | — |
| `rimkit blueprint NAME` | print a reusable Def declaration, a minimal skeleton or a scalar patch | — |
| `rimkit find Type.Member --callers` | [static call sites](docs/graph-and-rag.md), also `--callees`, `--overrides` or `--implementations` | — |
| `rimkit diff KIND OLD NEW` | compare `api` DLLs, `def` XML files or `mod` trees and flag migration risks | — |
| `rimkit check compatibility DIR` | simulate [load orders and dependency changes](docs/effective.md#compatibility-scenarios) without changing the game profile | — |
| `rimkit check resources DIR` | [translation keys, placeholders and texture paths](docs/effective.md#check-mod-resources) | — |
| `rimkit explain TOPIC` | read a mechanic overview, local metadata evidence and a suggested check | — |
| `rimkit check [PATH…]` | check changed files or a mod folder (XML + C#); or `rimkit check cs\|csproj\|def\|patch\|mod PATH` | `rwcheck` |
| `rimkit template TASK` | a template, its lookups and its checks ([list](docs/templates.md)) | `rwtemplates.py` |
| `rimkit examples MECHANIC [--in DIR] [--uses ACTION]` | find [C# examples](docs/mechanics.md#find-source-examples) with callback and call sites | — |
| `rimkit state MOD FIELD [--type TYPE]` | filter [local state](docs/state.md) with `--reads`, `--writes` or `--save-key [KEY]` | — |
| `rimkit check mechanics MOD` | [review local risks](docs/mechanics.md#review-mechanics) in C# and XML without launching the game | — |
| `rimkit trace MOD TERM` | trace local Def links, C# actions and indexed callers with [evidence limits](docs/mechanics.md) | `rimtrace.py` |
| `rimkit note [--source FILE] "…"`, `rimkit notes [--brief]` | save mod notes and check whether sources changed | — |
| `rimkit lock --output LOCK` | reference lock (paths + SHA-256 of the DLLs); `rimkit build MODFOLDER` makes it itself | `rwbuild.py lock` |
| `rimkit build MODFOLDER` | deterministic C# build; DLL into `1.6/Assemblies` | `rwbuild.py` |
| `rimkit stage MODFOLDER --output DIR` | package the C# build with loadable mod files into a new directory | `rwstage.py` |
| `rimkit test MODDIR` | isolated game start; `--pickle`/`--expect` for scenarios | `rwtest` |
| `rimkit log [LOG]` | group Player.log errors, inspect `--show G1 --occurrence 2` or search all repeats with `--grep TERM` | `rwlog` |
| `rimkit runtime FILE` | inspect Def values, assemblies or Harmony registrations in a [RuntimeProbe snapshot](acceptance/README.md) | — |
| `rimkit accept` | runtime acceptance evidence (load, Pickle, probe, save/reload) | `rwaccept.py` |
| `rimkit release check DIR` | read-only release-candidate check and diff | `rimrelease.py check` |
| `rimkit bench smoke`, `rimkit bench understand`, `rimkit bench capture` | [offline tool checks and model reasoning exercises](bench/README.md) | — |
| `rimkit evidence ID [--select FIELD]` | inspect a cached report by `report_id` or redirect `--full` to a file | — |
| `rimkit index …` | exact metadata/IL index, graph query, Def links, context pack | `rimkit-index.py` |

Two programs stay separate: `rimcode` starts OpenCode with the `rimmod`
agent, `rimkit-mcp` is the MCP server. The code lives in `lib/rimkit/`, with
command routing in `cli.py`; `bin/` holds only entry points.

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
that the commands above do not need. Use the Linux CLI, the agent
`rimmod-strict` or the MCP toolset `full`. See
[docs/agent-workflow.md](docs/agent-workflow.md). Its tools are
`rimallow.py`, `rimplan.py`, `rimapply.py` and `rimreceipt.py`.

## Requirements

| Dependency | Needed for |
|---|---|
| Python 3.12 recommended with `lxml` | CLI and XML processing, see `requirements.txt` |
| ripgrep (`rg`) | `rimkit examples`, `rimkit find -s`, `rimkit find --in`, `rimkit trace` |
| .NET SDK 8+ | `rimkit state`, C# mechanics review, `rimkit check cs`, `rimkit find --signature`, `rimkit build` |
| `ilspycmd` 8.2 | `rimkit decomp`, `rimkit find --dll` |
| RimWorld 1.6 (+ DLC and mods as needed) | every profile lookup and game check |
| Git | changed-file checks and recording the mod's current commit during a build |
| Harmony 2 (`brrainz.harmony`) | active for generated reference locks, installed for `rimkit test` including XML-only mods |
| Pickle 1.6 runtime | optional, named in-game scenarios |
| OpenCode CLI + llama.cpp server | optional, the `rimmod` agent |

See [setup](docs/setup.md) for versions and installation details.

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
| `RIMKIT_ROOT` | set by `rimcode` | checkout used by OpenCode instructions and client examples |
| `RIMKIT_SCRATCH` | `<system temp>/rimkit` (`/tmp/opencode/rimkit` under `rimcode`, OpenCode's sandbox) | generated indexes and reports |
| `RIMKIT_PYTHON` | Windows launcher otherwise uses `py -3` or `python` | absolute interpreter path for Windows launchers, set by `rimcode` for MCP |
| `RIMKIT_INDEX_FILE` | `MOD/.rimkit/index.json` | optional [static caller index](docs/mechanics.md#following-an-implementation) for traces |
| `RIMKIT_MODEL` | `qwen38-27b` | model ID on the OpenCode provider |
| `RIMKIT_LLM_URL` | `http://127.0.0.1:8080/v1` | provider base URL |
| `RIMKIT_BENCH_URL` | `http://127.0.0.1:8080/v1/chat/completions` | full endpoint for model benchmarks |
| `RIMKIT_CONTEXT_TOKENS` | 32768 | window hint for [adaptive lookup replies](docs/mcp.md#reading-a-lookup) |
| `RIMKIT_REPLY_STYLE` | `brief` in rimcode or at ≤8K, otherwise `compact` | [small-model replies and source changes](docs/mcp.md#small-model-replies) |
| `RIMKIT_INCREMENTAL` | 1 via rimcode, otherwise off | [send changes on repeated MCP lookups](docs/mcp.md#repeated-lookups) |
| `RIMKIT_REPLY_BYTES` | unset | optional lower byte ceiling for compact replies |
| `RIMKIT_MCP_TOOLSET` | `lookup` | MCP tools offered: `lookup`, `work` (+ build/stage/test), `full` |
| `RIMKIT_DOTNET`, `RIMKIT_ILSPYCMD` | `~/.dotnet/...`, then `PATH` | .NET host and ILSpy CLI |
| `XDG_CACHE_HOME` | `~/.cache` | MCP reports under `rimkit/mcp/`, isolated runs under `rwtest/` |

## How a model works with it

[AGENTS.md](AGENTS.md) describes the usual workflow. Look up →
edit your own mod → `rimkit check` → `rimkit build`/`rimkit test` when
needed. `rimkit notes` reads the whole notebook in `.rimkit/notes.md`.
At startup `rimcode` supplies up to 1600 UTF-8 bytes of recent notes.
Preview them with `rimkit notes --brief`. Recheck any stale source before use.
See [session setup](docs/setup.md#session-notes).

## Build, test and package

For C#, first [commit the scaffold](docs/setup.md#reference-lock-for-c-builds)
in the mod's own Git repository. The build records and verifies `HEAD`.
From a mod with one project under `Source/`, run `rimkit build .`.
It generates a [reference lock](docs/setup.md#reference-lock-for-c-builds)
and build artifacts in `.rimkit/` and installs the DLL in `1.6/Assemblies/`.
Skip compilation for XML-only mods.

```sh
rimkit test . --dry
rimkit test . --window --keep
rimkit log --last-test
```

Read the plan before launching. The test selects Core, Harmony, the mod,
required dependencies and any `--with` extras. Close RimWorld yourself
before the real run. It uses separate savedata and can temporarily link
the mod into the game's `Mods/` directory. A successful startup covers
loading. See [acceptance](acceptance/README.md) for named Pickle scenarios,
game observations and save/reload evidence.

For a **built C# mod**, choose a new output directory outside the source.

```sh
rimkit stage . --output ../MyMod-package
rimkit release check ../MyMod-package
```

For **XML only**, copy the loadable files into a separate clean package
yourself. Include `About/`, `LoadFolders.xml` if used, and the selected
content folders. Leave out developer notes and source files. Run
`rimkit release check` on that directory. Nothing is uploaded.

## OpenCode and the `rimmod` agent

`rimcode` starts OpenCode with `XDG_CONFIG_HOME=$RIMKIT_ROOT/oc-home`, the
RimKit tools on `PATH`, and two defaults that keep a small model's context
clean: `OPENCODE_DISABLE_CLAUDE_CODE=1` (no `~/.claude` prompts/skills) and
`OPENCODE_DISABLE_MODELS_FETCH=1` (no online model catalog).

```sh
# From the mod directory, after setting up the server and OpenCode
rimcode mcp list
rimcode agent list
rimcode run "Read only. Show this mod's package ID and selected load folders."
```

See [OpenCode setup](docs/setup.md#opencode-optional) for the model alias,
endpoint, Windows shell and `rimcode patch`. The default agent can edit
your mod. The default `lookup` toolset limits MCP tools only. Review
[permissions and paths](docs/security-model.md) before granting access.

For a small model start with `rimcode` defaults. It sets `RIMKIT_REPLY_STYLE=brief`
and `RIMKIT_STRUCTURED=compact`. Standalone MCP clients can opt into both settings. A trace may return
`unchecked` with useful locations. Compare declarations, inferred calls and
the unknowns before acting. [Reading replies](docs/mcp.md#reading-a-lookup)
explains byte limits, repeated queries and retrieving one field by report ID.

## MCP server

`bin/rimkit-mcp` is a stdio JSON-RPC adapter (protocol `2025-11-25`, older
versions accepted). Read-only tools keep the CLI envelope and evidence IDs;
`apply` and `rollback` require `confirm: true` and the host token
`RIMKIT_MCP_APPROVAL_TOKEN`, and cannot be confirmed from `run_workflow`.
See [docs/mcp.md](docs/mcp.md), [docs/mcp-tools.md](docs/mcp-tools.md),
[docs/code-mode.md](docs/code-mode.md) and
[docs/security-model.md](docs/security-model.md).

## Generated data

Keep reports and game-derived files out of Git. The checkout ignores
`decomp/`, `bench/.runs/`, .NET helper build directories and OpenCode's
`node_modules`. Commands with explicit output paths and benchmark reports
can write elsewhere. See [storage and paths](docs/setup.md#paths).

## Documentation

| Document | Topic | Language |
|---|---|---|
| [Первый запуск](docs/first-run.ru.md) | проверка установки и первый мод | ru |
| [docs/mechanics.md](docs/mechanics.md) | C# examples, job flow, state, saves and review signals | en |
| [docs/effective.md](docs/effective.md) | XML patch replay, inheritance and impact | en |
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
| [bench/README.md](bench/README.md) | offline checks and model benchmarks | en |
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
