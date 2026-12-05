# RimKit ownership map

Use the narrowest existing layer that owns the behavior before adding code.

| Responsibility | Owner | Verify with |
|---|---|---|
| Locate game or mod APIs | `bin/rwfind` and its profile helpers | `rwfind --context`, `rwfind --signature`, `rwfind --dll` |
| Validate C# and project references | `bin/rwcheck` | `rwcheck cs`, `rwcheck csproj` |
| Deterministic C# build and compiler inputs | `bin/rwbuild.py` | versioned reference lock, staging `manifest.json`, `tests.test_build_templates` |
| Loadable 1.6 mod packaging | `bin/rwstage.py` | source and output hashes, atomic publication, `rwcheck mod` |
| Validate Defs and XML patches | `bin/rwcheck` | `rwcheck def`, `rwcheck patch`, `rwcheck mod` |
| Select and adapt reusable templates | `bin/rwtemplates.py` and `templates/catalog.json` | routing report plus `rwfind`/`rwcheck` commands |
| Normalize paths and enforce workspace allowlists | `bin/rimallow.py` | policy schema, resolved paths, deny rules |
| Validate typed and staged file-change plans | `bin/rimplan.py` | evidence IDs, 1.6 profile, XPath, ownership and check reports |
| Apply and roll back owned file changes | `bin/rimapply.py` | dry-run, backup manifest, post-apply hashes, rollback |
| Isolated game startup and Pickle scenarios | `bin/rwtest` | `rwtest MODDIR`, then `--pickle` for behavior |
| Acceptance evidence and packaged DLL provenance | `bin/rwaccept.py` | runtime/profile version, preflight DLL digest, readiness, log, Pickle and save/reload report |
| Player.log grouping and next steps | `bin/rwlog` | `rwlog [LOG]`, `--show`, `--diff` |
| JSON envelope, evidence IDs and level vocabulary | `bin/rwjson.py` | [JSON contract](json-contract.md) |
| Trace and receipt collection | `bin/rimtrace.py`, `bin/rimreceipt.py` | checked sources, report hashes, receipt schema |
| Repeatable model evaluation | `bench/` | benchmark JSON plus independent `rwcheck` output |
| Reusable mod shape | `templates/` | copy the closest template before writing a new file |

Build staging contains the compiled mod DLL and build manifest. `rwstage.py`
combines it with source metadata and assets in a loadable directory. An
installed mod lives in the game's local Mods or Workshop directories.
`rwtest` can temporarily link a loadable directory into the test runtime
and uses isolated savedata. RimWorld 1.6 and Pickle for 1.6 are separate
runtime dependencies.

Static checks establish syntax, references and XML shape. Acceptance can
verify that the mod directory's DLL matches the build digest before launch.
Startup and a readiness marker establish load evidence. A passing named
Pickle scenario establishes runtime behavior for that scenario, and an
external report establishes save/reload evidence. The acceptance report
links the log verdict to a retained Player.log snapshot by hash. Each producer
owns its observations. The receipt preserves producer reports and their hashes,
collects supported evidence levels, and records missing or conflicting provenance.

## Required trace before a mod change

Record the definition, caller, owner, nearest working analogue, and invariant.
Then trace the path from definition to object creation, availability, execution,
and save/load when state is involved. Match every type and method to the actual
DLL selected by the current test profile.

## External inputs

RimKit intentionally keeps game assemblies, decompiled source, Workshop mods,
saves, and logs outside version control. The repository consumes those inputs
through environment variables and explicit command-line paths.
