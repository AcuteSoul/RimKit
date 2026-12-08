# Troubleshooting

* `stale_index`: rebuild after changing a DLL, source manifest, profile or
  index schema. Do not use the old records as trusted evidence.
* `source_missing` or `profile_missing`: check `RIMKIT_DECOMP`,
  `RIMWORLD_STEAMAPPS` and `RIMWORLD_MODSCONFIG`; verify the profile is 1.6.
* `unchecked`: static replay encountered an unsupported loader operation or
  incomplete input. It is not a successful patch result.
* Empty local-example results do not prove that a mod has no implementation.
  Check the selected roots and limits.
* For MCP, inspect only JSON-RPC on stdout and the session audit/report paths
  under the configured cache. The adapter rejects traversal and symlink paths.
* A successful `tools/list` proves discovery only. Call the requested tool and
inspect its status, provenance, evidence IDs, limits and unknowns.

`ambiguous` means duplicate package/Def identity and requires a qualified
input. `unresolved` IL targets are retained static facts, not runtime
failures. If `RimWorks.Pickle.dll` is unavailable, runtime/Pickle claims
remain blocked.

```sh
RIMKIT_ROOT="$PWD" bin/rimcode mcp list
rimkit find --context MOD --json
test -f "$RIMWORLD_STEAMAPPS/common/RimWorld/RimWorldLinux_Data/Managed/Assembly-CSharp.dll"
rimkit index index_status --request '{"index":"'"$RIMKIT_SCRATCH"'/index.json"}'
rimkit release /path/to/release --json
```

Protocol mismatch means the client version is unsupported; tool not found
means `tools/list` and the client disagree. An unknown Def class is unchecked;
an unresolved IL edge is static unresolved evidence. Empty local examples
require checking roots and limits. `apply approval required` needs the host
confirmation token; a refused rollback means backup/hash pins no longer
match. A receipt hash mismatch means inspect retained report bytes and rerun
receipt collection. Missing `ilspycmd`, `Assembly-CSharp.dll`, profile or
Pickle runtime are external blockers.

* `rimcode` starts slowly or hangs offline: it already sets
  `OPENCODE_DISABLE_MODELS_FETCH=1`; when calling `opencode` directly, set it
  yourself. The first `opencode` start also installs `@opencode-ai/plugin`
  into `oc-home/opencode/node_modules` (npm registry access needed once).
* `command not found: rimkit`: put `$RIMKIT_ROOT/bin` on `PATH` (`rimcode`
  does it). Old names such as `rwfind` and `rwcheck` still work and run the
  same code as `rimkit find` and `rimkit check`. Strict-layer tools keep their
  suffix (`rimplan.py`, `rimallow.py`).
* `rimkit find -s` says the game C# is missing: run `rimkit decomp`.
* `rimkit.list_templates` returns `tool_failure`: pass `references` (pinned
  DLL lock) for C# tasks or `mods_config` for XML tasks; the CLI reason is in
  `warnings`.
* `rimkit check cs`/`rimkit find --dll` cannot find .NET: set `RIMKIT_DOTNET` and
  `RIMKIT_ILSPYCMD`, or put `dotnet`/`ilspycmd` on `PATH`; `~/.dotnet` is
  checked first.
* `opencode run` hangs in a script: it reads stdin until EOF without a
  terminal; add `</dev/null` or pipe the prompt in.
* MCP `path is outside the RimKit allowlist`: place generated files under
  `$RIMKIT_SCRATCH` (default `<system temp>/rimkit`) or `$XDG_CACHE_HOME/rimkit`.
