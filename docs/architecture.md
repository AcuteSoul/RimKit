# RimKit ownership map

Use the narrowest existing layer that owns the behavior before adding code.

| Responsibility | Owner | Verify with |
|---|---|---|
| Locate game or mod APIs | `lib/rimkit/find.py` and its profile helpers | `rimkit find --context`, `rimkit find --signature`, `rimkit find --dll` |
| Validate C# and project references | `lib/rimkit/check.py` | `rimkit check cs`, `rimkit check csproj` |
| Deterministic C# build and compiler inputs | `lib/rimkit/build.py` | versioned reference lock, staging `manifest.json`, `tests.test_build_templates` |
| Loadable 1.6 mod packaging | `lib/rimkit/stage.py` | source and output hashes, atomic publication, `rimkit check mod` |
| Validate Defs and replay supported XML patches | `lib/rimkit/check.py` | `rimkit check def`, `rimkit check --json --history patch`, `rimkit check mod` |
| Def queries, patch starters and resource checks | `queries.py` and `resources.py` use `effective.py` replay and `defschema.py` inheritance | `rimkit find -d NAME --field FIELD`, `rimkit blueprint`, `rimkit check resources` |
| Load-order scenarios | `compatibility.py` builds in-memory `modprofile.Profile` variants | `rimkit check compatibility` |
| Metadata, IL relations and migration reports | `metadata/`, `typeindex.py`, `peindex.py`, `index.py`, `relations.py` and `diff.py` | `rimkit find Type.Member --callers`, `rimkit diff mod OLD NEW` |
| Read a game snapshot | `acceptance/RuntimeProbe` captures observations, `runtime.py` validates the file and compares scalars | `rimkit runtime FILE`, `--compare-runtime FILE` |
| Select and adapt reusable templates | `lib/rimkit/template.py` and `templates/catalog.json` | routing report plus `rimkit find`/`rimkit check` commands |
| Normalize paths and enforce workspace allowlists (optional strict layer) | `bin/rimallow.py` | policy schema, resolved paths, deny rules |
| Validate typed and staged file-change plans (optional strict layer) | `bin/rimplan.py` | evidence IDs, 1.6 profile, XPath, ownership and check reports |
| Apply and roll back owned file changes (optional strict layer) | `bin/rimapply.py` | dry-run, backup manifest, post-apply hashes, rollback |
| Isolated game startup and Pickle scenarios | `lib/rimkit/test.py` | `rimkit test MODDIR`, then `--pickle` for behavior |
| Acceptance evidence and packaged DLL provenance | `lib/rimkit/accept.py` | observed version, selected DLL, retained log, exact Pickle result and linked save/reload report |
| Game-state observations | `acceptance/RuntimeProbe`, validated by `lib/rimkit/accept.py` | process version, actual mod order, map, advancing ticks and Def sample |
| Player.log grouping and next steps | `lib/rimkit/log.py` | `rimkit log [LOG]`, `--show`, `--diff` |
| Find C# callbacks and observed actions | `lib/rimkit/examples.py` | `rimkit examples jobs --in templates --uses Reserve` |
| Effective Defs, descendants and conflicts | `lib/rimkit/effective.py` | [Effective XML](effective.md) |
| Compact and brief replies, cached reports | `lib/rimkit/compact.py`, `brief.py`, `evidence.py` | `rimkit trace MOD TERM --compact`, `rimkit evidence ID` |
| Local field access, save bindings and mechanics review | `lib/rimkit/state.py`, `analysis/` | Roslyn in the selected SDK and hashed source snapshots |
| Typed Def links and C# action sites | `lib/rimkit/trace.py`, `flow.py`, `mechanics.py` | [Mechanics](mechanics.md) |
| Targeted XML and compiler feedback | `lib/rimkit/diagnostics.py`, `check.py` | raw Defs and cached compiler reference metadata |
| Notes kept for the next session; matching check per changed file | `lib/rimkit/notes.py` (`rimkit note/notes/check`) | `.rimkit/notes.md`, `tests.test_light_mode` |
| Receipt collection (optional strict layer) | `bin/rimreceipt.py` | report hashes, receipt schema |
| JSON envelope, evidence IDs and level vocabulary | `lib/rimkit/report.py` | [JSON contract](json-contract.md) |
| Task trace | `lib/rimkit/trace.py` | checked sources, unknown owner and caller |
| Repeatable model evaluation | `bench/` | benchmark JSON plus independent `rimkit check` output |
| Reusable mod shape | `templates/` | copy the closest template before writing a new file |
| Local MCP transport and tool validation | `bin/rimkit-mcp` | MCP initialize, tools/list, tools/call and adapter tests |
| Exact metadata/IL index | `lib/rimkit/index.py`, `metadata/IndexProgram.cs` | `index_build`, `index_status`, input hashes |
| Static PE facts | `lib/rimkit/peindex.py` | PE index status and assembly SHA-256 |
| Def/C# resolver | `rimkit find`, `rimkit index` | exact lookup and Def-link report |
| Static IL edges | `rimkit index` | `find_il_edges`; static only |
| XML patch history | `lib/rimkit/check.py` | `--json --history patch`; unsupported effects are unchecked |
| Local examples | `rimkit index` | `search_local_examples` with source hashes |
| Bounded context pack | `rimkit index` | `build_context_pack` byte cap and evidence IDs |
| Local release validation | `lib/rimkit/release.py` | deterministic manifest and local diff |

Build staging contains the compiled mod DLL and build manifest. `rimkit stage`
combines it with source metadata and assets in a loadable directory that
holds only what the game loads; its packaging record is written next to it
(`DIR.stage.json`). `rimkit build MODFOLDER` keeps the lock and staging in
`MODFOLDER/.rimkit/` and copies the DLL into `MODFOLDER/1.6/Assemblies`. An
installed mod lives in the game's local Mods or Workshop directories.
`rimkit test` can temporarily link a loadable directory into the test runtime
and uses isolated savedata. RimWorld 1.6 and Pickle for 1.6 are separate
runtime dependencies.

`rimkit check` simulates supported patch mutations on one raw Def tree. Profile
replay supplies operations in load order. History records the XPath selections
and changes observed on that tree. Hotspots use the selected nodes and their
values. Use the separate effective lookup for a supported inheritance pass after
patch replay. Unsupported operations leave the resulting values uncertain.

`rimkit stage --pickle-steps` publishes the single DLL to an enabled
`Pickle/Assemblies` folder for Pickle suite discovery. Acceptance checks the
DLL before and after the run and verifies that the isolated load folders
select it. The startup gate uses process evidence, a marker and clean
triage. Pickle behavior requires a normal exit and the exact scenario in
the retained summary. The game probe adds ordered map, tick, mod and Def
observations to that run's log. Save/reload uses a separate report linked
to those run artifacts and its retained save. The receipt pins reports,
rechecks linked artifacts and records unestablished evidence levels.

## Tracing a mod change

Record the definition, caller, owner, nearest working analogue, and invariant.
Then trace the path from definition to object creation, availability, execution,
and save/load when state is involved. Match every type and method to the actual
DLL selected by the current test profile.

## External inputs

RimKit intentionally keeps game assemblies, decompiled source, Workshop mods,
saves, and logs outside version control. The repository consumes those inputs
through environment variables and explicit command-line paths.

The index corpus is the selected profile, installed local Mods, explicit
Workshop content and the `Source/` of source packages (`lib/rimkit/sources.py`, none by default) when present. Stale hashes block
trusted results. Exact, inferred and unchecked graph facts remain separate;
static IL and raw XML replay do not establish runtime execution or complete
game-loader behavior. Static exact evidence comes from hashed selected inputs;
inferred evidence records the inference; unchecked evidence records missing
coverage; runtime evidence requires an observed process. Local source evidence
is preferred to descriptive Workshop material. Workshop content can be read locally. Publication stays outside RimKit.
