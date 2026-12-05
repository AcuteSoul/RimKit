# RimKit JSON contract

RimKit's machine-readable CLI output uses schema version `1`. The text
interfaces remain the default and are kept for existing callers.

Every JSON response has this envelope:

```json
{
  "schema": 1,
  "ok": true,
  "operation": "rwlog.summary",
  "status": "found",
  "result_count": 1,
  "truncated": false,
  "results": [],
  "evidence": [],
  "warnings": [],
  "unknowns": []
}
```

`results` contains operation-specific records. Existing stable fields may be
kept as aliases while callers migrate; for example, `rwlog` currently exposes
both `groups` and `results`.

Status values distinguish `clean`, `not_found`, `source_missing`, `ambiguous`,
`stale_index`, `profile_missing`, `invalid_input`, `tool_failure`, `unchecked`,
and `runtime_failed`. A successful static compiler result uses `compiled`.

Evidence levels are independent claims: `syntax_valid`, `references_valid`,
`compiled`, `load_tested`, `runtime_tested`, `save_reload_tested`, and
`visual_tested`. A command may only set a level it actually checked. In
particular, `rwtest` startup observation must not be reported as
`runtime_tested`.

Current implementation coverage (JSON shape is version 1, but individual
operations still expose operation-specific fields):

| Operation | JSON status |
|---|---|
| `rwcheck cs` | versioned envelope, diagnostics and compile evidence |
| `rwcheck csproj` | versioned envelope, diagnostics and build evidence |
| `rwlog summary` | versioned envelope, input hash and evidence IDs |
| `rwfind Type[.member]` | versioned lookup, suggestions, source provenance and truncation |
| `rwfind --context MOD` | profile, load-folder and source provenance |
| `rwfind --in MOD -s/-d TERM` | scoped source and Def lookup |
| `rwfind --dll/--signature` | DLL hash and structured inspection result |
| `rwfind -d/-t/-f` | Def, XML-tag and fuzzy-name lookup |
| `rimcode trace MOD TERM` | read-only task trace with explicit unknowns |
| `rimreceipt` | receipt schema, command report hashes and git revision |
| `rimallow` | allowlist/forbidden-path gate with `approval_required` |
| `rwindex build/status` | profile-scoped Def records with source-hash stale detection |
| `rwindex search/inspect` | read-only lookup of an existing index; inspect reports raw records and unresolved `ParentName` metadata |
| `rwpeindex build/status/search` | SHA-256 keyed PE metadata index and read-only type/member lookup |
| `rwtemplates.py` | verified static commands and profile-dependent exceptions |
| `rimplan validate` | typed Def/XML plan validation before writes |
| `rwtest MOD` | startup/load evidence and explicit runtime unknowns |
| `rwcheck def/patch/mod` | XML/static check envelope and unchecked runtime levels |
| `rwbuild.py` | build manifest with target framework, input DLL hashes and staged artifact hash |
| `rimapply.py` | ownership, allowlist, backup and rollback reports |
| `rwaccept.py` | profile/runtime version, readiness, log, Pickle and external save/reload evidence |

This contract is verified against the RimWorld 1.6 workflow. The envelope does not make every operation equally strong: a report can be
JSON-valid while carrying `unknowns` or an unchecked evidence level. Consumers
must inspect `status`, `unknowns`, and operation-specific evidence before
allowing a write or claiming compatibility.
