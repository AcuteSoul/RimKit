# MCP tools

Which tools `tools/list` offers depends on `RIMKIT_MCP_TOOLSET` (`lookup`
by default, `work`, `full`; see [mcp.md](mcp.md#toolsets)). All tools return a
bounded MCP result containing the original RimKit report under `result`
(the structured content also repeats it as `source_report`), status, exit code, evidence, unknowns, warnings,
truncation state and mutation metadata. Paths are normalized and must remain
inside approved RimKit/game/cache roots.

| Tool | Mode | CLI owner | Confirmation |
|---|---|---|---|
| `rimkit.get_context` | read-only | `rwfind --context` | no |
| `rimkit.search_source` | read-only | `rwfind --in -s` | no |
| `rimkit.find_type` | read-only | `rwfind Type[.part]` (`all` → `--all`) | no |
| `rimkit.find_def` | read-only | `rwfind -d` (`mod` → `--in MOD`) | no |
| `rimkit.find_signature` | read-only | `rwfind --signature` | no |
| `rimkit.decompile_member` | read-only | `rwfind --dll` | no |
| `rimkit.trace` | read-only | `rimtrace.py` | no |
| `rimkit.check` | read-only | `rwcheck` (`cs`, `csproj`, `def`, `patch`, `mod`) | no |
| `rimkit.read_log` | read-only | `rwlog --json` | no |
| `rimkit.list_templates` | read-only | `rwtemplates.py` | no |
| `rimkit.inspect_patch_effect` | read-only | `rwcheck --history patch` | no |
| `rimkit.get_receipt` | read-only | receipt file read | no |
| `rimkit.build` | mutating artifact | `rwbuild.py` | host policy |
| `rimkit.stage` | mutating artifact | `rwstage.py` | host policy |
| `rimkit.test` | runtime | `rwtest` | host policy |
| `rimkit.accept` | runtime | `rwaccept.py` | host policy |
| `rimkit.create_plan` | preparation | `rimplan.py validate` | no |
| `rimkit.dry_run` | plan preview | `rimapply.py dry-run` | no apply |
| `rimkit.apply` | mutating | `rimapply.py apply` | `confirm: true` + host token |
| `rimkit.rollback` | mutating | `rimapply.py rollback` | `confirm: true` + host token |
| `rimkit.collect_receipt` | receipt artifact | `rimreceipt.py` | no |

`rimkit.test` exposes `ready`, `window`, `with`, `pickle`, `expect`, `keep`,
`output`, `max` and `idle`. `rimkit.accept` exposes readiness, Pickle
feature/scenario, probe, build manifest, save/reload report, isolated extras,
output and timing parameters. `rimkit.inspect_patch_effect` exposes
`profile`, `package`, `expect_matches` and `history_limit`.
`rimkit.stage` exposes `pickle_steps`, which maps to `rwstage.py
--pickle-steps`. `rimkit.list_templates` exposes `references` (pinned DLL
lock, required for C# tasks), `mods_config` (required for XML tasks) and
`set` (`KEY=VALUE` template slots). `rimkit.test` always requests the JSON
report from `rwtest`.

Tool schemas are returned by `tools/list`. Every call preserves CLI failures
such as `invalid_input`, `not_found`, `profile_missing`, `unchecked`,
`approval_required`, `runtime_failed`, `tool_failure`, `stale_index` and
`ambiguous`. Output caps are visible through `truncated` and
`continuation_unavailable`.

Example:

```json
{"name":"rimkit.search_source","arguments":{"mod":"ExampleMod","term":"CompThing"}}
```

## A7 deterministic read-only tools

The adapter exposes these additional read-only tools:

| Tool | Purpose |
|---|---|
| `rimkit.index_build` | Build an exact metadata index from explicit inputs |
| `rimkit.index_status` | Check index freshness |
| `rimkit.graph_query` | Query indexed graph facts |
| `rimkit.find_def_links` | Return Def/class links with exact/inferred/unchecked status |
| `rimkit.find_il_edges` | Query static IL edge records |
| `rimkit.patch_history` | Preserve `rwcheck --json --history patch` operations |
| `rimkit.search_local_examples` | Bounded exact source/XML search |
| `rimkit.build_context_pack` | Build a deterministic byte-bounded evidence pack |
| `rimkit.check_release` | Check a local 1.6 release candidate and hashes |

All are read-only. Inputs are path-normalized by the existing MCP allowlist.
Outputs preserve schema-1 envelope compatibility and include bounded results,
evidence IDs, provenance, stale status and unknowns. No tool performs semantic
retrieval, embeddings, vector search or model execution.

`rimkit.check_release` accepts `package`, optional `manifest` and optional
`previous` paths. It returns sorted file hashes/sizes, metadata, missing and
unexpected files, warnings, unknowns, evidence and an optional local diff. It
is read-only with respect to the package and has no publish, upload, Workshop
API or credential path.

`rimkit.find_def_links` reports direct bindings as exact only with verified
type metadata. ParentName and source-text references remain inferred unless
independently verified; absent class is unchecked and duplicate names are
ambiguous. `rimkit.find_il_edges` is static IL only. Local examples include
package activity, file hash and matched line. Context packs deduplicate
evidence and enforce their byte cap.

Typical workflow: exact source/signature lookup, graph query, patch history,
then context pack. `tools/list` establishes discovery; each call must still be
checked for its own status and evidence.
