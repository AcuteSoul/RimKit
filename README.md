# RimKit

RimKit is a small, repository-local toolkit for developing and checking
RimWorld mods, built so that small local models (and people) work from
evidence instead of memory. It provides API lookup, XML/C# checks,
deterministic builds, safe file application with rollback, isolated startup
tests, log triage, reusable templates, a read-only MCP server and an optional
OpenCode agent (`rimmod`) for a local llama.cpp model.

This branch supports **RimWorld 1.6 only**: `net472`, Harmony 2, the Unity
game assemblies, ExtraMod 1.6 and Pickle 1.6. RimWorld 1.7 is out of scope.

RimKit does not include RimWorld, game assemblies, Workshop mods, saves or
decompiled game source. It reads them from your installation through
environment variables and explicit paths.

## Contents

| Path | What it is |
|---|---|
| `AGENTS.md` | Rules for agents/models: mandatory lookup loop, hard rules, report format |
| `bin/` | Command-line tools (see [Tools](#tools)) |
| `templates/` | Verified starter C#, Def and patch fragments plus `catalog.json` for `rwtemplates.py` |
| `acceptance/` | Pickle-based in-game fixtures: `RuntimeProbe`, `DoorStartup`, `AnomalyContainment` |
| `schemas/` | JSON schemas: allowlist, plan, apply plan, acceptance, receipt, MCP tools |
| `metadata/` | C# helpers for PE signatures and the exact metadata/IL index (`rwfind --signature`, `rimkit-index.py`) |
| `docs/` | Setup, workflow, MCP, JSON contract, modding and decompilation guides |
| `bench/` | Local-model benchmarks and stored results |
| `tests/` | `unittest` suite for the tools (no game needed) |
| `oc-home/opencode/` | OpenCode config (`opencode.json`) and the `rimmod` agent prompt |

## Requirements

| Dependency | Needed for |
|---|---|
| Python ≥ 3.9 with `lxml` | all tools (`pip install lxml`; only `rimkit-mcp` is stdlib-only) |
| ripgrep (`rg`) | `rwfind -s`, `rwfind --in`, `rimtrace.py` |
| .NET SDK 8+ (`RIMKIT_DOTNET`, `~/.dotnet`, or `PATH`) | `rwcheck cs/csproj`, `rwfind --signature`, `rwbuild.py` |
| `ilspycmd` 8.2 (`RIMKIT_ILSPYCMD`, `~/.dotnet/tools`, or `PATH`) | `rwfind --dll` and the decompiled snapshot |
| RimWorld 1.6 (+ DLC, ExtraMod 1.6 as needed) | every profile lookup and game check |
| Pickle 1.6 runtime | optional, named in-game scenarios |
| OpenCode CLI + llama.cpp server | optional, the `rimmod` agent |

Details, versions and paths are in [docs/setup.md](docs/setup.md).

## Quick start

```sh
export RIMKIT_ROOT="$PWD"
export PATH="$RIMKIT_ROOT/bin:$PATH"
# Only needed when the defaults below do not find your game, e.g. a non-Steam install:
# export RIMWORLD_GAME="/path/to/RimWorld"
export RIMWORLD_DECOMP="$HOME/.cache/rimkit/decomp/<snapshot>/Assembly-CSharp"   # see docs/decompilation.md

rimkit doctor                             # what was found, what is missing, how to fix it
rwfind --context your.package.id          # MOD arguments are packageIds
rwfind Building_Door.PawnCanOpen
rwcheck mod /path/to/your/mod
rwlog /path/to/Player.log
python3 -m unittest discover -s tests     # tool tests, no game required
```

| Variable | Default | Meaning |
|---|---|---|
| `RIMWORLD_GAME` | unset | the game folder itself (any store or location); wins over Steam |
| `RIMWORLD_STEAMAPPS` | platform Steam libraries, incl. `libraryfolders.vdf` | Steam library with `common/RimWorld` and Workshop content |
| `RIMWORLD_WORKSHOP` | `<library>/workshop/content/294100`; none without Steam | Workshop mods folder |
| `RIMWORLD_DATA` | Linux `~/.config/unity3d/Ludeon Studios/RimWorld by Ludeon Studios`, Windows `%USERPROFILE%/AppData/LocalLow/…`, macOS `~/Library/Application Support/RimWorld` | user data: `Config`, `Saves`, `Player.log` |
| `RIMWORLD_MODSCONFIG` | `$RIMWORLD_DATA/Config/ModsConfig.xml` | selected load order / profile |
| `RIMWORLD_DECOMP` | `$RIMKIT_ROOT/decomp/Assembly-CSharp` | ILSpy snapshot of `Assembly-CSharp.dll` |
| `RIMKIT_ROOT` | set by `rimcode` | this checkout; required by the MCP config |
| `XDG_CACHE_HOME` | `~/.cache` | MCP audit, `rwtest` runs, reports |
| `RIMKIT_SCRATCH` | `<system temp>/rimkit` (`rimcode`: `/tmp/opencode/rimkit`) | generated indexes, reports and staging; accepted by MCP |
| `RIMKIT_DOTNET`, `RIMKIT_ILSPYCMD` | `~/.dotnet/...`, then `PATH` | .NET host and ILSpy CLI |
| `RIMKIT_MCP_APPROVAL_TOKEN` | unset | host token that allows MCP `apply`/`rollback` |

## Tools

Python tools keep their `.py` suffix on `PATH` (`rimtrace.py`, not `rimtrace`).

| Tool | Purpose |
|---|---|
| `rwfind` | API, Def, XML-tag and source lookup; `--context`, `--in MOD -s`, `--signature`, `--dll` |
| `rwcheck` | `cs`, `csproj`, `def`, `patch`, `mod` checks; `--profile`, `--json`, `--history` |
| `rwlog` | group Player.log errors with category and next step; `--show`, `--diff`, `--grep` |
| `rwtest` | isolated game start (own savedata, ModsConfig, log); `--pickle`/`--expect` for scenarios |
| `rimtrace.py` / `rimcode trace` | read-only task trace: context, scoped hits, unknown owner/caller |
| `rwtemplates.py` | route a task to a template; C# needs `--references`, XML needs `--mods-config` |
| `rwbuild.py` | deterministic C# build against a pinned DLL reference lock; `rwbuild.py lock` generates the lock |
| `rimkit note/notes/check` | notes kept in the mod for the next session; the matching `rwcheck` per changed file |
| `rimkit doctor` | check Python, lxml, rg, .NET, ILSpy, game, profile, Harmony, decomp snapshot; `--json` |
| `rwenv.py` | print the resolved game, Workshop, user data and scratch paths |
| `rwstage.py` | package build output into a loadable 1.6 mod directory |
| `rwaccept.py` | runtime acceptance evidence (load, Pickle, probe, save/reload) |
| `rimrelease.py` | read-only local release-candidate check and diff |
| `rimkit-index.py` | exact metadata/IL index, graph query, Def links, local examples, context pack |
| `rimkit-mcp` | stdio MCP adapter over the tools above |
| `rimcode` | OpenCode wrapper: `run`, `patch MOD TERM TASK`, `trace`, `mcp list` |

## Workflow

The usual way is written in one place, [AGENTS.md](AGENTS.md): look up →
edit your own mod → `rimkit check` → build/`rwtest` when needed. `rimkit note`
keeps findings in the mod's `.rimkit/notes.md`, which OpenCode loads into
every new session, so a small model does not lose them when its context is
compacted.

```sh
cd /path/to/YourMod
rimtrace.py trace your.package.id Door
rimkit note "Data/Core/Defs/.../Doors.xml:12 Door has doorOpenSpeed"
# edit files of the mod
rimkit check             # the matching rwcheck for every changed file
```

### Optional strict layer

Typed plans, allowlist, apply with backup and receipts are a separate layer
that the tools above do not need. It is offered only through the agent
`rimmod-strict` and the MCP toolset `full`; see
[docs/agent-workflow.md](docs/agent-workflow.md).

| Tool | Purpose |
|---|---|
| `rimallow.py` | allowlist/policy gate for write targets |
| `rimplan.py` | validate a typed plan (evidence IDs, XPath, ownership, checks) |
| `rimapply.py` | `plan`, `check`, `dry-run`, `apply`, `rollback` with hash pins and backups |
| `rimreceipt.py` | collect reports and hashes into a receipt outside Git |

### Build, stage and acceptance

`rwbuild.py` needs an explicit version-specific reference lock with paths and
SHA-256 values for every DLL the compiler uses; `rwbuild.py lock` writes it
from the installed game and the active profile. Build staging holds only the
mod DLL and `manifest.json`; `rwstage.py` combines it with the source mod into
a loadable directory.

```sh
rwbuild.py lock --profile "$RIMWORLD_MODSCONFIG" --output references-1.6.json
rwbuild.py Source/Example.csproj --version 1.6 \
  --references references-1.6.json --stage /path/to/staging
rwstage.py /path/to/staging --source-mod /path/to/source-mod \
  --output /path/to/loadable-mod --version 1.6
rwcheck mod /path/to/loadable-mod
rwaccept.py /path/to/loadable-mod --profile "$RIMWORLD_MODSCONFIG" --version 1.6 \
  --build-manifest /path/to/staging/manifest.json --ready "READY" \
  --output /path/to/acceptance.json
rwlog /path/from/log_evidence.log_path --json
```

A startup with the readiness marker establishes load evidence only. A named
Pickle scenario also needs a normal process exit and the matching passing
result. Use `rwstage.py --pickle-steps` for fixtures with custom steps; see
[acceptance/README.md](acceptance/README.md).

For static XML diagnostics through a profile:
`rwcheck --profile ModsConfig.xml --json --history patch FILE --package author.mod`.
It replays supported operations on raw Defs in load order; unsupported loader
behavior is reported as `unchecked`.

## OpenCode and the `rimmod` agent

`bin/rimcode` starts OpenCode with `XDG_CONFIG_HOME=$RIMKIT_ROOT/oc-home`, the
RimKit tools on `PATH`, and two defaults that keep a small model's context
clean: `OPENCODE_DISABLE_CLAUDE_CODE=1` (no `~/.claude` prompts/skills) and
`OPENCODE_DISABLE_MODELS_FETCH=1` (no online model catalog).

```sh
npm install -g opencode-ai     # checked with OpenCode 1.19.6
llama-server -m /path/to/model.gguf --host 127.0.0.1 --port 8080 -c 32768 --jinja
bin/rimcode mcp list           # rimkit: connected
bin/rimcode agent list         # rimmod, rimmod-strict (primary)
bin/rimcode run "task"         # agent rimmod, model llama/$RIMKIT_MODEL (default qwen38-27b)
bin/rimcode patch your.package.id Door "task"   # prompt pre-filled with context and scoped hits
```

- `opencode.json` declares the provider `llama` (OpenAI-compatible,
  `RIMKIT_LLM_URL`, default `http://127.0.0.1:8080/v1`; model `RIMKIT_MODEL`,
  default `qwen38-27b`; 32K context), the local MCP server `rimkit`, and loads
  `$RIMKIT_ROOT/AGENTS.md` plus the mod's `.rimkit/notes.md` as instructions, so
  the rules and the notes reach the model even after a restart.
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
`$XDG_CACHE_HOME/rimkit/`. `decomp/`, `bench/.runs/`, `metadata/bin|obj` and
OpenCode's `node_modules` are ignored.

## Documentation

| Document | Topic |
|---|---|
| [docs/setup.md](docs/setup.md) | dependencies, OpenCode, paths, smoke checks |
| [docs/agent-workflow.md](docs/agent-workflow.md) | mandatory change workflow, policy and plan format |
| [docs/architecture.md](docs/architecture.md) | which component owns which responsibility |
| [docs/game-modding.md](docs/game-modding.md) | RimWorld/ExtraMod modding guide (Russian) |
| [docs/decompilation.md](docs/decompilation.md) | decompiled snapshot and API lookup (Russian) |
| [docs/json-contract.md](docs/json-contract.md) | JSON envelope, statuses and exit codes |
| [docs/graph-and-rag.md](docs/graph-and-rag.md) | exact graph, context packs, evidence levels |
| [docs/templates.md](docs/templates.md) | template verification |
| [docs/troubleshooting.md](docs/troubleshooting.md) | common failures |
| [docs/doc-audit.md](docs/doc-audit.md) | documentation and prompt audit with recommendation status (Russian) |
| [docs/improvement-plan.md](docs/improvement-plan.md) | unified RimWorld 1.6 improvement plan: review, audit and portability (Russian) |
| [acceptance/README.md](acceptance/README.md) | in-game fixtures (Russian) |
| [bench/README.md](bench/README.md) | local-model benchmarks (Russian) |

## Limits

RimKit does not publish to Workshop, call Workshop APIs, store Workshop IDs,
run an automatic release pipeline or provide visual proof. JSON validity,
static IL, XML replay and an MCP handshake do not establish gameplay behavior.
Exact, inferred, unchecked and ambiguous facts stay separate; there are no
embeddings, vector databases or semantic ranking. Pickle runtime evidence is
blocked until `RimWorks.Pickle.dll` is installed.

## License

No license has been selected yet. Add one before publishing a public release.
