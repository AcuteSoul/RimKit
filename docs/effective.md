# Effective Defs, patch conflicts and compatibility

The effective, impact and conflict commands return human-readable text. Read warnings and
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

## Inspect one value

```sh
rimkit find -d Steel --field statBases.MarketValue --mod .
rimkit find -d Steel --parents --mod .
rimkit find -d Steel --references --limit 5 --mod .
rimkit find -d BaseResource --children --mod .
rimkit xpath '/Defs/ThingDef[defName="Steel"]/statBases/MarketValue' --mod .
```

Substitute the actual `Name` of a parent for `BaseResource`. Select a
particular tag with `--type ThingDef` if two kinds of Def share a name.
`--parents` starts at the nearest named parent. `--children` includes
transitive descendants. `--references` checks direct XML text and attributes.
These queries accept `--profile PATH`, `--limit N` and `--json`. Field paths
use dots or slashes. Repeated matches produce separate rows. A container
returns a child count. Inspect a leaf for its value.

The file and line identify the declaring Def. Related patch entries identify
operations that selected that Def or its parent chain. They can also touch
other fields. Use `--effective` for the full static result. `xpath` works on the
patched XML before inheritance and accepts element selections only. A partial
replay yields `unchecked` even if it returned useful matches.

For a matching [RuntimeProbe capture](../acceptance/README.md), pass
`--compare-runtime FILE` to `--field`. Inspect `results[0].runtime.status`.
`match` and `mismatch` describe the two values. Either is a successful lookup.
`unknown` means the input could not establish a comparison. The check compares
the version, active package order, Def type, name and field. A changed checkout
can still have the same package ID. Verify the input files and snapshot hash
separately before attributing a difference to a particular mod.

## Draft XML

```sh
rimkit blueprint Steel --name MyMod_Material --mod .
rimkit blueprint Steel --minimal --field statBases.MarketValue --mod .
rimkit blueprint Steel --patch --field stackLimit --mod .
```

The first two forms use an unpatched declaration and keep its parent and
dependency attributes. The minimal form keeps the label, new identity and
the top-level branch containing the requested field. Check required fields,
translation keys, dependencies and self-references before loading a new Def.

The patch form inspects raw XML after supported operations. It replaces a
declared leaf or adds a leaf inherited from a parent to the existing child
container. It declines ambiguous targets, missing containers, list items and
partial replay. Edit the printed value and verify the intended load position
with `rimkit check --json --history patch FILE`. Output goes to stdout and
diagnostics to stderr. No command here installs a patch or writes to the mod.

## Check mod resources

`rimkit check resources DIR [--profile PATH] [--limit N] [--json]` checks the
selected load folders. Duplicate keys within one language and translation
category and invalid language roots are errors. Review findings cover missing
translations relative to local English Keyed entries, differing placeholders,
literal C# `Translate` keys, simple DefInjected paths (including numeric list
indices), and `texPath` or `uiIconPath` references. File locations for textures
identify the containing declaration.

The texture search considers loose files in the selected mods, directional
suffixes, folders and known vanilla paths. Case differences, bundled assets,
custom graphics loaders, runtime fields, external translation keys and grammar
rules need review. A clean result covers only the supported checks. Inspect
`counts` and `truncated` in JSON. Errors have priority in the displayed sample.

## Conditional XML and inheritance

Patch XPath selects raw Defs before `ParentName` inheritance. With a profile,
the replay evaluates `MayRequire` (all listed packages) and `MayRequireAnyOf`
(at least one) on `PatchOperationSequence` items. Inactive items are recorded
as `skipped`. The top-level `Operation`, `operations` container and
`match`/`nomatch` branch wrappers ignore those attributes. RimKit warns
when it encounters an ignored guard. Sequence item guards without a known
profile are unchecked.

The effective model applies supported Def and list-item guards after raw
replay, then merges inherited fields. Nested `li` items append, and
`Inherit="False"` replaces the inherited element. A profile's version and
active packages determine which `LoadFolders.xml` entries are used.

## Compatibility scenarios

```text
rimkit check compatibility DIR [--profile PATH] [--without PID ...] [--order PID,PID ...] [--json]
```

The selected scenario uses the active profile and tests the mod in `DIR`.
If the mod is inactive, RimKit appends it to the simulated load order.
The required-only scenario keeps Core, the target mod and its declared
transitive dependencies. The automatic optional scenario removes active
optional DLC and optional packages mentioned by target load-order rules
or conditional XML. Repeat `--without PID` to remove those packages together
in a separate scenario. `--order PID,PID` reorders the named packages in
their existing slots. Repeat `--order` to compare additional orders.

The report includes dependency and order findings, target patch operation
statuses and effective XML changes relative to the selected scenario. Def
changes cover target-owned Defs, the target's patch targets and their
inheriting descendants. JSON includes selector match counts and SHA-256
hashes of changed effective XML. Exit 0 means the static scenarios completed
without a reported incompatibility. Exit 1 indicates a detected problem,
and exit 2 indicates an incomplete scenario or unusable input.
An unchecked replay can produce partial comparisons. All variants are
simulated in memory and leave the profile and game files untouched.
