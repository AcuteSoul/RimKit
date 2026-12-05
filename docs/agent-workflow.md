# RimKit agent workflow

This is the required workflow for an agent changing a mod. The local game,
selected profile, DLLs and decompilation remain the source of truth. Prompts
and JSON reports describe evidence; they do not replace it.

## Before editing

1. Read `docs/architecture.md`, `AGENTS.md`, the target mod's guide and project.
2. Trace the task.

   ```sh
   rimtrace trace MOD TERM
   ```

   Resolve any `UNKNOWN` owner, caller or API fields before using them to plan
   a change.
3. Use evidence from the selected 1.6 profile. Look up the exact API,
   overload, Def, XML tag and nearest source example. Keep the evidence IDs.

   ```sh
   rwfind --context MOD --json
   rwfind --in MOD -s TERM --json
   ```

4. Select a verified template.

   ```sh
   rwtemplates.py TASK --version 1.6 ...
   ```

5. Draft the typed plan. Record the owner, policy, ownership manifest,
   evidence IDs, expected hashes, and the XML source, operation, XPath and
   expected match count for each XML change.
6. Pass every proposed path through the mandatory allowlist.

   ```sh
   rimallow.py --policy policy.json --path FILE --report-dir /path/to/evidence
   ```

7. Declare the policy's required checks in the plan with names, report
   locations and accepted statuses.
8. Prepare the owned changes in scratch staging. Direct shell writes to
   owned mod files, paths outside the allowlist, Core, Workshop, the
   installed game, and Saves are prohibited.
9. Run the required checks and `rwcheck` or the pinned build on the staged
   inputs. Save the check reports and then validate, dry-run and apply.

## Policy, ownership and required checks

The [policy schema](../schemas/allowlist.schema.json) defines a workspace,
exact allowed files, forbidden paths and required check names. Deny rules
take precedence. The external policy is mandatory for writes. An approval
must come through the policy and ownership inputs. The tools reject targets
outside the workspace, traversal, symlinks, directories and workflow inputs
such as the ownership manifest. Read-only lookup commands need no policy.

The schema 1 ownership manifest has a `workspace` and a `files` object.
Map each workspace-relative path to an object with `owner` and `sha256`.
Use a null hash for a file that will be created. The short form
`{"files":{"path/file.xml":"owner"}}` is supported. In both forms, the plan's
`expected_sha256` is checked against the live bytes. With the long form,
the ownership hash is checked independently. Changing the ownership manifest
requires separate owner approval.

The [apply plan schema](../schemas/apply-plan.schema.json) describes file
changes. Set `allowlist` and `ownership_manifest` to external paths, and
`evidence` to Phase 4 evidence IDs. An optional `profile` pins the selected
1.6 configuration by path and SHA-256. For XML, put `target.source`,
`operation`, `xpath` and `expected_matches` on the plan or the corresponding
file entry. For a new XML file, use zero expected matches. Supply the intended
file bytes as `content`, `content_base64`, or a staged `source` relative to the
workspace. The XML intent checks the XPath against the original bytes. Apply
publishes the supplied bytes. Keep staged inputs separate from change targets.

For example, declare these checks when the policy requires `rwcheck` and
`rimreceipt`.

```json
{
  "required_checks": [
    {"name": "rwcheck patch", "report": "/path/to/rwcheck.json", "accepted_statuses": ["checked"]},
    {"name": "rimreceipt", "report": "/path/to/preflight-receipt.json", "accepted_statuses": ["collected"]}
  ]
}
```

`rwcheck patch` matches `rwcheck.patch`. A tool family such as `rwcheck`
matches its subcommands. Each report needs schema 1, a matching operation,
an accepted status and a successful verdict when one is present. A failed
status, `ok: false` or a nonzero `command_exit_code` blocks the plan. Keep the
reports beside the plan or use absolute paths. The validation record pins
their bytes, and the apply report retains each parsed report and SHA-256.
These hashes identify the reviewed reports. Keep their commands and inputs
in the receipt to establish what was checked.

## Change and build

For C# use a pinned, version-specific reference lock and stage outside the
mod before publishing.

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

## Validate, preview and apply

Save a validated plan and preview the exact proposed changes.

```sh
rimplan.py validate plan.json --output validated-plan.json --report-dir /path/to/evidence
rimapply.py dry-run validated-plan.json --report-dir /path/to/evidence
rimapply.py apply validated-plan.json --report-dir /path/to/evidence
```

`rimapply.py plan plan.json` can also write the validation record to the plan
file. `check` and `dry-run` leave the plan and mod bytes untouched.
`apply` requires a validated plan and rechecks the policy, ownership, expected
current hashes, profile and required check reports before writing. It creates
a backup before the first write and verifies every post-apply hash.

With `--report-dir`, each invocation of the policy or plan/apply commands can
return a `report_path`. Rejections retain the original plan bytes when readable,
the policy and ownership paths and hashes, violations, expected and available
actual hashes, and proposed file changes at `diff_artifact`. Resolve refusals
before proceeding. Return the report path, hashes, unknowns and the backup
location to the user.

Pass `backup_location` from the apply report to roll back. Rollback checks the
manifest digest, policy and ownership pins, backup bytes and all live post-apply
hashes before restoring any file. Keep the backup private and intact.

```sh
rimapply.py rollback /path/from/backup_location --report-dir /path/to/evidence
```

## Static and runtime verification

Run the narrowest static checks on staged inputs before apply.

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
