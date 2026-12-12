# RimKit JSON contract

Operation names keep the historical tool names (`rwfind.type`,
`rwcheck.cs`, `rwtest.run`, …) so stored reports stay comparable; the
commands themselves are `rimkit find`, `rimkit check`, `rimkit test` and so on.

This contract covers RimWorld 1.6. Use the executables under this checkout's
`bin/` when another RimKit installation is on PATH. The default CLI output
is text wherever the command previously offered a text interface.

## Envelope

```json
{
  "schema": 1,
  "ok": true,
  "operation": "rwfind.signature",
  "status": "found",
  "result_count": 1,
  "truncated": false,
  "results": [{"type": "Fixture.Type", "member": "Run"}],
  "evidence": [],
  "warnings": [],
  "unknowns": [],
  "command_exit_code": 0
}
```

Index and graph records use this envelope and retain relation status
(`exact`, `inferred`, `unchecked`, `unresolved` or `ambiguous`) plus evidence
and provenance. `stale_index` prevents trusted records from being returned.
Context packs expose stable ordering, deduplication, byte budget, returned and
available counts, truncation and unknowns. No semantic score is present.

`result_count` counts returned records. `truncated` signals that a display cap
omitted records or assembly output. Consumers should check the actual exit
code, `status`, the reported observations and `unknowns` together. The
commands below mirror their exit status in `command_exit_code`. The
`rwcheck` compiler's `exit_code` is the subprocess code and can differ from
the CLI code.

| State | Status | JSON CLI exit code |
|---|---|---|
| Looked up, checked, compiled, or collected | `found`, `clean`, `checked`, `compiled`, `collected` | 0 |
| Query did not match in the inspected scope | `not_found` | 1 for `rwfind`, `rimtrace` and existing index lookups, 2 for `rwlog --show` |
| Observed game run failed | `runtime_failed` | 1 for `rwtest` |
| Input changed during the check or index is out of date | `stale_index` | 1 for lookups and `rwcheck`, 2 for `rwtest` profile selection |
| Denied by the existing policy gate | `approval_required` | 1 for `rimallow` |
| Wrong arguments or failed static validation | `invalid_input` | 1 for lookup and static validation, 2 for parser usage errors, `rwtest`, `rwlog` and `rimreceipt` |
| Configuration, dependency, or source unavailable | `profile_missing`, `source_missing` | 1 for lookup and static checks, 2 for `rwtest`, `rwlog` and `rimreceipt` |
| Multiple copies resolve to the same package | `ambiguous` | 1 for `rwfind` |
| Helper, executable or other tool failure | `tool_failure` | 1 for `rwfind`, `rwcheck` and trace lookup failures, 2 for `rwtest`, `rwlog` and `rimreceipt` |
| Available observations are insufficient | `unchecked` | 1 for `rimtrace` and indeterminate `rwlog` reads, 2 for unsupported static patches |

Historically, several `rwfind --json` miss paths exited 0 with `ok: false`.
They now exit 1. A missing DLL uses `source_missing`. A usable mod context
with matching text previously let `rimtrace` exit 0 even with unresolved owner
and caller. That trace now exits 1 with `unchecked`. The operation name
`rimcode.trace` remains compatible with the `rimcode trace` wrapper.
A capped log with returned diagnostics can still exit 0 with `found`.
The cap is visible in the report, and runtime consumers must check
`incomplete`. Text modes keep their existing output conventions.

The envelope applies to `rwfind` type/member, `--context`, `--in -s/-d`,
`--dll`, `--signature` and `-d/-t/-f`. It also applies to
`rwcheck cs/csproj/def/patch/mod`, `rwtest` run and dry-run planning,
`rwlog` summary, `--show` and `--diff`, `rimtrace`, and the CLI and saved
JSON from `rimreceipt`. Global
`rwfind -s` remains a text search. For JSON text matches, scope it with
`--in`. Build manifests, `rwaccept` and existing policy reports retain their
producer contracts. `rwaccept` uses `PASS` (0), `FAIL` (1) and `BLOCKED` (2)
for its normal reports.

## Local analysis

Use the CLI from the mod root. These schema-1 operations have different
units of evidence. A zero exit can still include warnings or skipped files.

| Command with `--json` | `operation` | Interpretation |
|---|---|---|
| `rimkit check .` | `rimkit.check` | Each row is a path or grouped check. Inspect row `status`, `command`, `problems`, `unknowns` and any `evidence_levels`. Skipping all inputs fails the check. |
| `rimkit examples jobs --in Source` | `rimkit.examples` | One row per matching class. Check `available`, `skipped_files`, `truncated` and per-class `actions_omitted`. The top-level `review` is advice. |
| `rimkit state . pending` | `rimkit.state` | Inspect `owners`, `unresolved` and each site's `kind`. Select one owner with `--type` after `ambiguous`. |
| `rimkit check mechanics .` | `rimkit.check.mechanics` | `checked` means no signals in the inspected scope. `unchecked` covers both findings and partial analysis. Inspect rows and warnings separately. |
| `rimkit check harmony .` | `rimkit.check.harmony` | Directory scan. Review each finding's severity and any unknowns. |
| `rimkit check saves . ../Previous` | `rimkit.check.saves` | The current directory comes first. `save_keys` records recognized literal keys. The previous directory is optional. |

For examples, state and mechanics, success exits 0, missing evidence,
ambiguous ownership, helper failures or partial results exit 1, and
invalid arguments exit 2. State and mechanics include an `inputs` hash
map on completed scans. Use `available` and `truncated` before assuming
all sites are present. Harmony and saves can return `found` with review
items and exit 0. Findings at error severity cause exit 1. A missing
directory for these two commands exits 2.

`rimkit find -d NAME --effective`, `--impact` and `rimkit check conflicts`
produce text only. `rimkit template TASK` prints a template object with
`content` and `required_checks`. Benchmark reports use their own formats.

### Trace and cached evidence

`rimkit trace . TERM --json` returns the producer report. Read
`context.results[0]` for the selected mod, `scoped.results` for raw matches
and `results[0].mechanics` for links and actions when present. A trace
with useful locations can still exit 1. Preserve the output before
handling the exit code in scripts.

`rimkit trace . TERM --compact` returns a bounded view with a singular
`result`, plus `report_id` for the cached producer bytes.
Use `rimkit evidence ID --select results.0.mechanics.0` for the first
mechanics group when present. The selector starts at the producer root.
The report ID is a 64-character SHA-256 digest. An individual row's
`evidence_id` identifies an observation and cannot retrieve that file.
See [reply styles and incremental text](mcp.md#small-model-replies).

## Evidence levels

Levels are independent boolean claims. A false value means the report supplies
no passing evidence for that level. Check the report's observations and warnings
to distinguish a failure from a check that never ran. `unchecked` lists the
levels left unestablished.

| Level | What can establish it |
|---|---|
| `syntax_valid` | A successful compiler check or the XML syntax covered by `rwcheck`. |
| `references_valid` | Compiler reference checks, or the limited Def and raw XPath checks against the selected XML corpus. Mod-layout checks leave references unchecked. |
| `compiled` | Successful `rwcheck cs` or forced `rwcheck csproj` compilation, or an `rwbuild` manifest with matching retained staging bytes. |
| `load_tested` | An isolated `rwtest` startup reaching the idle observation window with verified clean triage and all requested readiness markers, or a passing `rwaccept` load check. A dry run only plans load order. |
| `runtime_tested` | A passing Pickle run with exactly one match for the requested scenario name and successful process exit, or a passing acceptance report backed by that observation. |
| `save_reload_tested` | A passing named scenario with non-empty observed assertions, a matching in-game log record and the retained save SHA-256. Supply both the acceptance and separate report to the receipt. |
| `visual_tested` | No current producer establishes this level. |

`rwcheck` keeps `diagnostics` and the top-level `syntax_valid`,
`references_valid` and `compiled` aliases. Static XML aliases can be
`null` for checks outside the command's coverage. `rwtest` keeps the
same level names in its result row and adds the top-level boolean map.
A successful startup smoke leaves map presence, named runtime behavior,
save/reload and rendering unchecked. JSON-valid output does not automatically
prove runtime behavior.

## Provenance and misses

An evidence ID is a SHA-256 digest over the evidence record and canonical
provenance. It changes with the inspected bytes, path, operation or recorded
observation. Source evidence uses an absolute `input_path`, `input_sha256`,
`source_kind` and source line or range when available. Scoped lookup and run
reports carry the selected profile path, hash and configured game version.
`rwfind --context` includes the hashed About.xml and LoadFolders.xml when
present, plus the selected folder and assembly inventory. Direct decomp and
PE lookups do not establish profile selection. `--signature` uses PE metadata
and hashes its helper assembly. `--dll` returns bounded ILSpy C# and records the
ILSpy version when available. Both record the queried assembly path and SHA-256.
The absence of a match in C# source leaves private API and assembly matching
unknown. Use the exact PE lookup for that scope.

`not_found` reports include the query, roots or files actually searched,
the selected profile when available, suggestions where supported and
remaining unknowns. `configured_sources` also includes missing candidate
roots. `source_missing` marks a missing corpus and `profile_missing` a
missing or unusable selected profile. `-f` preserves the string array in
`results` and provides the corresponding source evidence in `matches`.

Parser version 4 keeps the same group IDs when searching a snapshot with
`--grep TERM`. It searches each captured event. `count` counts matches,
`total_count` counts all events in that group and `occurrence` identifies
the first matching event. Inspect a specific event with `--show G1 --occurrence 2`.
The 80-line event cap still applies. Filtered diffs compare matching counts.

`rwlog` exposes `groups` as an alias of `results`, `input_hash` as an
alias of `input_sha256`, `parser_version`, `snapshot_id` and
`session_start_line`. The content-derived snapshot ID ties the parser output
to the read bytes. Each group has an evidence ID and line range.
`verified` on a snapshot means the parser read stable bytes with no detected
completeness issue. Group attribution remains `unverified` for normal stack
heuristics. A capped event, empty log, invalid UTF-8, NUL or unterminated tail
marks the report `incomplete`. File changes or replacement during the read
produce `changed_during_read`. A clean summary covers the parsed snapshot
and selected filters.

`rwtest.run` preserves `process_started`, `process_exit_code`, `startup_idle`,
`readiness_marker`, `no_log_errors`, `map_loaded`, `scenario_passed`,
`save_reload_passed`, the run's level aliases, `artifact_path`, `profile_hash`,
`command` and `log_hash`. `stop_reason` distinguishes harness shutdown from
a natural process exit. After shutdown the harness retains `Player.snapshot.log`
at `log_path` and hashes those bytes. The live `Player.log` can still receive
native helper output. Acceptance runs `rwlog` again on the retained snapshot.
`map_loaded` and `save_reload_passed` remain `null`.
With no requested marker, `readiness_marker` remains false. Use `--keep` to
retain the log and isolated profile for independent verification.
The run ID, process ID, isolated profile hash and load order identify that
launch. The isolated config records all installed official expansions as
known, while activating only the selected mods. A change to the planned
active order fails the run. The Pickle record captures the summary hash, exit reason, failure
and match counts, and the expected and matched names.

`rwtest` and `rwaccept.py` record `installed_game_version` from `Version.txt`
and `game_version` from the process log. Runtime requires the same numeric
release. The reported revision suffix comes from the process. A capped or
incomplete log, stale snapshot, version mismatch or failing scenario
cannot establish runtime acceptance. A readiness text match alone leaves
game state unchecked. `map_marker_observed` stores the legacy map text match.

## Structured probe and save/reload

`rwaccept.py --probe` reads two schema 1 `RIMKIT_PROBE` records, in log order,
from the retained run snapshot. The normalized `probe.observations` rows have:

| Field | Observation |
|---|---|
| `schema`, `sequence` | Integer schema 1 and consecutive observations 1 and 2. |
| `run_id`, `process_id` | Launch ID and game PID. Both must match `rwtest`. |
| `game_version`, `active_mods` | Version and package IDs from the game. Package IDs are compared case-insensitively in isolated profile order. |
| `map_loaded`, `ticks_game`, `ready` | Booleans for a current map and readiness, and an integer game tick or `null` if unavailable. Passing observations require a map and increasing ticks. |
| `target` | Optional object containing `def_name`, `field`, and an integer `value` or `null`. Unknown values are recorded in `probe.unknowns`. |

`probe.errors` contains significant groups from `rwlog` on those same
bytes, or `null` when the snapshot could not be verified. An empty map,
incomplete observations, inconsistent targets or mod order, replayed run ID,
and runtime errors fail the requested probe gate. `game_state_observed`
requires a valid probe and a passing named Pickle run.

A schema 1 save/reload report contains `run_id`, `process_id`, `scenario`,
`save_name`, `save_sha256`, `save_reload_passed` and a non-empty
`assertions` array of unique names with `expected` and `observed` strings.
Acceptance verifies their equality, the exact report text in the same run's
`RIMKIT_SAVE_RELOAD` record and the actual `Saves/SAVE_NAME.rws` bytes.
A relative report path resolves inside that run. Receipt collection needs
both `--result rwaccept=FILE` and `--result save_reload=FILE` to establish
save/reload evidence.

## Static XML history

`rwcheck --json patch FILE` adds `patch_history`, `hotspots`, `last_values`
and `unchecked_operations` to the existing envelope. `--history` requires a
1.6 profile and replays its selected patch files in mod order through the
named input, or appends an external candidate. For an external candidate
use `--package ID` to attribute its operations. Set `--expect-matches N`
for one candidate XPath operation. Without an explicit count, applicable
operations record their minimum match requirement.

Rows carry package, source path and line, load order, XPath, match counts,
selected element IDs and paths, before/after XML and SHA-256, and evidence ID.
A no-op can select nodes with `changed: false`. IDs track element identity
and same-key one-for-one replacements in the replay. `last_values` holds
the values of observed slots after the selected prefix. Starting at an
unsupported or failed operation, the following effects are unchecked.
The replay uses raw Defs and supported operations. It leaves inheritance
and game-loader behavior unverified.

Hotspots reference pairs of concrete operation evidence IDs. Normalized
XPath provides candidates and live node identity can link different
selectors. Outcomes include `same_result`, `overwrite` for a continuous
different value, `conflicting_result` for a reversion or divergent
transition, `different_target` for disjoint live selections, and
`unchecked` for uncertain observations. Separate attributes do not imply
a value conflict. The tool does not infer a conflict across distinct
ancestor and descendant selections. `--history-limit N` caps returned
records. Per-collection and per-value truncation records carry a reason,
found count and returned count, and set the envelope's `truncated` flag.

`rimtrace` retains its context and scoped lookup reports, checked paths and
evidence IDs. Lexical matches are leads. Owner, caller, exact API and proposed
file remain `UNKNOWN` when the trace cannot establish them.
`results[0].mechanics` groups typed XML references and inferred C# actions
by origin. An action can carry an enclosing callback in `in`. XML patch
failures and individual compiler diagnostics can include a `repair` hint.
These additions do not change verification levels or exit codes.
[Incremental MCP text](mcp.md#repeated-lookups) is a presentation option
and does not change the stored CLI report.

## Assemble a receipt

```sh
bin/rwfind --context MOD --json > /tmp/mod-context.json
bin/rwcheck --json cs Source/Foo.cs > /tmp/compiler.json
bin/rimreceipt.py --request 'Verify Foo' --task-id foo \
  --changed-file Source/Foo.cs --command 'rwcheck --json cs Source/Foo.cs' \
  --result rwfind.context=/tmp/mod-context.json \
  --result rwcheck=/tmp/compiler.json \
  --output /tmp/foo-receipt.json
```

Each `--result OPERATION=FILE` preserves the label, absolute path, SHA-256 of
the original bytes and parsed object. A tool name such as `rwcheck` can
stand for a matching operation such as `rwcheck.cs`. Other supported inputs
include a typed plan (`plan`), a build manifest (`rwbuild`), acceptance
(`rwaccept`), the standalone save/reload report (`save_reload`), and
existing policy and apply envelopes. The receipt's `results` keeps every
supplied record. Its singular report fields reference the last supplied
report of that kind. `diff_hash` covers the tracked Git diff against HEAD and
the bytes of every listed untracked `changed_file`.
`changed_files` and `commands` preserve the entries supplied by the caller.
Report hashes identify accepted bytes. They do not authenticate the producer.

The default location is `$XDG_CACHE_HOME/rimkit/receipts/TASK_ID.json` or
`~/.cache/rimkit/receipts/`, with a fallback outside Git when needed.
`--output` chooses an explicit path. The default CLI prints the path,
and `--json` prints the saved envelope. An unreadable explicitly referenced
report or an invalid report exits 2 and leaves the destination untouched.
An omitted report leaves an unknown and cannot establish a level. The
receipt aggregates levels supported by the retained observations. The
`observed` and `unchecked` fields show established and unestablished
levels. `assumed` lists explicit assumptions and `blocked` records
unavailable dependencies or setup. `collected` confirms receipt assembly.
A collected receipt can contain failed checks or leave all levels unchecked.

## Release validation

`rimrelease.py check` returns a schema-1 report with `operation` equal to
`rimrelease.check`, `status` equal to `checked` for a valid local package,
`package_id`, `game_version`, absolute `source_path`, sorted `files` rows
(`path`, `sha256`, `size`), `unexpected_files`, `missing_files`, `warnings`,
`unknowns` and `evidence`. Invalid candidates use `invalid_input` and include
`errors`. An optional local `diff` contains `added`, `removed`, `changed`,
`unchanged`, `metadata_changes` and `dll_hash_changes`. Stable JSON and hashes
prove inspected package bytes only; they do not prove runtime or publication.

## MCP adapter envelope

`bin/rimkit-mcp` negotiates MCP protocol `2025-11-25` (with the older local
OpenCode-compatible versions accepted). For a normal tool response,
With `RIMKIT_STRUCTURED=compact`, lookup `structuredContent` is a current
compact view even when text is a delta. This is the `rimcode` default.
With the standalone server defaults, `structuredContent` can include the original RimKit report under
`source_report`, plus `operation`, `status`, `ok`,
`command_exit_code`, `evidence`, `unknowns`, `warnings`, `truncated`,
`mutating`, and report hash/path fields. MCP `isError` is derived from the
verified CLI exit code and envelope. Check `status` as well. The server
substitutes a compact view above 128 KiB. Lookup text may be much smaller
or incremental. Read the cached report by `report_id` for full producer data.
