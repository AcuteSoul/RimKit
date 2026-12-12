# Mechanics checks

`rimkit check harmony DIR` scans C# source for explicit Harmony targets and
checks patch arguments against unique indexed overloads when metadata is
available, including parameter types and Harmony special arguments. It reports
repeated target declarations as collision risks. It does not claim
that a patch binds to the intended overload. Harmony patch parameters must
match the selected method, including `ref` and `out`; special names such as
`__instance`, `__result`, `__state`, `__args`, and `__0` have Harmony-defined
meaning and depend on the target signature. Use `rimkit find Type.Method` and
`rimkit find --signature DLL TYPE MEMBER` to inspect exact game metadata, then
`rimkit check cs DIR` to compile the patch.

`rimkit check saves DIR [OLD_DIR]` scans for literal `Scribe_*.Look` keys in
C# source. Supplying the prior source directory compares added and removed
keys, which helps find accidental save migrations after a field rename.
If either tree has no C# files, RimKit skips the comparison and reports why. Keep
the serialized key stable when renaming a C# field, or add an explicit
migration. Review duplicate keys and base `ExposeData` calls manually.

Both checks also flag lifecycle classes such as `JobDriver`, `WorkGiver`,
`HediffComp`, `ThingComp`, `GameComponent`, `IncidentWorker`, and `ModSettings`
with relevant callbacks to review. These are review hints, not required-method
rules. `ThinkTree`/think nodes and `RecipeDef` XML links are shown by `rimkit
trace MOD TERM` when found.

Trace can read static caller edges from an index at `MOD/.rimkit/index.json`,
or from the file named by `RIMKIT_INDEX_FILE`. Those edges describe possible
calls in the indexed assemblies, not runtime execution.

These are bounded source scans, not C# or Harmony interpreters. Calls hidden in
helpers, generated source, dynamic targets, conditional compilation, and
indirect persistence can be missed. A reported risk needs review; a clean
result does not establish runtime correctness or save/reload compatibility.

## Following an implementation

Build a static call index from DLLs you want to inspect. From the mod directory:

```sh
rimkit index index_build --request '{"assemblies":["1.6/Assemblies/Example.dll"],"output":".rimkit/index.json"}'
rimkit trace . Example_Station --compact
rimkit find -d Example_Station --effective --mod .
```

With `output` the build returns the index path and a short preview. The full
records stay in the index. Failed or incomplete builds leave an existing file
in place. Rebuild indexes created before direct DLL indexing retained IL calls.

Trace resolves local XML parents before patch replay. Use the effective lookup
to check whether profile patches change the class. The source scan matches
qualified class names and records declared lifecycle methods with line numbers.
For a Def, IL edges follow those methods by declaring type and member name.
Overloads can share a name, so verify individual signatures. A stale input
hash prevents the trace from using an old call graph. Calls through delegates,
virtual dispatch and runtime Harmony patches need separate verification.
