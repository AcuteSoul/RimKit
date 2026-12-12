# RimKit 1.6 setup

Use the `development/1.6` branch for RimWorld 1.6 on Linux or Windows.
Keep the checkout, editable mod and game installation in separate directories.
For a first installation follow the [terminal commands](../README.md#quick-start)
or the [Russian walkthrough](first-run.ru.md). These instructions assume
`rimkit --help` resolves to this checkout.

## Returning to the project

Start at the root of RimKit. Reuse the environment created in the quick start.
After a dependency update rerun the corresponding pip command there.

```bash
source ../.venv-rimkit/bin/activate
export RIMKIT_ROOT="$PWD" PATH="$PWD/bin:$PATH"
command -v rimkit
```

```powershell
$env:RIMKIT_PYTHON = (Resolve-Path ..\.venv-rimkit\Scripts\python.exe).Path
$env:RIMKIT_ROOT = $PWD.Path
$env:Path = "$env:RIMKIT_ROOT\bin;$env:Path"
Get-Command rimkit
```

Restore any custom paths below in the same shell. Change into your own mod
before running checks, building or starting `rimcode`.

## Dependencies

| Dependency | Needed by | Notes |
|---|---|---|
| Python | all commands | CI uses 3.12. The diagnostic checks for at least 3.9. Prefer 3.12 for the Windows launcher and helpers. |
| `lxml` (Python) | `rimkit find`, `rimkit check`, `rimkit test`, `rimkit accept`, `rimplan.py`, `rimapply.py`, index | `pip install lxml`; only `rimkit-mcp` itself is stdlib-only |
| ripgrep (`rg`) | `rimkit examples`, `rimkit find -s`, `rimkit find --in`, `rimkit trace` | must be on `PATH` |
| .NET SDK 8+ | `rimkit state`, C# mechanics review, `rimkit check cs/csproj`, `rimkit find --signature`, `rwpeindex.py`, `rimkit build` | found via `RIMKIT_DOTNET`, then `~/.dotnet/dotnet`, then `dotnet` on `PATH`; `rimkit build --dotnet` overrides |
| `ilspycmd` 8.2 | `rimkit find --dll`, decompiled snapshot | `RIMKIT_ILSPYCMD`, then `~/.dotnet/tools/ilspycmd`, then `PATH`; see [decompilation.md](decompilation.md) |
| RimWorld 1.6 (+ DLC and mods as needed) | every game/profile lookup and check | external, never committed |
| Pickle 1.6 runtime (`RimWorks.Pickle.dll`) | named scenarios in `rimkit test`/`rimkit accept` | optional |
| Git | `rimkit check` without paths and `rimkit build` | builds require an existing commit in the project worktree |
| Harmony 2 | reference lock and isolated load order | active in the selected profile for lock generation, installed for `test` |
| OpenCode CLI | `bin/rimcode` | optional, see below |
| llama.cpp `llama-server` (OpenAI-compatible) | the `rimmod` agent | optional, `http://127.0.0.1:8080/v1` |

## OpenCode (optional)

You can run every RimKit CLI example without an agent. For the bundled
agent install OpenCode (configuration tested with 1.19.6). Supply your own
tool-capable model and a llama.cpp server or compatible endpoint.
The launcher does not install model weights.

In a separate terminal, install OpenCode once and start the server with
a real GGUF path. Keep it running. The alias below matches the launcher.

```sh
npm install -g opencode-ai
llama-server -m /path/to/model.gguf --alias qwen38-27b --host 127.0.0.1 --port 8080 -c 32768 --jinja
```

For another server set `RIMKIT_MODEL` to the ID returned by its
`/v1/models` route and `RIMKIT_LLM_URL` to its base URL (default
`http://127.0.0.1:8080/v1`). The launcher adds the provider prefix
`llama/` in OpenCode. A compatible chat template must support tool calls.
Keep prompts and local source on a trusted endpoint. OpenCode may need
npm registry access on first use to install `@opencode-ai/plugin`.

From the mod directory in the configured RimKit terminal, try each step.

```sh
rimcode mcp list
rimcode agent list
rimcode run "Read only. Use rimkit find --context . and report package ID and selected folders."
```

Look for a connected `rimkit` server and the agents `rimmod` (default)
and `rimmod-strict`. Compare the answer to `rimkit find --context .`.
Discovery alone does not test inference or tool use. The normal agent
can edit files. Check [permissions](security-model.md) and review any diff.

For a specific local Def replace `MyMod_Inspect` with its exact name.

```sh
rimcode patch . MyMod_Inspect "Trace the reservation and cancellation paths. Report sources only."
```

`patch` resolves the target, includes a bounded trace in the prompt and
starts `opencode run`. It can start with an unchecked trace when the mod
resolved. The requested task determines what the agent attempts.
For the trace alone use `rimkit trace . MyMod_Inspect --compact`.
In noninteractive Bash scripts use `rimcode run "task" </dev/null` to
signal end of input. The patch wrapper supplies its own stdin.

The [launcher](../bin/rimcode) sets `XDG_CONFIG_HOME` to `oc-home/`, adds
the checkout's commands to PATH and supplies the Python interpreter,
protected paths, [instructions](../AGENTS.md) and [brief notes](#session-notes)
to the [OpenCode config](../oc-home/opencode/opencode.json).
It defaults `OPENCODE_DISABLE_CLAUDE_CODE` and
`OPENCODE_DISABLE_MODELS_FETCH` to 1. Set either to 0 to opt back in.

### Small context windows

The supplied OpenCode model limits are 32768 context and 4096 output
tokens. Match the client configuration and inference server to the actual
model. `RIMKIT_CONTEXT_TOKENS` only selects a [reply budget](mcp.md#reading-a-lookup).
For example, set it to `8192` to request smaller lookup text.
`rimcode` already sets `RIMKIT_REPLY_STYLE=brief`,
`RIMKIT_STRUCTURED=compact`, `RIMKIT_INCREMENTAL=1` and `RIMKIT_MCP_TOOLSET=lookup` by default.
Use `full_view: true` on a lookup if the previous reply has fallen out of
context. For repeatable model experiments see [benchmarks](../bench/README.md).

## Windows

Supported: Linux and Windows. macOS paths are described in `lib/rimkit/env.py`
but not maintained or tested.

- Use the [PowerShell setup](../README.md#quick-start). Install ripgrep (`winget install BurntSushi.ripgrep.MSVC`) and,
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

Use absolute paths so that changing directories does not change the inputs.
Set only the overrides you need. `RIMWORLD_STEAMAPPS` points to the
`steamapps` directory itself.

```bash
export RIMWORLD_GAME="/path/to/RimWorld"
export RIMWORLD_MODSCONFIG="/path/to/Config/ModsConfig.xml"
```

```powershell
$env:RIMWORLD_GAME = "D:\Games\RimWorld"
$env:RIMWORLD_MODSCONFIG = "D:\Profiles\Test\Config\ModsConfig.xml"
```

```sh
rimkit env
rimkit doctor
rimkit find --context ludeon.rimworld
```

Check the resolved game folder, `managed_dir`, `mods_config`, version,
active packages and any duplicate installations. A first game launch
can create the default profile. Run `rimkit find --context .` in the
mod to inspect the actual root, activation, load folders and dependencies.
A package ID selects an installed copy. A directory can select a local
candidate. The test runner refuses a different installed copy of that ID.

`doctor` exits 1 if any required row fails. Warnings can still matter
for the task, especially inactive Harmony, missing ILSpy, a stale snapshot
or an unavailable game executable. An offline smoke run only needs a
subset of this environment. See [troubleshooting](troubleshooting.md).

| Data | Default location |
|---|---|
| Scratch | `rimkit env scratch` in the current environment. The CLI uses the system temp directory plus `rimkit`. The launcher defaults to `/tmp/opencode/rimkit` on Linux or `%TEMP%\opencode\rimkit` on Windows. Set `RIMKIT_SCRATCH` to override. |
| Cached lookup reports and audits | `$XDG_CACHE_HOME/rimkit/mcp/` |
| Isolated runs and latest snapshot | `$XDG_CACHE_HOME/rwtest/run-…/` with `--keep`, and `$XDG_CACHE_HOME/rwtest/last-test.log` |
| C# build and notes | `MOD/.rimkit/` |
| Benchmark outputs | current directory unless `--output` specifies another location |

The cache base defaults to `~/.cache`. Changing it also changes where
`rimkit evidence` and `rimkit log --last-test` look. The MCP server has
its own [path checks](security-model.md#paths-and-permissions).

## Game source

Install ILSpy once for local decompilation and `find --dll`. Read the
output directory warning below before generating a snapshot.

```sh
dotnet tool install -g ilspycmd --version 8.2.0.7535
rimkit decomp
rimkit doctor
rimkit find -s 'PawnCanOpen('
```

**Reserve the whole snapshot directory for RimKit.** The default output
is `decomp/` in this checkout. `rimkit decomp --output DIR` replaces
the entire DIR on refresh. Point `RIMKIT_DECOMP` at `DIR/Assembly-CSharp`
for subsequent lookups. With that variable set, a bare `rimkit decomp`
uses its **parent directory** as the output. Never use a shared directory
or a project root for that output. Run again after a game update and
check the hash with `doctor`. [More on source and PE lookup](decompilation.md).

## Reference lock for C# builds

`rimkit build .` expects one SDK-style `net472` library under
`Source/*.csproj` or `Source/*/*.csproj`. It records the current Git
revision and verifies it again after compilation. In a **fresh standalone
C# scaffold** from `rimkit new`, review the files and make the first
local commit if the project does not already have a Git history.

```sh
git init
git add About LoadFolders.xml 1.6 Source AGENTS.md .gitignore
git status --short
git commit -m "Create RimWorld 1.6 mod scaffold"
```

Git needs your author name and email. Use only trusted build inputs.
The first MSBuild restore may need access to NuGet for framework reference
assemblies. A successful build puts the following files in the mod.

| Path | Purpose |
|---|---|
| `.rimkit/references-1.6.json` | generated paths and SHA-256 values for the game, Unity modules and active Harmony |
| `.rimkit/build/` | built DLL and manifest with compiler inputs and Git revision |
| `1.6/Assemblies/` | installed copy of the mod DLL |

The folder command regenerates the lock unless `--references` is supplied.
For an explicit project, use an existing output parent and a separate stage.
For a scaffold named MyMod run these commands from its root.

```sh
rimkit lock --output .rimkit/references-1.6.json
rimkit build Source/MyMod/MyMod.csproj --references .rimkit/references-1.6.json --stage .rimkit/explicit-build
```

The explicit stage holds build artifacts. Use `rimkit stage .rimkit/explicit-build
--source-mod . --output ../MyMod-package` to combine them with loadable files.
For the folder workflow see [build and packaging](../README.md#build-test-and-package).
Use `--profile PATH` for another profile and `--mod author.othermod=Other.dll`
when generating a lock for an additional active dependency. Regenerate
explicit locks when the DLLs change. The build rejects mismatched hashes.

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

A changed or missing file gives `STALE`. Notes without a source say `unverified`.
An unchanged source hash says nothing about dependencies, load order or
gameplay. Reread relevant files before relying on old observations.
The full notebook remains available through `rimkit notes`.
