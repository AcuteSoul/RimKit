# RimKit agent workflow

This is the required workflow for an agent changing a mod. The local game,
selected profile, DLLs and decompilation remain the source of truth. Prompts
and JSON reports describe evidence; they do not replace it.

## Before editing

1. Read `docs/architecture.md`, `AGENTS.md`, the target mod's guide and project.
2. Establish the selected game profile with:

   ```sh
   rwfind --context MOD --json
   ```

3. Trace the task:

   ```sh
   rimtrace trace MOD TERM
   ```

   A trace with `UNKNOWN` owner, caller or API fields is incomplete. Do not
   turn an unknown into an implementation decision.
4. Look up the exact API, overload, Def, XML tag or nearest source example.
5. Select a template:

   ```sh
   rwtemplates.py TASK --version VERSION ...
   ```

6. Create a typed plan for XML/Def changes and validate its expected XPath
   matches:

   ```sh
   rimplan validate plan.json --allowlist policy.json
   ```

7. Check every proposed path:

   ```sh
   rimallow --policy policy.json --path FILE
   ```

## Change and build

Edit only paths owned by the task. For C# use a pinned, version-specific
reference lock and stage outside the mod before publishing:

```sh
rwbuild.py Source/Mod.csproj \
  --version 1.6 \
  --references references-1.6.json \
  --stage /path/to/staging
```

The staging directory must contain only the mod DLL and `manifest.json`.
Inspect the manifest's target framework, compiler references, source hashes and
DLL hashes. The game, Workshop and Core directories are never build outputs.

For a file change, use the safe apply lifecycle:

```sh
rimapply.py plan plan.json
rimapply.py dry-run plan.json
rimapply.py apply plan.json
rimapply.py rollback /path/from/apply-report
```

`apply` requires a validated plan, ownership, allowlist membership and the
expected current hash. It creates a backup manifest. If another owner or an
unexpected current hash is found, stop with `approval_required`.

## Static and runtime verification

Run the narrowest static checks first:

```sh
rwcheck cs FILE.cs
rwcheck def FILE.xml
rwcheck patch FILE.xml
rwcheck mod MODDIR
```

For a real C# mod, `rwbuild.py` is the authoritative build path. `rwcheck cs`
is the local 1.6 convenience compiler; both use the selected 1.6 references.

For runtime evidence, the mod must be packaged as a loadable mod with
`About/About.xml`, the selected version folder, `LoadFolders.xml` when needed,
and the staged `Assemblies` directory. A raw build staging directory is not a
runtime mod.

```sh
rwaccept.py MODDIR \
  --profile ModsConfig.xml \
  --version 1.6 \
  --ready "KNOWN_READY_MARKER" \
  --pickle FEATURE --pickle-scenario "SCENARIO" \
  --save-reload-report save-reload.json
```

Only request `--pickle` and `--save-reload-report` when those checks exist.
`--ready` is required for a passing acceptance result. Startup with a clean log
proves load evidence only. A map marker, named Pickle scenario and save/reload
report are separate evidence.

Inspect the retained log artifact:

```sh
rwlog ARTIFACT/Player.log --json
```

## Receipt

Collect reports after verification, outside git:

```sh
rimreceipt.py \
  --request REQUEST \
  --task-id TASK_ID \
  --changed-file FILE \
  --command 'COMMAND' \
  --result rwcheck=rwcheck.json \
  --result rwtest=rwtest.json \
  --unknown 'real gameplay not tested'
```

The receipt must distinguish observed evidence from assumptions and must not
claim an evidence level for a command that was not run.

## Supported profile

This branch supports RimWorld 1.6 only: `net472`, Harmony 2, Unity game
assemblies, ExtraMod 1.6 and Pickle 1.6. Future engine migrations are outside this
workflow.
