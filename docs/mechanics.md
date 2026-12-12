# Mechanics checks

## Find source examples

```sh
rimkit examples workgiver --uses CanReserve
rimkit examples jobs --uses Reserve --limit 2
rimkit examples workgiver --uses CanReserve --uses JobMaker.MakeJob
rimkit examples scribe --in ./MyMod/Source --interface IExposable --field pending --callback ExposeData --json
```

Search the local decompilation (`rimkit decomp`, or `RIMKIT_DECOMP`).
Use `--in DIR` to search one source directory instead. These commands
work offline. They read files and leave the mod, profile and game untouched.

| Mechanic | Evidence used for inclusion |
|---|---|
| `workgiver` | WorkGiver or WorkGiver_Scanner callback |
| `jobs` | JobDriver reservation or toil callback |
| `thinktree` | Think node job selection or condition callback |
| `thing-comp` | ThingComp spawn, tick or save callback |
| `hediff` | Hediff, HediffWithComps or HediffComp callback |
| `need` | Need update, initialization or save callback |
| `stats` | StatPart or StatWorker callback |
| `recipe` | RecipeWorker or Recipe_Surgery callback |
| `ability` | Ability or CompAbilityEffect callback |
| `gene` | Gene add, removal, tick or save callback |
| `incident` | IncidentWorker eligibility or execution callback |
| `building` | Building or ThingWithComps lifecycle callback |
| `defs` | C# Def subclass with PostLoad, ResolveReferences or ConfigErrors. For XML use `rimkit find -d NAME`. |
| `ticks` | Recognized tick callback on a supported base class |
| `scribe` | Scribe_*.Look call within a recognized save callback, including direct IExposable implementations |
| `harmony` | A conventional callback in a class marked HarmonyPatch, or a method marked HarmonyPrefix, HarmonyPostfix, HarmonyFinalizer or HarmonyTranspiler |

Repeat `--uses` to require all named actions in the same class's relevant
callbacks. Examples include `CanReserve`, `CanReserveAndReach`, `Reserve`,
`JobMaker.MakeJob`, `Toils_General.Wait` and `Scribe_Values.Look`.
`--callback` (also `--lifecycle`) restricts the search to one named callback.
`--interface` matches names in the directly declared base list, and `--field`
matches an identifier inside the selected callbacks. A field match can also
refer to a parameter, local or member on another object. Use `rimkit state MOD FIELD`
to inspect bound reads and writes.

Candidates with a wider range of action roles and relevant callbacks rank
first, with caps on both counts. Shorter classes break ties before file order.
The default is three classes, configurable from one to ten. Each shows up to
six distinct callback/action pairs or one pair per requested action if you
ask for more than six. Repeated calls do not raise a class's rank.

`--json` records source paths, SHA-256 hashes, lines and evidence IDs. Check
`status`, `skipped_files` and `truncated` before using a negative result.
`found` means a source pattern matched. `callback_declarations` identifies
declared methods, while `actions` identifies recognized expressions and their
enclosing method. For example, `TryMakePreToilReservations` is a callback,
`CanReserve` is a reservation probe and `Reserve` is a reservation attempt.
Scribe actions record literal save labels with their field expression when
recognizable. The scanner uses direct base names
and recognizable method bodies. Indirect inheritance, aliases, helpers and
conditional code can obscure or misrepresent a match. Read the method body
and verify the installed assembly before relying on behavior. Review text
is a suggestion, separate from source evidence. A brief trace can show one
such suggestion without running another search.

## Explain a mechanic

```sh
rimkit explain reservations
rimkit explain job-lifecycle --json
rimkit explain scribe --dll /path/to/Assembly-CSharp.dll
```

`rimkit explain` also covers `ticking`, `def-inheritance`, `thinktree` and
`harmony`. It gives concise RimWorld 1.6 guidance with a command to follow
up. It checks a short list of type, field or method anchors against the
installed game or Harmony DLL, or the DLL selected with `--dll`. JSON
reports the assembly path and hash for each confirmed declaration.
`metadata_status` reports `complete`, `partial`, `not_found` or `unchecked`.
The authored guidance still appears when the DLL is unavailable. In that case
the command exits 1 with `unchecked`. Confirm actual callers, patch behavior
and execution using source, static IL and game testing as appropriate.

## Check Harmony patches and save keys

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

## From a Def to a job

Start with `rimkit trace MOD WorkGiverDefName --compact`. A trace can
return exit 1 and `unchecked` while showing useful locations. In `brief`
style look for `result.declared_xml`, `references` and `inferred`. In
`compact` style look for `result.xml_class_links` and `result.mechanics`.
Groups may be omitted to fit the budget. The [producer JSON](json-contract.md#trace-and-cached-evidence)
uses `results[0].xml_class_links` and `results[0].mechanics`.

Follow a recognized `JobMaker.MakeJob` argument
(`DefDatabase<JobDef>.GetNamed("...")` or a DefOf field) to the local JobDef.

Check each action's `in` method and source line. A scanner can check
`CanReserve` in `HasJobOnThing` and create the job in `JobOnThing`.
The driver's `TryMakePreToilReservations` can attempt the reservation.
Look in `MakeNewToils` for failure conditions, movement and waits.

The same lookup follows selected links between genes, abilities, hediffs,
recipes, think trees, stats and component properties. It can show
`compClass = typeof(...)` and literal Scribe keys. Traversal stops at 32
visited nodes and bounds the depth of each kind of link. `local: false`
means the target was absent from the local Def map. It may come from Core,
a DLC or another mod. Check `active`, load folders and effective values
before reasoning about the profile.

Source matches are inferred from declarations and calls. Source order
does not establish control flow. Helpers, aliases, dynamic choices and
conditional code can obscure a target. XML links use local inheritance
before patches. Use `rimkit find -d NAME --effective --mod DIR` to inspect
the supported replay and verify actual behavior separately in game.

## Repair hints

For a failed Replace on a simple inherited field, `rimkit check patch FILE`
can return a child XPath, a small value element and the number of other
direct children. Check the wider impact with
`rimkit find -d PARENT --impact --mod DIR`. An Add on the raw child is
appropriate when only that child should override the inherited value.
Check both the target and an unaffected sibling after applying the edit.

C# diagnostics can suggest a lookup or candidate signatures for up to
three errors. Metadata suggestions require cached indexes matching the
compiler reference hashes. Verify the selected overload and compile again.
RimKit never edits a file based on a repair hint.

## Inspect local state

```sh
rimkit state ./MyMod pending
rimkit state ./MyMod pending --type Demo.CompService --limit 12 --json
rimkit state ./MyMod Pending
```

Supply a field or property name with the original capitalization. If several
types declare the name, select a fully qualified owner with `--type`.
The report identifies direct reads, writes, combined access such as `++`,
`out` and `ref` uses, and conventional `Scribe_*.Look(ref field, key)`
bindings. A constant key is shown when resolvable. A nearby `if` or
`else` can explain a reset. This is a lexical guard, not a proof of
reachability. Assignments to same-name parameters and locals within the
owner are marked `excluded`. A property getter can read an underlying
field. Query the property separately to see its callers.

For C# analysis, RimKit builds its own helper in `analysis/` on first use
with the Roslyn libraries bundled in .NET SDK 8+. It parses a snapshot
without building the mod or loading its analyzers, assemblies or scripts.
It treats files as one project using default preprocessor settings.
Aliases through references, reflection, generation, project-specific
symbols, indirect calls and missing dependencies can hide access sites.
Unresolved same-name references and syntax errors make the report partial.

## Review mechanics

```sh
rimkit check mechanics ./MyMod
rimkit check mechanics author.mymod --json
```

This optional review leaves the standard `rimkit check` workflow unchanged.
Each signal is a reason to inspect the named source location. In particular,
a helper or an inherited implementation can supply behavior outside the
matched body.

| Signal | Trigger and follow-up |
|---|---|
| `travel_wait_only` | A simple driver only moves and waits. Locate the successful effect and check whether work can be issued again. |
| `reservation_only` | The scanner returns only a reservation or reachability probe. Check other target filters and cancellation conditions. |
| `ticker_mismatch` | An explicit local ThingDef ticker and the linked component callbacks appear inconsistent. Verify inherited dispatch and effective XML. |
| `tick_add_hediff` | Direct AddHediff call at the start of a tick callback. Check repeat application, stacking and removal. |
| `reused_save_key` | Repeated constant key in direct Scribe calls in the same save method. Check scope and compatibility with older saves. |
| `stat_multiplier_label` | The only literal multiplier applied to a ref parameter differs from the only simple x-number explanation. Check the displayed value. |
| `tick_collection_copy` | A tick method copies a recognized map collection. Review the actual frequency and whether a guard already limits it. |
| `shared_parent_patch` | A direct replace or remove targets a named local parent with multiple descendants. Compare child overrides and effective values. |

Both commands accept a source directory or installed package ID. A mod
directory uses its local 1.6 folders with only its own package assumed
active. Use an installed package ID to include profile-dependent folder
selection. Standalone directories use their C# tree and local `Defs/` and
`Patches/`. The XML checks do not replay patches or resolve external
parents. Use `rimkit find -d NAME --effective --mod DIR` to investigate.

`--limit` bounds returned sites (default 20, maximum 100). `--json`
includes source hashes, evidence IDs, counts, warnings and limitations.
Exit 0 means the selected member was found or the review raised no signals.
Exit 1 includes ambiguous or missing input, incomplete analysis, SDK failure
and findings needing review. Check `status` for the distinction. Invalid
arguments exit 2. A clean static review cannot verify gameplay.
