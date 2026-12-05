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

Build staging holds `Assemblies/Mod.dll` and `manifest.json`. Inspect the
manifest's target framework, compiler references, source hashes and DLL
hashes. To create a loadable mod directory, package that staging output with
the source mod's metadata and content.

```sh
rwstage.py /path/to/staging \
  --source-mod /path/to/source-mod \
  --output /path/to/loadable-mod \
  --version 1.6
```

Use an existing parent directory in the workspace or a separate output area.
Packaging places the pinned DLL under `1.6/Assemblies` and preserves the
source layout of runtime assets. It retains custom load folders and adds the
`1.6` entry in the output configuration when required. The packaging
manifest records hashes for packaged source files, output files, the staged
DLL and the build manifest. Reusing an output requires matching inputs,
command and packaged files. An installed mod instead lives in the game's
Mods or Workshop directories. The build and packaging commands use separate
outputs outside those directories.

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

Run `rwcheck mod` on the loadable directory before acceptance. Install the
RimWorld 1.6 runtime and any dependencies separately. Named scenarios require
Pickle for RimWorld 1.6.

```sh
rwaccept.py /path/to/loadable-mod \
  --profile ModsConfig.xml \
  --version 1.6 \
  --build-manifest /path/to/staging/manifest.json \
  --ready "KNOWN_READY_MARKER" \
  --pickle-feature FEATURE --pickle-scenario "SCENARIO" \
  --require-save-reload --save-reload-report save-reload.json \
  --output /path/to/acceptance.json
```

The build manifest opts into a preflight SHA-256 comparison of the DLL bytes
in the mod directory. Without it, the report records provenance as unknown.
A passing acceptance result always requires a readiness marker and verified
clean log triage. Startup establishes `load_tested`. A named passing Pickle
scenario establishes `runtime_tested`. Use `--map-marker` to check a map
loading marker. For tasks requiring save/reload, use `--require-save-reload`
and supply the external report. A supplied report is also mandatory to pass
when `--save-reload-report` is used on its own.

Acceptance snapshots Player.log and retains the snapshot path and hash,
error groups and parser verdict. Use `log_evidence.log_path` to recheck the
same bytes.

```sh
rwlog /path/from/log_evidence.log_path --json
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
  --result rwaccept=/path/to/acceptance.json \
  --unknown 'real gameplay not tested'
```

The receipt must distinguish observed evidence from assumptions and must not
claim an evidence level for a command that was not run.

## Supported profile

This branch supports RimWorld 1.6 only: `net472`, Harmony 2, Unity game
assemblies, ExtraMod 1.6 and Pickle 1.6. Future engine migrations are outside this
workflow.
