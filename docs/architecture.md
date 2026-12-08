# RimKit ownership map

Use the narrowest existing layer that owns the behavior before adding code.

| Responsibility | Owner | Verify with |
|---|---|---|
| Locate game or mod APIs | `bin/rwfind` and its profile helpers | `rwfind --context`, `rwfind --signature`, `rwfind --dll` |
| Validate C# and project references | `bin/rwcheck` | `rwcheck cs`, `rwcheck csproj` |
| Deterministic C# build and compiler inputs | `bin/rwbuild.py` | versioned reference lock, staging `manifest.json`, `tests.test_build_templates` |
| Loadable 1.6 mod packaging | `bin/rwstage.py` | source and output hashes, atomic publication, `rwcheck mod` |
| Validate Defs and replay supported XML patches | `bin/rwcheck` | `rwcheck def`, `rwcheck --json --history patch`, `rwcheck mod` |
| Select and adapt reusable templates | `bin/rwtemplates.py` and `templates/catalog.json` | routing report plus `rwfind`/`rwcheck` commands |
| Normalize paths and enforce workspace allowlists (optional strict layer) | `bin/rimallow.py` | policy schema, resolved paths, deny rules |
| Validate typed and staged file-change plans (optional strict layer) | `bin/rimplan.py` | evidence IDs, 1.6 profile, XPath, ownership and check reports |
| Apply and roll back owned file changes (optional strict layer) | `bin/rimapply.py` | dry-run, backup manifest, post-apply hashes, rollback |
| Isolated game startup and Pickle scenarios | `bin/rwtest` | `rwtest MODDIR`, then `--pickle` for behavior |
| Acceptance evidence and packaged DLL provenance | `bin/rwaccept.py` | observed version, selected DLL, retained log, exact Pickle result and linked save/reload report |
| Game-state observations | `acceptance/RuntimeProbe`, validated by `bin/rwaccept.py` | process version, actual mod order, map, advancing ticks and Def sample |
| Player.log grouping and next steps | `bin/rwlog` | `rwlog [LOG]`, `--show`, `--diff` |
| Notes kept for the next session; matching rwcheck per changed file | `bin/rimnotes.py` (`rimkit note/notes/check`) | `.rimkit/notes.md`, `tests.test_light_mode` |
| Receipt collection (optional strict layer) | `bin/rimreceipt.py` | report hashes, receipt schema |
| JSON envelope, evidence IDs and level vocabulary | `bin/rwjson.py` | [JSON contract](json-contract.md) |
| Task trace | `bin/rimtrace.py` | checked sources, unknown owner and caller |
| Repeatable model evaluation | `bench/` | benchmark JSON plus independent `rwcheck` output |
| Reusable mod shape | `templates/` | copy the closest template before writing a new file |
| Local MCP transport and tool validation | `bin/rimkit-mcp` | MCP initialize, tools/list, tools/call and adapter tests |
| Exact metadata/IL index | `bin/rimkit-index.py`, `metadata/IndexProgram.cs` | `index_build`, `index_status`, input hashes |
| Static PE facts | `bin/rwpeindex.py` | PE index status and assembly SHA-256 |
| Def/C# resolver | `rwfind`, `rimkit-index.py` | exact lookup and Def-link report |
| Static IL edges | `rimkit-index.py` | `find_il_edges`; static only |
| XML patch history | `bin/rwcheck` | `--json --history patch`; unsupported effects are unchecked |
| Local examples | `rimkit-index.py` | `search_local_examples` with source hashes |
| Bounded context pack | `rimkit-index.py` | `build_context_pack` byte cap and evidence IDs |
| Local release validation | `bin/rimrelease.py` | deterministic manifest and local diff |

Build staging contains the compiled mod DLL and build manifest. `rwstage.py`
combines it with source metadata and assets in a loadable directory. An
installed mod lives in the game's local Mods or Workshop directories.
`rwtest` can temporarily link a loadable directory into the test runtime
and uses isolated savedata. RimWorld 1.6 and Pickle for 1.6 are separate
runtime dependencies.

`rwcheck` simulates supported patch mutations on one raw Def tree. Profile
replay supplies operations in load order. History records the XPath selections
and changes observed on that tree. Hotspots use the selected nodes and their
values. Inheritance and unsupported operations remain outside static evidence.

`rwstage.py --pickle-steps` publishes the single DLL to an enabled
`Pickle/Assemblies` folder for Pickle suite discovery. Acceptance checks the
DLL before and after the run and verifies that the isolated load folders
select it. The startup gate uses process evidence, a marker and clean
triage. Pickle behavior requires a normal exit and the exact scenario in
the retained summary. The game probe adds ordered map, tick, mod and Def
observations to that run's log. Save/reload uses a separate report linked
to those run artifacts and its retained save. The receipt pins reports,
rechecks linked artifacts and records unestablished evidence levels.

## Required trace before a mod change

Record the definition, caller, owner, nearest working analogue, and invariant.
Then trace the path from definition to object creation, availability, execution,
and save/load when state is involved. Match every type and method to the actual
DLL selected by the current test profile.

## External inputs

RimKit intentionally keeps game assemblies, decompiled source, Workshop mods,
saves, and logs outside version control. The repository consumes those inputs
through environment variables and explicit command-line paths.

The index corpus is the selected profile, installed local Mods, explicit
Workshop content and the `Source/` of source packages (`bin/rwsources.py`, ExtraMod by default) when present. Stale hashes block
trusted results. Exact, inferred and unchecked graph facts remain separate;
static IL and raw XML replay do not establish runtime execution or complete
game-loader behavior. Static exact evidence comes from hashed selected inputs;
inferred evidence records the inference; unchecked evidence records missing
coverage; runtime evidence requires an observed process. Local source evidence
is preferred to descriptive Workshop material. Workshop is not part of the
current workflow.
