# Troubleshooting

* `stale_index`: rebuild after changing a DLL, source manifest, profile or
  index schema. Do not use the old records as trusted evidence.
* `source_missing` or `profile_missing`: check `RIMWORLD_DECOMP`,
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
RIMKIT_ROOT=/home/acutesoul/Projects/RimKit bin/rimcode mcp list
bin/rwfind --context MOD --json
test -f "$RIMWORLD_STEAMAPPS/common/RimWorld/RimWorldWin64_Data/Managed/Assembly-CSharp.dll"
bin/rimkit-index.py index_status --request '{"index":"/tmp/opencode/rimkit-a8-a9/index.json"}'
bin/rimrelease.py check /path/to/release --json
```

Protocol mismatch means the client version is unsupported; tool not found
means `tools/list` and the client disagree. An unknown Def class is unchecked;
an unresolved IL edge is static unresolved evidence. Empty local examples
require checking roots and limits. `apply approval required` needs the host
confirmation token; a refused rollback means backup/hash pins no longer
match. A receipt hash mismatch means inspect retained report bytes and rerun
receipt collection. Missing `ilspycmd`, `Assembly-CSharp.dll`, profile or
Pickle runtime are external blockers.
