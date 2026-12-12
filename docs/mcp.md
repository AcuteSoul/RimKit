# RimKit local MCP

RimKit exposes one local stdio MCP server, `bin/rimkit-mcp`, for the
RimWorld 1.6 workflow. It is an adapter over the existing commands and
negotiates MCP `2025-11-25` (also accepts `2025-06-18`, `2025-03-26`,
`2024-11-05` and `2024-10-07`). The current OpenCode client sends
`2025-11-25`.

## Run and connect

The usual connection check is `rimcode mcp list` after
[setup](setup.md#opencode-optional). For direct stdio use, run with the
Python environment that has RimKit's dependencies. A server waiting
silently for input is expected.

```sh
export RIMKIT_ROOT=/path/to/RimKit
"$RIMKIT_ROOT/bin/rimkit-mcp"
```

The server reads one JSON-RPC frame per stdin line and writes only responses
to stdout. Diagnostics belong on stderr. The OpenCode configuration in
`oc-home/opencode/opencode.json` starts it with a local stdio command.

## Toolsets

`RIMKIT_MCP_TOOLSET` selects what `tools/list` offers, so a small model does
not pay for schemas it should not use:

| toolset | tools | schemas the model sees |
|---|---|---|
| `lookup` (default) | 11 read-only: `get_context`, `search_source`, `find_type`, `find_def`, `find_signature`, `decompile_member`, `trace`, `check`, `inspect_patch_effect`, `read_log`, `list_templates` | ≈5 KB |
| `work` | `lookup` + `build`, `stage`, `test` | ≈8 KB |
| `full` | all 31, including plan, dry-run, apply, rollback, receipts, index tools, release check and `run_workflow` | ≈23 KB |

A call to a tool outside the selected set is an "Unknown tool" error whose
data names the toolset that has it. `rimcode` sets `lookup` unless the
variable is already set. Every tool has its own one-line description.

Toolsets control this adapter only. The agent can also use its shell.
Use the CLI for [mechanics](mechanics.md), [effective XML](effective.md),
notes, benchmarks and cached evidence. For an editable mod outside
the [approved roots](security-model.md#paths-and-permissions), run CLI
commands from the mod directory. Use package IDs for installed MCP targets.

## Other clients

The server is plain stdio, so any MCP client can start it. Examples:
[Claude Code `.mcp.json`](mcp-clients/claude-code.mcp.json) (expands
`${RIMKIT_ROOT}`), [Cursor `.cursor/mcp.json`](mcp-clients/cursor.mcp.json)
and [Codex `~/.codex/config.toml`](mcp-clients/codex.config.toml); replace
`/path/to/RimKit` where the client does not expand variables. Tool names
contain dots (`rimkit.find_type`); clients that only accept `[A-Za-z0-9_-]`
rename them, as OpenCode does (`rimkit_rimkit_find_type`).
`tests/test_mcp.py` checks the handshake and that these files point at
`bin/rimkit-mcp`.

## Lifecycle

The client sends `initialize`, then the `notifications/initialized`
notification, then `tools/list` and `tools/call`. Unsupported protocol
versions are rejected before a RimKit command is started. Sessions have an
append-only audit file under `$XDG_CACHE_HOME/rimkit/mcp/` (or
`~/.cache/rimkit/mcp/`).

### Reading a lookup

MCP lookup text, `rimkit trace MOD TERM --compact` and the initial trace in
`rimcode patch` use the same compact view. Set `RIMKIT_CONTEXT_TOKENS` to
the model's context window. This hint selects the byte budget and default style for standalone calls. It does
not change the server or OpenCode context window. The default is 32768.

| UTF-8 byte limit | ≤8192 tokens | Default | ≥65536 tokens |
|---|---:|---:|---:|
| Simple trace | 1800 | 3000 | 4800 |
| Trace with XML links, source candidates or IL | 2400 | 3900 | 7800 |
| Check, patch inspection or log | 2600 | 4800 | 9600 |
| Other lookups | 2000 | 4000 | 6400 |

`RIMKIT_REPLY_BYTES` sets an optional lower ceiling (minimum 1200 bytes).
The MCP `trace` argument `max_bytes` (1200–16384) can tighten a single
reply. The `compact` style prioritizes warnings, one example, implementation
and caller links, then additional hits. The number of snippets ranges from
one to six. Byte limits apply to the model text, excluding transport framing.
If either environment variable is set, `build_context_pack` also uses the
trace budget by default. Its explicit `max_bytes` still takes precedence.

Clients may separately retain the CLI envelope in `structuredContent`. Above
128 KiB the server substitutes a compact view there too.

`rimcode` sets `RIMKIT_STRUCTURED=compact`. Set it explicitly for standalone
MCP clients to receive the compact current lookup in `structuredContent`.
Other tools keep their workflow fields and omit the duplicate `source_report`. This avoids sending a second copy of the
raw report in the MCP response. Incremental text can still say `unchanged` or
carry a delta; `structuredContent` always describes the current call. The full
producer report remains in the local evidence cache and can be retrieved with
`rimkit evidence REPORT_ID --full`. Status and `isError` continue to come from
the producer result. Use `RIMKIT_STRUCTURED=full` for the standalone default.

- Start with `status`, `warnings` and `unknowns`. A trace can return
  `unchecked` and exit 1 while still supplying useful source locations.
  `exact_xml` records a declaration, `inherited_xml` a field from a local
  parent before patches, `INFERRED` a possible implementation,
  and `STATIC_IL` a static call site. `POSSIBLE_DISPATCH` identifies a
  candidate virtual receiver and `UNRESOLVED` a call with an unresolved
  endpoint. Only direct static sites populate `caller`. None proves execution.
- Read `result.results`. Trace normally shows up to three snippets at the default budget, relative to
  `result.root` where possible. `returned` counts visible hits and
  `available` counts known hits within the producer's search limits.
  `truncated` can also mean a single long line was clipped.
- On checks, `result.verified` lists the evidence levels that passed.
  For example, `corpus_tags` with only `syntax_valid` leaves references
  and runtime behavior unverified.
- Narrow the query or copy `report_id` into `rimkit evidence ID --select
  results.0.xml` for one Def, or `rimkit evidence ID --select scoped.results.3`
  for the fourth raw trace match. Paths use the cached producer JSON and
  zero-based indexes. Snippets may be reordered to include both C# and XML.
  Selections over 4096 bytes are rejected. For the entire producer report,
  redirect `rimkit evidence ID --full` to a file. Use the same cache and user account. The report ID hashes
  the cached bytes. An `ev-…` observation ID is a separate identifier. A producer may itself have capped its search.

### Small-model replies

`rimcode` defaults to `RIMKIT_REPLY_STYLE=brief`. Standalone MCP and
`rimkit trace --compact` also select this style when the supplied context
hint is 8192 tokens or smaller. Set `RIMKIT_REPLY_STYLE=compact` to keep
the detailed field layout, including at 8K. Both styles use the same
byte ceilings, cached reports, exit codes and evidence levels.

For linked traces, read `result.declared_xml`, `references` and `inferred`
first. Each source group names the class, file, line and enclosing method
when known. A question mark means the method or line was unresolved.
`via` marks inherited XML. An external reference might resolve in another
mod or Core. Only text snippets count toward `returned`, so a useful trace
can have zero snippets. Check `active`, warnings and unknowns before acting.
`next` suggests a review step. It carries no evidence of a passed check.

With incremental text enabled, a single changed call at a stable site
can appear as `result.inferred_change`. Read `previous` and `current`
directly. The new source takes precedence. A more complex edit gets a
fresh bounded view. No list merging is needed in brief style. Repeating
the same lookup can still return `unchanged`. Use `full_view: true` to
recover a missing baseline.

In both styles `rimkit.list_templates` returns the fragment name, what it
provides, work left to implement, review guidance and adaptation slots.
Retrieve the complete adapted code with `rimkit evidence ID --select content`
using the report ID. This prints a JSON string. Decode it before use.
For larger fields redirect `rimkit evidence ID --full` and read `content`
from the file. Never paste a clipped fragment into a mod.

### Repeated lookups

`rimcode` sets `RIMKIT_INCREMENTAL=1`. Set it to `0` for independent replies.
Standalone MCP servers opt in with `1`. Each call runs the tool again.
One server keeps the 24 most recent compact views keyed by tool and arguments.
Only the text response can be incremental. The structured response and raw
evidence still describe the current call, subject to their own size limits.

- With no baseline, a changed success/status, or a smaller independent view,
  read the answer normally. Use `full_view: true` to restore context after
  compaction. This still respects the byte cap.
- `delta: unchanged` reuses the previous view, including its warnings.
  Zero returned rows here means nothing had to be resent.
- In `compact` style for `delta: changed`, match `based_on` to the prior report ID. Replace
  supplied fields inside `result`, drop keys in `removed` and replace each
  zero-based row in `replace_at`. For example, `mechanics.1` replaces the
  second group, including its actions. Use the new warnings and unknowns.
  A newer source observation supersedes the older one even when gameplay
  remains unverified.
- `report_changed` means the underlying report changed without a visible
  result change. Inspect the new evidence ID for hidden details.

### Actions

Build, stage, test, accept, plan, dry-run, apply, rollback and receipt tools
continue to use their existing CLI owners. Apply and rollback are separate
operations that require both a literal `confirm: true` and a host-issued
`confirmation_token` matching `RIMKIT_MCP_APPROVAL_TOKEN` for the current
server session. The token is never written to audit records. The workflow
runner cannot provide that confirmation.

Runtime tools (`rimkit.test`, `rimkit.accept`) wait for the game run:
their subprocess limit is `max` (default 240 s) plus `idle` (default 25 s)
plus 120 s; `rimkit.build` may run for 600 s, other tools for 120 s.
A CLI that fails without a JSON envelope is reported as `tool_failure`
(`invalid_input` for usage errors) with its stdout/stderr in `warnings`.

The stage adapter supports `pickle_steps` and passes it to
`rimkit stage --pickle-steps` for Pickle/RuntimeProbe packages.

## Exact graph tools

The read-only index tools are `rimkit.index_build`, `rimkit.index_status`,
`rimkit.graph_query`, `rimkit.find_def_links`, `rimkit.find_il_edges`,
`rimkit.patch_history`, `rimkit.search_local_examples` and
`rimkit.build_context_pack`. They preserve provenance, evidence IDs, limits,
stale status and unknowns. Use exact lookup, graph query, patch history and
then a bounded context pack. These tools do not use embeddings, vector search,
semantic ranking or an automatic model.

Set `RIMKIT_MCP_TOOLSET=full` to expose these eight tools and the separate
`rimkit.check_release` validator. An explicit `index_build` output can
create a generated file. Check for stale, unchecked, ambiguous and
truncated results.

## Troubleshooting

Check `RIMKIT_ROOT`, the selected 1.6 profile variables, and the audit file.
Use the CLI fallback when a dependency or profile is unavailable. A blocked
or unchecked report remains blocked or unchecked; it is never promoted to
PASS by the adapter.

`rimkit.check_release` invokes `rimkit release check`, returns hashes,
warnings, unknowns and an optional local diff, and never modifies the package,
reads credentials or calls a network/Workshop API. Apply and rollback cannot
be performed through workflow composition; they require a separate confirmation
token and remain outside the normal agent workflow.
