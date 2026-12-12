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
