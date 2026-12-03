# Template verification

Templates are minimal fragments, not standalone loadable mods. Copy the
closest fragment into a mod with `About/About.xml`, `LoadFolders.xml`, and the
appropriate project/Assemblies layout before running a game test.

Verified against the current local profile:

```text
rwcheck cs templates/comp.cs
rwcheck cs templates/game_component.cs
rwcheck cs templates/harmony_postfix.cs
rwcheck cs templates/mod_settings.cs
rwcheck cs templates/stat_part.cs
rwcheck def templates/def_melee_weapon.xml
rwcheck def templates/extra_racegroup.xml
rwcheck patch templates/patch_add_if_missing.xml
rwcheck patch templates/patch_replace.xml
rwcheck --profile /path/to/ModsConfig.xml patch templates/patch_optional_mod.xml
```

The first nine profile-independent checks pass in the current repository.
`patch_optional_mod.xml` requires a selected profile because `FindMod` is
profile-dependent; its command is shown explicitly above. None of these
static checks proves in-game loading or runtime behavior.
