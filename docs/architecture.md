# RimKit ownership map

Use the narrowest existing layer that owns the behavior before adding code.

| Responsibility | Owner | Verify with |
|---|---|---|
| Locate game or mod APIs | `bin/rwfind` and its profile helpers | `rwfind --context`, `rwfind --signature`, `rwfind --dll` |
| Validate C# and project references | `bin/rwcheck` | `rwcheck cs`, `rwcheck csproj` |
| Deterministic C# build and DLL provenance | `bin/rwbuild.py` | versioned reference lock, staging `manifest.json`, `tests.test_build_templates` |
| Validate Defs and XML patches | `bin/rwcheck` | `rwcheck def`, `rwcheck patch`, `rwcheck mod` |
| Select and adapt reusable templates | `bin/rwtemplates.py` and `templates/catalog.json` | routing report plus `rwfind`/`rwcheck` commands |
| Apply owned file changes | `bin/rimapply.py` | dry-run, backup manifest, post-apply hashes, rollback |
| Isolated game startup and Pickle scenarios | `bin/rwtest` | `rwtest MODDIR`, then `--pickle` for behavior |
| Acceptance evidence aggregation | `bin/rwaccept.py` | matching runtime/profile version, readiness, log, Pickle and save/reload report |
| Player.log grouping and next steps | `bin/rwlog` | `rwlog [LOG]`, `--show`, `--diff` |
| Repeatable model evaluation | `bench/` | benchmark JSON plus independent `rwcheck` output |
| Reusable mod shape | `templates/` | copy the closest template before writing a new file |

The tools are deliberately separate: static checks establish syntax,
references, and XML shape; `rwtest` establishes loading; Pickle scenarios are
needed for runtime behavior. A clean static check is not evidence that a game
behavior works.

## Required trace before a mod change

Record the definition, caller, owner, nearest working analogue, and invariant.
Then trace the path from definition to object creation, availability, execution,
and save/load when state is involved. Match every type and method to the actual
DLL selected by the current test profile.

## External inputs

RimKit intentionally keeps game assemblies, decompiled source, Workshop mods,
saves, and logs outside version control. The repository consumes those inputs
through environment variables and explicit command-line paths.
