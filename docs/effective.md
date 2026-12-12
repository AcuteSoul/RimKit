# Effective Defs, impact and patch conflicts

These three commands return human-readable text. Read warnings and
operation statuses even after exit 0. To save structured operation history,
use [patch history](json-contract.md#static-xml-history). See the
[worked Steel example](first-run.ru.md#пример-с-xml) for an inherited value.

RimKit can replay the supported XML patch operations against the selected raw Def corpus, then show ParentName inheritance and the XML nodes' source parent:

```text
rimkit find -d DefName --effective [--profile PATH] [--mod DIR]
```

This prints the effective Def XML, identifies fields inherited from abstract parents or declared on the Def itself, and lists recorded patch operations that selected the Def. The selected profile supplies the active mods and load order. `--mod DIR` selects a checked out or installed mod as the Def corpus context. When that mod is not active in the profile, RimKit loads its local Defs and replays its patches after the selected profile as a candidate. Without a profile, RimKit uses the game corpus and selected mod files. The output flags an inactive candidate or an unknown load order. An effective lookup stops if the selected parent chain is missing, ambiguous or cyclic.

To inspect descendants, reverse references and related patch operations:

```text
rimkit find -d DefName --impact [--profile PATH] [--mod DIR]
```

Impact includes ParentName descendants and exact Def-name strings found in XML text or attributes. It does not infer references created dynamically by C# or loader behavior.

Review patch overlaps in the profile load order with:

```text
rimkit check conflicts [--profile PATH] [--mod DIR]
```

The report groups cross-mod same-target changes, incompatible results, overwrites, uncertain intersections and repeated edits. It can expose edits on abstract parents, removals and order-sensitive operations through the selected nodes and patch operation trail.

The replay uses RimKit's static patch engine, followed by Def inheritance. It reports uncertainty when an operation requires the game loader, fails, or otherwise leaves state unchecked. In that case, later effective values or conflict findings are partial. This is a static inspection; RimWorld itself is not started.
