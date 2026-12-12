# Exact graph and bounded context

RimKit uses deterministic retrieval: PE metadata, C# source, Def XML, static IL
facts and `rimkit check --json --history patch` reports are indexed as facts. It
does not implement embeddings, a vector database, semantic ranking or an
automatic model.

For MCP set `RIMKIT_MCP_TOOLSET=full` and use this sequence.

`rimkit.search_source` or `rimkit.find_signature` → `rimkit.graph_query` →
`rimkit.patch_history` → `rimkit.build_context_pack`.

Every relation carries an evidence ID and provenance. `exact`, `inferred` and
`unchecked` are separate states. A static IL edge describes metadata/IL only;
it does not prove runtime execution. Raw XML replay describes supported
operations on raw Defs and is not the complete game loader. Missing results
remain unknown.

Context packs are byte bounded and retain `unknowns`, `truncated`, source paths,
line ranges and evidence IDs. Deterministic priority is exact signature,
exact Def/field, graph edge, XML history, local source example, then bounded
decompiled text.

Local-example roots are the selected active profile, installed local Mods,
explicit Workshop content and configured source packages when available. Manifests carry
absolute paths and SHA-256 values. Duplicate `defName` values are ambiguous;
missing class information is unchecked; unresolved IL targets remain
unresolved. Pickle remains external runtime evidence.

For C# callbacks without an index, try [source examples](mechanics.md#find-source-examples).
For a named mod field use [state](mechanics.md#inspect-local-state).
For DLL callers see [building a local index](mechanics.md#following-an-implementation).
Index output can include absolute paths and game-derived data. Keep it
outside version control.

Node types include assemblies, metadata tokens,
types, members, Defs, fields, XML operations and local-example files. Edges
include exact bindings, Def inheritance, static IL references and XML
selection history. Static IL edges never prove runtime execution.

## Find method relations

```sh
rimkit find 'Verse.Thing.SpawnSetup(Verse.Map, bool)' --callers --callees
rimkit find Verse.Thing.SpawnSetup --overrides --index .rimkit/index.json
rimkit find Demo.IWorker.Work --implementations --index .rimkit/index.json --json
```

A query with no parameter list includes every matching overload. Add parameter
types and, for generic methods, metadata arity such as ``Method`1`` to narrow the
query. Use an assembly index with the declaring DLL and any caller DLLs you want
to search. `--index` takes precedence over `RIMKIT_INDEX_FILE`. Without either
setting, RimKit loads the configured game's Assembly-CSharp and the selected
source-package assemblies. Use `--with-source PACKAGE` to include a package.

An exact call result names the method referenced by a static IL instruction.
A possible call result identifies a candidate body reached through a base
virtual slot or interface method at a `callvirt` site. Direct `base.Method()`
calls do not dispatch. Keep the IL offset and assembly hash when referring to a
call site. Unindexed assemblies, constructed generic types, reflection and
delegate invocation can leave relations unresolved.

## Build and check an index

```sh
rimkit index index_build --request '{"assemblies":["Example.dll","Dependency.dll"],"output":".rimkit/index.json"}'
rimkit index index_status --request '{"index":".rimkit/index.json"}'
```

PE indexes are built on first use and cached per DLL SHA-256 under
`$XDG_CACHE_HOME/rimkit/pe-index` (default `~/.cache`). A rebuild reuses cached
metadata for unchanged DLLs and extracts changed inputs. Status reports which
inputs are current, missing, unreadable, or changed. An explicit `inputs` list
also checks whether the selected input set has changed. If supplied at build
time, `profile` adds the selected profile file to the manifest. A stale index
requires a rebuild before graph queries can return trusted results.

## Compare two revisions

```sh
rimkit diff api Previous.dll Current.dll
rimkit diff def Previous.xml Current.xml
rimkit diff mod ../Previous . --json
```

API comparisons cover public and protected types and members, including
overload signatures and metadata modifiers. Def comparisons describe raw XML
changes. Mod comparisons include assembly changes, raw Defs and patches,
package metadata, load folders, and literal Scribe keys when source is
available. Removed Defs, changed class bindings and removed Scribe keys flag
migration review. Compare each selected mod profile and verify save/reload in
the game to establish behavior.
