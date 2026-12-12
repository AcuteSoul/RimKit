# RimKit 1.6 setup

RimKit targets RimWorld 1.6 only; 1.7 is outside this profile. Keep game
files, local mods, Workshop content, decompiled sources, reports and
generated indexes outside this repository.

## Dependencies

| Dependency | Needed by | Notes |
|---|---|---|
| Python ≥ 3.9 | every `rimkit` command | `graphlib` is used by `rimkit test`; tested with 3.13 |
| `lxml` (Python) | `rimkit find`, `rimkit check`, `rimkit test`, `rimkit accept`, `rimplan.py`, `rimapply.py`, index | `pip install lxml`; only `rimkit-mcp` itself is stdlib-only |
| ripgrep (`rg`) | `rimkit find -s`, `rimkit find --in`, `rimkit trace` | must be on `PATH` |
| .NET SDK 8+ | `rimkit state`, C# mechanics review, `rimkit check cs/csproj`, `rimkit find --signature`, `rwpeindex.py`, `rimkit build` | found via `RIMKIT_DOTNET`, then `~/.dotnet/dotnet`, then `dotnet` on `PATH`; `rimkit build --dotnet` overrides |
| `ilspycmd` 8.2 | `rimkit find --dll`, decompiled snapshot | `RIMKIT_ILSPYCMD`, then `~/.dotnet/tools/ilspycmd`, then `PATH`; see [decompilation.md](decompilation.md) |
| RimWorld 1.6 (+ DLC and mods as needed) | every game/profile lookup and check | external, never committed |
| Pickle 1.6 runtime (`RimWorks.Pickle.dll`) | named scenarios in `rimkit test`/`rimkit accept` | optional |
| OpenCode CLI | `bin/rimcode`, benchmarks | optional, see below |
| llama.cpp `llama-server` (OpenAI-compatible) | the `rimmod` agent | optional, `http://127.0.0.1:8080/v1` |

### OpenCode (optional)

`bin/rimcode` wraps `opencode` with `XDG_CONFIG_HOME=$RIMKIT_ROOT/oc-home`, so
OpenCode reads `oc-home/opencode/opencode.json` and the `rimmod` and
`rimmod-strict` agents from `oc-home/opencode/agents/`. Checked with OpenCode 1.19.6.

```sh
npm install -g opencode-ai        # or: curl -fsSL https://opencode.ai/install | bash
llama-server -m /path/to/model.gguf --host 127.0.0.1 --port 8080 -c 32768 --jinja
bin/rimcode mcp list              # expect: rimkit connected
bin/rimcode agent list            # expect: rimmod, rimmod-strict (primary)
bin/rimcode run "..."             # default agent rimmod, model llama/$RIMKIT_MODEL
```

- The model comes from `RIMKIT_MODEL` (default `qwen38-27b`) and the
  endpoint from `RIMKIT_LLM_URL` (default `http://127.0.0.1:8080/v1`); set
  them if your server reports another name or port. Tool calling needs a chat template that
  supports tools (`--jinja` in llama.cpp).
- On the first start OpenCode installs `@opencode-ai/plugin` into
  `oc-home/opencode/node_modules` (ignored by Git). This needs npm registry
  access once. The OpenAI-compatible provider is built into OpenCode.
- `opencode.json` loads `$RIMKIT_ROOT/AGENTS.md` as instructions, so the
  rules apply even when OpenCode runs from a mod directory.
- `rimmod` gets the MCP `lookup` toolset (`RIMKIT_MCP_TOOLSET`) and may edit
  only outside RimKit, the decompilation, the game, Workshop and user data.
  `rimmod-strict` cannot edit; `rimapply.py` applies its plans through the
  CLI after explicit confirmation.
- `rimcode patch` sends its prompt through stdin. When scripting
  `rimcode run`/`opencode run` without a terminal, redirect stdin
  (`</dev/null`): otherwise `opencode run` waits for end of input.
- `rimcode` sets `OPENCODE_DISABLE_CLAUDE_CODE=1` (do not inject
  `~/.claude` prompts/skills into the small model) and
  `OPENCODE_DISABLE_MODELS_FETCH=1` (no online model catalog). Export either
  as `0` to restore OpenCode defaults.
- `RIMKIT_ROOT`, `RIMKIT_PYTHON`, `RIMKIT_MODEL`, `RIMKIT_LLM_URL` and the
  `RIMKIT_PROTECT_*` folders must be set when `opencode` is started without
  `rimcode`; the config uses them through `{env:...}` (`RIMKIT_PYTHON` is the
  interpreter that starts `rimkit-mcp`).

### Windows

Supported: Linux and Windows. macOS paths are described in `lib/rimkit/env.py`
but not maintained or tested.

- Install Python 3.9+ (python.org, with the `py` launcher), `pip install -r
  requirements.txt`, ripgrep (`winget install BurntSushi.ripgrep.MSVC`) and,
  for C#, the .NET 8 SDK.
- `rimkit`, `rimcode` and `rimkit-mcp` have `.cmd` launchers in `bin/` (so do
  the old names `rwfind`, `rwcheck`, `rwlog`, `rwtest`); with `bin` on `PATH`
  every `rimkit <command>` works in cmd and PowerShell. The launchers use
  `RIMKIT_PYTHON`, else `py -3`, else `python`.
- OpenCode runs its shell tool in Git Bash. `rimcode` writes Git Bash
  launchers for every RimKit command into `%RIMKIT_SCRATCH%\shims` and puts
  them first on `PATH`, so the model calls `rimkit find`, `rimkit build` and the
  rest by the same names as on Linux. If OpenCode picks WSL bash instead,
  set `SHELL` (and `OPENCODE_GIT_BASH_PATH`) to Git Bash's `bash.exe`.
- `rimcode` sets `PYTHONUTF8=1`: tools print UTF-8 whatever the console
  code page is.
- `rimkit test` adds the mod to the game's `Mods` folder as a directory junction
  (no administrator rights needed) and removes it afterwards; the running-game
  check uses `tasklist`.
- Not yet verified on a real Windows install of the game: `rimkit test`, `rimkit accept`
  and `rimcode` with OpenCode. Unit tests run on Windows in CI, except the strict
  layer (`rimplan.py`, `rimallow.py`, `rimapply.py`, `rimreceipt.py`: Linux only)
  and tests that fake the game or .NET with shell scripts.

## Paths

All tools resolve the game and user data in one place, `lib/rimkit/env.py`.
`rimkit env` prints the result; `rimkit doctor` also checks it.
First match wins:

1. `RIMWORLD_GAME`: the game folder itself (Steam, GOG, DRM-free, any disk);
2. `RIMWORLD_STEAMAPPS`: a Steam library; the game is `common/RimWorld`;
3. the platform's Steam libraries (Linux `~/.local/share/Steam`,
   `~/.steam/steam`, Flatpak; Windows `Program Files (x86)/Steam`; macOS
   `~/Library/Application Support/Steam`) and every library listed in their
   `libraryfolders.vdf`.

`RIMWORLD_WORKSHOP` overrides the Workshop folder (default
`<library>/workshop/content/294100`, none for a non-Steam game).
`RIMWORLD_DATA` overrides the user data folder with `Config`, `Saves` and
`Player.log`; `RIMWORLD_MODSCONFIG` picks one `ModsConfig.xml`. The game
layout (`RimWorldLinux_Data`, `RimWorldWin64_Data`, `RimWorldMac.app`) is
detected from the files present. Dependencies such as Harmony are found by
`packageId` (`brrainz.harmony`) in the active profile, in `Mods/` or the
Workshop, not by a Workshop ID.

```sh
export PATH="$PWD/bin:$PATH"
export RIMKIT_ROOT="$PWD"
# only when the defaults do not find the game or its data:
# export RIMWORLD_GAME="/path/to/RimWorld"
# export RIMWORLD_DATA="/path/to/RimWorld by Ludeon Studios"
rimkit decomp     # or: export RIMKIT_DECOMP=/path/to/decomp/Assembly-CSharp
rimkit doctor
```

Install Python dependencies with `python3 -m pip install -r requirements.txt`.

## Reference lock for C# builds

`rimkit build` builds only against pinned DLLs. `rimkit build MODFOLDER`
writes the lock itself (`MODFOLDER/.rimkit/references-1.6.json`, from the
profile `rimkit doctor` shows), builds in `MODFOLDER/.rimkit/build` and copies
the DLL to `MODFOLDER/1.6/Assemblies`. For a project outside a mod folder make
the lock yourself; `--profile` is only needed for another ModsConfig.xml:

```sh
rimkit lock --output references.json [--profile ModsConfig.xml] \
    [--mod author.othermod=Other.dll] [--relative]
rimkit build Source/MyMod.csproj --references references.json --stage STAGEDIR
```

The lock pins `Assembly-CSharp.dll` and the Unity modules from the game's
`Managed` folder and `0Harmony.dll` of the active `brrainz.harmony`, each with
SHA-256. `--mod PACKAGE[=File.dll]` adds DLLs of another active mod.
Regenerate the lock after a game or Harmony update: `rimkit build` refuses a
lock whose hashes no longer match.

## Environment

Check the selected profile with `rimkit find --context MOD` (MOD is a packageId,
for example `ludeon.rimworld`). Verify the installed
`Assembly-CSharp.dll` and, for PE decompilation, `ilspycmd`. A missing profile
or assembly is a blocker, not a passing empty result. Generated indexes and
reports belong outside Git.

The local MCP server is stdio-only. The smoke path is:

```sh
bin/rimcode mcp list
rimkit index index_build --request '{"assemblies":[],"metadata_indexes":[],"output":"'"$RIMKIT_SCRATCH"'/index.json"}'
rimkit index graph_query --request '{"index":"'"$RIMKIT_SCRATCH"'/index.json","query":"Fixture"}'
rimkit index build_context_pack --request '{"query":"Fixture","max_bytes":4096}'
```

`RIMWORLD_MODSCONFIG` selects the 1.6 profile, and `RIMKIT_ROOT` must contain
`bin/rimkit-mcp`. MCP stdout is JSON-RPC only. Generated indexes, reports,
scratch packages and receipts belong under `$RIMKIT_SCRATCH` (default
`<system temp>/rimkit`; `rimcode` uses `/tmp/opencode/rimkit` for OpenCode) or the cache directory, never in Git. The MCP server
accepts paths below `$RIMKIT_SCRATCH`, `$XDG_CACHE_HOME/rimkit` and, for
Pickle runtime is installed separately:
the reference assembly does not provide `RimWorks.Pickle.dll` at runtime.

Pickle runtime is optional external runtime evidence; the index and context-pack pipeline does not require
it.

For local examples, use the active profile and installed local Mods; add the
Workshop root and source-package `Source/` folders (`rimkit find --context PACKAGE`) explicitly when needed. Generated
Indexes and reports belong under `$RIMKIT_SCRATCH`.

## Session notes

Run `rimkit note --source Source/Work.cs "35 CanReserve checks the target"`
inside a mod. The source path is relative to the shell's working directory
and must resolve inside that mod. The notebook stores its mod-relative path
and SHA-256. Plain `rimkit note "open question"` still works.

At startup `rimcode` reads the nearest mod's notebook. For `rimcode patch`
it uses the resolved target mod. It creates a temporary instruction file
for OpenCode and removes it when the launcher exits. Preview it with
`rimkit notes --brief` or change the preview size with `--limit BYTES`.
The newest entries fit first, up to 1600 UTF-8 bytes by default.

A changed or missing file gives `STALE`. Untracked notes say `unverified`.
An unchanged source hash says nothing about dependencies, load order or
gameplay. Reread relevant files before relying on old observations.
The full notebook remains available through `rimkit notes`.
