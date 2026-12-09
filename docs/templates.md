# Templates

Templates are minimal fragments, not standalone loadable mods. Start a mod
with `rimkit new DIR --package author.mod [--csharp]`, then copy the closest
fragment into it. `rimkit template TASK` prints the fragment with the
lookups and checks it needs; `--set KEY=VALUE` renames its slots (for
example `--set prefix=GlowLamps`). Inside a mod, C# templates use the lock
that `rimkit build MODFOLDER` wrote; XML templates use the game's own
ModsConfig.xml unless you pass `--mods-config`.

| Task | File | What it shows |
|---|---|---|
| `thing-comp` | `comp.cs` | `ThingComp` + `CompProperties`, saved counter |
| `game-component` | `game_component.cs` | one-per-game `GameComponent` |
| `harmony-postfix` | `harmony_postfix.cs` | Harmony start-up and a postfix |
| `stat-part` | `stat_part.cs` | `StatPart` |
| `mod-settings` | `mod_settings.cs` | `Mod` + `ModSettings` window |
| `hediff-comp` | `hediff_comp.cs` | `HediffComp` + `HediffCompProperties` |
| `hediff` | `def_hediff.xml` | `HediffDef` with stages and a vanilla comp |
| `job-driver` | `job_driver.cs` | `JobDriver` + `WorkGiver_Scanner` |
| `job-defs` | `def_job_workgiver.xml` | `JobDef` + `WorkGiverDef` for the driver |
| `incident` | `incident_worker.cs` | `IncidentWorker`: when it may fire, what it does, a letter |
| `incident-def` | `def_incident.xml` | `IncidentDef` for the worker |
| `mod-extension` | `def_mod_extension.cs` | `DefModExtension` and reading it |
| `mod-extension-patch` | `patch_mod_extension.xml` | `PatchOperationAddModExtension` |
| `melee-weapon` | `def_melee_weapon.xml` | craftable `ThingDef` with a parent |
| `optional-content` | `def_may_require.xml` | `MayRequire` on a Def and on a list item |
| `patch-replace` | `patch_replace.xml` | `PatchOperationReplace` |
| `patch-add-if-missing` | `patch_add_if_missing.xml` | `PatchOperationConditional` |
| `patch-optional-mod` | `patch_optional_mod.xml` | `PatchOperationFindMod` |
| `extra-racegroup` | `extra_racegroup.xml` | ExtraMod `RaceGroupDef` |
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

Status: the original templates were checked against a local 1.6
installation. `hediff_comp.cs`, `def_hediff.xml`, `job_driver.cs`,
`def_job_workgiver.xml`, `def_mod_extension.cs`, `patch_mod_extension.xml`,
`def_may_require.xml`, the translation templates, `incident_worker.cs`,
`def_incident.xml` and `logic-test/` have not been compiled or loaded in the
game yet: check them with `rimkit check` on an installation
before relying on them.

## Checks for pure C# logic

RimWorld types load only inside the game, but a class that does not use
them (a formula, a classifier) can be checked with a tiny console project.
Copy `templates/logic-test/` to `MODFOLDER/Tests/MyMod.Tests/`, point its
`<Compile Include="…" Link="…" />` at your pure `.cs` files, write one
`Check(...)` line per case in `Program.cs` and run `dotnet run` in that
folder (exit code 0 = passed). No test framework or NuGet package is needed.
`rimkit build` and `rimkit stage` ignore `Tests/`.
