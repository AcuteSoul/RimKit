# RimKit JSON contract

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

`result_count` counts returned records. `truncated` signals that a display cap
omitted records or assembly output. Consumers should check the actual exit
code, `status`, the reported observations and `unknowns` together. The
phase 4 commands mirror their exit status in `command_exit_code`. The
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

## Evidence levels

Levels are independent boolean claims. A false value means the report supplies
no passing evidence for that level. Check the report's observations and warnings
to distinguish a failure from a check that never ran. `unchecked` lists the
levels left unestablished.

| Level | What can establish it |
|---|---|
| `syntax_valid` | A successful compiler check or the XML syntax covered by `rwcheck`. |
| `references_valid` | Compiler reference checks, or the limited Def and raw XPath checks against the selected XML corpus. Mod-layout checks leave references unchecked. |
| `compiled` | Successful `rwcheck cs` compilation or a successful forced `rwcheck csproj` build. The latter uses the project's configured references. |
| `load_tested` | An isolated `rwtest` startup reaching the idle observation window with verified clean triage and all requested readiness markers, or a passing `rwaccept` load check. A dry run only plans load order. |
| `runtime_tested` | A passing Pickle run with exactly one match for the requested scenario name and successful process exit, or a passing acceptance report backed by that observation. |
| `save_reload_tested` | A separate schema 1 save/reload report with a passing boolean verdict, a nonblank save name and an assertions array. Supply its bytes to the receipt with `--result save_reload=FILE`. |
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
a natural process exit. `map_loaded` and `save_reload_passed` remain `null`
because this command does not check them. With no requested marker,
`readiness_marker` remains false. Hashes are computed before optional
artifact cleanup. Use `--keep` to retain the log and isolated profile.
The Pickle record captures the summary hash and expected and matched names.

`rimtrace` retains its context and scoped lookup reports, checked paths and
evidence IDs. Lexical matches are leads. Owner, caller, exact API and proposed
file remain `UNKNOWN` when the trace cannot establish them.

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
report of that kind. `diff_hash` covers the tracked Git diff against HEAD.
`changed_files` and `commands` preserve the entries supplied by the caller.
Report hashes identify accepted bytes. They do not authenticate the producer.

The default location is `$XDG_CACHE_HOME/rimkit/receipts/TASK_ID.json` or
`~/.cache/rimkit/receipts/`, with a fallback outside Git when needed.
`--output` chooses an explicit path. The default CLI prints the path,
and `--json` prints the saved envelope. An unreadable explicitly referenced
report or an invalid report exits 2 and leaves the destination untouched.
An omitted report leaves an unknown and cannot establish a level. The
receipt only aggregates supported level claims backed by the supplied
observations. `collected` confirms receipt assembly. A collected receipt can
contain failed checks or leave all levels unchecked.
