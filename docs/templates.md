# Templates

Templates are minimal fragments, not standalone loadable mods. Start a mod
with `rimkit new DIR --package author.mod [--csharp]`, then copy the closest
fragment into it. `rimkit template TASK --version 1.6` prints the fragment
with the lookups and checks it needs; `--set KEY=VALUE` renames its slots
(for example `--set prefix=GlowLamps`).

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
`def_may_require.xml` and the translation templates have not been compiled
or loaded in the game yet: check them with `rimkit check` on an installation
before relying on them.
