# RimKit 1.6 setup

RimKit targets RimWorld 1.6 only; 1.7 is outside this profile. Keep game
files, local mods, Workshop content, decompiled sources, reports and
generated indexes outside this repository.

## Dependencies

| Dependency | Needed by | Notes |
|---|---|---|
| Python ≥ 3.9 | all `bin/` tools | `graphlib` is used by `rwtest`; tested with 3.13 |
| `lxml` (Python) | `rwfind`, `rwcheck`, `rwtest`, `rwaccept.py`, `rimplan.py`, `rimapply.py`, index | `pip install lxml`; only `rimkit-mcp` itself is stdlib-only |
| ripgrep (`rg`) | `rwfind -s`, `rwfind --in`, `rimtrace.py` | must be on `PATH` |
| .NET SDK 8+ | `rwcheck cs/csproj`, `rwfind --signature`, `rwpeindex.py`, `rwbuild.py` | found via `RIMKIT_DOTNET`, then `~/.dotnet/dotnet`, then `dotnet` on `PATH`; `rwbuild.py --dotnet` overrides |
| `ilspycmd` 8.2 | `rwfind --dll`, decompiled snapshot | `RIMKIT_ILSPYCMD`, then `~/.dotnet/tools/ilspycmd`, then `PATH`; see [decompilation.md](decompilation.md) |
| RimWorld 1.6 (+ DLC, ExtraMod 1.6) | every game/profile lookup and check | external, never committed |
| Pickle 1.6 runtime (`RimWorks.Pickle.dll`) | named scenarios in `rwtest`/`rwaccept.py` | optional |
| OpenCode CLI | `bin/rimcode`, benchmarks | optional, see below |
| llama.cpp `llama-server` (OpenAI-compatible) | the `rimmod` agent | optional, `http://127.0.0.1:8080/v1` |

### OpenCode (optional)

`bin/rimcode` wraps `opencode` with `XDG_CONFIG_HOME=$RIMKIT_ROOT/oc-home`, so
OpenCode reads `oc-home/opencode/opencode.json` and the `rimmod` agent from
`oc-home/opencode/agents/`. Checked with OpenCode 1.19.6.

```sh
npm install -g opencode-ai        # or: curl -fsSL https://opencode.ai/install | bash
llama-server -m /path/to/model.gguf --host 127.0.0.1 --port 8080 -c 32768 --jinja
bin/rimcode mcp list              # expect: rimkit connected
bin/rimcode agent list            # expect: rimmod (primary)
bin/rimcode run "..."             # default agent rimmod, model llama/qwen38-27b
```

- The model ID in `opencode.json` is `qwen38-27b`; rename it there if your
  server reports another name. Tool calling needs a chat template that
  supports tools (`--jinja` in llama.cpp).
- On the first start OpenCode installs `@opencode-ai/plugin` into
  `oc-home/opencode/node_modules` (ignored by Git). This needs npm registry
  access once. The OpenAI-compatible provider is built into OpenCode.
- `opencode.json` loads `$RIMKIT_ROOT/AGENTS.md` as instructions, so the
  rules apply even when OpenCode runs from a mod directory.
- The `rimmod` agent denies the MCP `apply`/`rollback` tools (they need a
  host token the model cannot have); `rimapply.py` stays available through the
  CLI after explicit confirmation.
- `rimcode patch` sends its prompt through stdin. When scripting
  `rimcode run`/`opencode run` without a terminal, redirect stdin
  (`</dev/null`): otherwise `opencode run` waits for end of input.
- `rimcode` sets `OPENCODE_DISABLE_CLAUDE_CODE=1` (do not inject
  `~/.claude` prompts/skills into the small model) and
  `OPENCODE_DISABLE_MODELS_FETCH=1` (no online model catalog). Export either
  as `0` to restore OpenCode defaults.
- `RIMKIT_ROOT` must be set when `opencode` is started without `rimcode`; the
  MCP command and permissions use `{env:RIMKIT_ROOT}`.

## Paths

```sh
export RIMWORLD_STEAMAPPS="$HOME/.local/share/Steam/steamapps"
export RIMWORLD_DECOMP="$HOME/.local/share/rimkit/decomp/Assembly-CSharp"
export RIMWORLD_MODSCONFIG="$HOME/.config/unity3d/Ludeon Studios/RimWorld by Ludeon Studios/Config/ModsConfig.xml"
export PATH="$PWD/bin:$PATH"
export RIMKIT_ROOT="$PWD"
export XDG_CACHE_HOME="$HOME/.cache"
```

## Environment

Check the selected profile with `rwfind --context MOD` (MOD is a packageId,
for example `ludeon.rimworld`). Verify the installed
`Assembly-CSharp.dll` and, for PE decompilation, `ilspycmd`. A missing profile
or assembly is a blocker, not a passing empty result. Generated indexes and
reports belong outside Git.

The local MCP server is stdio-only. The smoke path is:

```sh
bin/rimcode mcp list
bin/rimkit-index.py index_build --request '{"assemblies":[],"metadata_indexes":[],"output":"/tmp/opencode/rimkit-a8-a9/index.json"}'
bin/rimkit-index.py graph_query --request '{"index":"/tmp/opencode/rimkit-a8-a9/index.json","query":"Fixture"}'
bin/rimkit-index.py build_context_pack --request '{"query":"Fixture","max_bytes":4096}'
```

`RIMWORLD_MODSCONFIG` selects the 1.6 profile, and `RIMKIT_ROOT` must contain
`bin/rimkit-mcp`. MCP stdout is JSON-RPC only. Generated indexes, reports,
scratch packages and receipts belong under `$RIMKIT_SCRATCH` (default
`/tmp/opencode/rimkit`) or the cache directory, never in Git. The MCP server
accepts paths below `$RIMKIT_SCRATCH`, `$XDG_CACHE_HOME/rimkit` and, for
existing reports, the older `/tmp/opencode/rimkit-a4-a6`, `-a7-*` and `-a8-a9`. Pickle runtime is installed separately:
the reference assembly does not provide `RimWorks.Pickle.dll` at runtime.

Pickle runtime is optional external runtime evidence; the index and context-pack pipeline does not require
it.

For local examples, use the active profile and installed local Mods; add the
Workshop root and ExtraMod `Mods/extra/1.6/Source` explicitly when needed. Generated
A7 indexes and reports belong under `/tmp/opencode/rimkit-a7-complete/`.
