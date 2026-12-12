# Templates

Templates are starter fragments for an existing mod. Start a mod
with `rimkit new DIR --package author.mod [--csharp]`, then copy the closest
fragment into it. `rimkit template TASK` prints JSON. Read the decoded
`content` field for the fragment and `required_checks` for suggested lookups
and checks. It does not write files or execute those checks.
Use `--set KEY=VALUE` to rename a slot, for example `--set prefix=GlowLamps`.
C# templates use the nearest mod's generated lock or `--references LOCK`.
Def and patch templates use the configured profile or `--mods-config FILE`.
Translation templates only require well-formed XML.

Read `provides` for the supplied behavior, `must_implement` for remaining
work and `adaptation_checks` for review. The MCP summary calls the latter
`review`. Routing checks prerequisites. Compile and test the adapted mod
separately.

| Task | File | What it shows |
|---|---|---|
| `thing-comp` | `comp.cs` | `ThingComp` + `CompProperties`, saved counter |
| `game-component` | `game_component.cs` | one-per-game `GameComponent` |
| `harmony-postfix` | `harmony_postfix.cs` | Harmony start-up and a postfix |
| `stat-part` | `stat_part.cs` | `StatPart` |
| `mod-settings` | `mod_settings.cs` | `Mod` + `ModSettings` window |
| `hediff-comp` | `hediff_comp.cs` | `HediffComp` + `HediffCompProperties` |
| `hediff` | `def_hediff.xml` | `HediffDef` with stages and a vanilla comp |
| `job-driver` | `job_driver.cs` | one pending request per eligible building, scanner and driver |
| `job-defs` | `def_job_workgiver.xml` | `JobDef` + `WorkGiverDef` for the driver |
| `incident` | `incident_worker.cs` | `IncidentWorker`: when it may fire, what it does, a letter |
| `incident-def` | `def_incident.xml` | `IncidentDef` for the worker |
| `mod-extension` | `def_mod_extension.cs` | `DefModExtension` and reading it |
| `mod-extension-patch` | `patch_mod_extension.xml` | `PatchOperationAddModExtension` |
| `melee-weapon` | `def_melee_weapon.xml` | craftable `ThingDef` with a parent |
| `optional-content` | `def_may_require.xml` | `MayRequire` on a Def and on a list item |
| `patch-replace` | `patch_replace.xml` | replace a raw value and override a child field without editing siblings |
| `patch-add-if-missing` | `patch_add_if_missing.xml` | `PatchOperationConditional` |
| `patch-optional-mod` | `patch_optional_mod.xml` | `PatchOperationFindMod` |
| `translation-keyed` | `lang_keyed.xml` | `Languages/*/Keyed` strings for C# |
| `translation-definjected` | `lang_definjected.xml` | `Languages/*/DefInjected` for Def text |

Check a fragment the same way as your own files:

```text
rimkit check cs templates/comp.cs
rimkit check def templates/def_hediff.xml
rimkit check patch templates/patch_replace.xml
rimkit check --profile /path/to/ModsConfig.xml patch templates/patch_optional_mod.xml
```

`patch_optional_mod.xml` and `def_may_require.xml` need a profile with the
named mod or DLC. The translation templates have no Def schema; only their
XML is checked. Static checks do not prove in-game loading or behavior.

## A job that runs once per request

From the mod directory use the same adaptations for both fragments.
Supply a [C# reference lock](setup.md#reference-lock-for-c-builds) and
a 1.6 XML profile. For inspection without those prerequisites read
[the driver](../templates/job_driver.cs) and
[the Defs](../templates/def_job_workgiver.xml) directly.

```sh
rimkit template job-driver --set prefix=Demo --set job=Service
rimkit template job-defs --set prefix=Demo --set job=Service
```

Add `<li Class="Demo.CompProperties_Service"/>` to the intended building's
`comps`. A building starts with no work pending. Call `Request()` on its
`Demo.CompService` from your own event or schedule. Multiple requests
coalesce. The scanner checks eligibility and whether a pawn can reserve
the building. The driver attempts the reservation, rechecks the target
and waits. Put the real work effect before `Complete()` in the final toil.
Leave the request pending if the effect fails or work is interrupted.
Test with competing pawns and a save/reload during work.

For a periodic task, persist the next deadline on the building as well.
Advance it only after successful completion. The example supplies no
schedule. Its wait duration only controls how long the pawn spends working.

## Scope of XML changes

`patch-replace` expects a raw MarketValue under Steel's statBases. It
checks whether stackLimit is present on that child before inheritance,
then replaces or adds it there. Verify the effective target and a sibling
after adapting. `patch-optional-mod` checks for existing Beauty before
adding it and expects raw statBases on the selected child.

The current examples still need verification against the installed 1.6
assemblies, the selected mod profile and in-game behavior.

## Checks for pure C# logic

RimWorld types load only inside the game, but a class that does not use
them (a formula, a classifier) can be checked with a tiny console project.
Copy `templates/logic-test/` to `MODFOLDER/Tests/MyMod.Tests/`, point its
`<Compile Include="…" Link="…" />` at your pure `.cs` files, write one
`Check(...)` line per case in `Program.cs` and run `dotnet run` in that
folder (exit code 0 = passed). No test framework or NuGet package is needed.
`rimkit build` and `rimkit stage` ignore `Tests/`.
