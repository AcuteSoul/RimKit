# Inspect local state

```sh
rimkit state ./MyMod pending
rimkit state ./MyMod pending --type Demo.CompService --writes
rimkit state ./MyMod pending --reads --limit 10
rimkit state ./MyMod pending --save-key
rimkit state ./MyMod pending --save-key serviceDue --json
```

Supply a field or property name with the original capitalization. If more
than one declaration matches, use the fully qualified declaring type with
`--type`. The unique owner is labeled `static` or `instance`.

The default view lists direct accesses and related evidence. Filters select
rows before the limit applies and can be combined.

| Filter | Evidence included |
|---|---|
| `--writes` | Explicit initializers, assignments, combined reads and writes, `out` and possible writes through `ref`, simple setters, local callers of methods containing direct writes, and repeated-effect signals. |
| `--reads` | Reads, combined reads and writes, possible reads through `ref`, and simple getters. |
| `--save-key [KEY]` | Conventional `Scribe_*.Look(ref field, key)` calls. Supply an exact, case-sensitive key to narrow the results. With no key argument, calls with unresolved keys are also listed. |

A caller row identifies a Roslyn-resolved local invocation and links to a
direct write in the matching method body. A property relationship links a
simple getter or setter to its backing field. Query the property to see its
own accesses and the backing field to see direct field references.
Same-name locals and parameters appear as `excluded` in the default view.

Rows can show an enclosing `if`, `else` or conditional expression, or an
immediately preceding conditional return. Recognized lifecycle method names
and simple `Scribe.mode == LoadSaveMode.…` guards label candidate resets;
the label applies to explicit assignments such as `false`, `null`, zero or
`default`. A `repeat_risk` row identifies a call shaped like `AddHediff` or
`GenSpawn.Spawn` in a named tick callback under a simple condition on the
target, where the analysis sees no direct state change or call to a known
local mutator in that callback. Review the call and condition together.

Use `--json` for row kinds, assignment text, and file and line evidence.
Related sites and guard sites carry their input hashes. Read `warnings`
and `truncated` before drawing conclusions. A filtered query with no matching
sites reports `not_found` within the selected sources.

RimKit uses a trusted Roslyn helper and .NET SDK 8+. The helper parses local
source using default C# defines without loading mod projects or game
assemblies. The results describe source sites and lexical conditions.
Runtime dispatch, indirect mutation, reachability, actual save/load
execution and gameplay remain unverified.
