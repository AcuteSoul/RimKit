# Troubleshooting

Start with the command that failed, its working directory and its first
diagnostic. Run `rimkit env` and `rimkit doctor` in the same terminal.
The [first-run guide](first-run.ru.md) includes expected output without a game.
Before sharing logs or reports, remove personal paths and private content.

## Installation and profile

| Symptom | Next step |
|---|---|
| Command missing or a different checkout runs | Check `command -v rimkit` in Bash or `Get-Command rimkit` in PowerShell. Restore the [terminal settings](setup.md#returning-to-the-project). |
| `lxml` missing despite a successful install | Use the active environment's `python -m pip install -r requirements.txt` from the kit. On Windows use `& $env:RIMKIT_PYTHON -m pip install -r requirements.txt` with the interpreter selected in setup. |
| `doctor` fails after a successful offline smoke | Read each `FAIL` row. Full diagnostics check SDK, game DLLs and profile too. Optional tools can show warnings even when the summary is ready. |
| `profile_missing` | Check `rimkit env mods_config`, the file's version and active list. Start RimWorld once if the default profile has never been created. |
| Wrong installation | Compare `rimkit env game`, `rimkit env managed_dir` and `rimkit env workshop`. An explicit `RIMWORLD_GAME` takes precedence over Steam discovery. |
| Ambiguous package or wrong load folders | Inspect `rimkit find --context .` in your copy and `rimkit find --context PACKAGE` for the installed ID. Check both Mods and Workshop, the selected version and conditional load folders. |
| Missing game source | Check `RIMKIT_DECOMP` and the [dedicated output directory](setup.md#game-source) before running `rimkit decomp`. For one member use `rimkit find --signature DLL TYPE MEMBER` or `rimkit find --dll DLL TYPE MEMBER`. |
| `stale_index` | Rebuild from the selected inputs after a DLL, source manifest, profile or schema change. Check `RIMKIT_INDEX_FILE` for an old override. |

## Lookup and checks

- **Nothing changed or no Git repository.** Use `rimkit check .` at a mod
  root with `About/About.xml`. For one file supply its path. Plain
  `rimkit check` only considers Git changes under the current directory.
  A skipped file has no successful validation of its own.
- **Trace exits 1 with matches.** Inspect `status`, warnings and unknowns.
  `unchecked` can include useful declarations, source hits or static
  callers. For `source_missing` check the input folders. A new empty
  scaffold has no implementation to trace. See [mechanics](mechanics.md).
- **State lookup is ambiguous.** Use the exact field spelling and
  `rimkit state . FIELD --type Namespace.Owner --json`. Review unresolved
  references, syntax diagnostics and truncation. For a mechanics review,
  exit 1 can mean a risk signal or incomplete analysis.
- **XPath matched zero nodes.** Compare raw XML with
  `rimkit find -d NAME --effective --mod .`. A field inherited later
  may be absent from the raw child. Review [patch history](effective.md)
  before changing a shared parent. A partial replay leaves later effects
  uncertain.
- **Missing template prerequisites.** Run `rimkit template TASK` in
  the mod. Supply `--references LOCK` for C# or `--mods-config FILE` for
  Def and patch XML if defaults are unavailable. MCP uses `references`
  and `mods_config`. Inspect the producer diagnostic in `warnings`.

## Build and package

- **SDK missing.** Check `dotnet --list-sdks` and `dotnet --version` from
  the project. Verify any `global.json`, `RIMKIT_DOTNET` and local
  `~/.dotnet` installation. The compiler needs an SDK. Game assemblies
  still target `net472`. Check NuGet access for the initial restore.
- **Git exits 128 or cannot verify HEAD.** Run `git rev-parse --verify HEAD`
  from the project. Follow [first build](setup.md#reference-lock-for-c-builds)
  for a new scaffold. An empty Git repository has no revision to record.
- **Missing Harmony or mismatched lock.** Confirm a single active
  `brrainz.harmony` with a 1.6 `0Harmony.dll`. Recreate an explicit lock
  after dependency changes. Inspect the selected DLLs before rebuilding.
- **CS0246 for a type in the same project.** Check the whole source
  folder with `rimkit check cs Source/MyMod`. Check spelling, references
  and selected assemblies if it still fails.
- **No build in .rimkit/build.** For C# run `rimkit build .` first. For
  XML-only mods assemble a clean package manually. Validate the package
  directory with `rimkit release check DIR`. Source trees include files
  that do not belong in the release. Stage needs a fresh output directory
  with an existing parent.

## Isolated startup

1. Run `rimkit test . --dry`. This still resolves Harmony, Core, dependencies
   and extra IDs. A different installed copy of the target ID blocks the
   test. Use a separate test installation if needed.
2. Close RimWorld before the real run. Start Steam if the plan uses
   Workshop content. If the game cannot initialize graphics, try
   `rimkit test . --window --keep` on a working display.
3. Check `rimkit log --last-test` after a launch. A setup failure or dry
   run may leave an older snapshot. Match the run directory and timestamps.
   Without `--last-test`, the default log is the user's normal Player.log.
   For `harmony_missing`, verify actual load order and assembly availability.
4. For a named scenario, check the exact name and installed Pickle runtime.
   A reference assembly alone cannot supply `RimWorks.Pickle.dll` at runtime.
   See [acceptance](../acceptance/README.md) for probes and save/reload.

## OpenCode and MCP

- Check `rimcode mcp list` and `rimcode agent list` separately. On first
  start allow for the npm plugin install. In noninteractive Bash scripts
  use `rimcode run "task" </dev/null` to avoid waiting on stdin.
- If the server connects but the agent cannot call tools, verify the
  endpoint, model ID and chat template in [setup](setup.md#opencode-optional).
  Inspect [tools/list](mcp.md#toolsets) for the active set. Client naming
  may replace dots. Some commands are CLI-only.
- For a path outside the [MCP roots](security-model.md#paths-and-permissions),
  use an installed package ID or the CLI in your working copy. Keep
  generated reports in scratch. Check the client protocol and keep stdio
  stdout free of anything except JSON-RPC.
- If a repeated lookup says `unchanged` after context loss, request
  `full_view: true`. For `rimkit evidence ID` use the report hash, same user
  and cache base. Select a smaller field if the value exceeds 4096 bytes.
- For [strict operations](agent-workflow.md), approval requires a separate
  confirmed call with a host token. If backup or receipt hashes differ,
  inspect the original files and retained reports before proceeding.
