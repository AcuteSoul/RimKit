# RimKit strict layer (optional)

RimKit is a toolkit for RimWorld modding; the usual way to work with it is in
[AGENTS.md](../AGENTS.md) and is the only place it is written down. This
document describes a separate, optional layer on top of the tools: typed
plans, an allowlist, ownership manifests, dry-run, confirmed apply with
backup and rollback, and receipts (`rimplan.py`, `rimallow.py`,
`rimapply.py`, `rimreceipt.py`). Nothing else in RimKit depends on it. It is
reached through the agent `rimmod-strict`, which cannot edit files directly,
and through the MCP toolset `full`. Use it when someone needs that control,
for example for changes outside your own mod or evidence handed to others.

The local game, selected profile, DLLs and decompilation remain the source of
truth. Prompts and JSON reports describe evidence; they do not replace it.

## Strict sequence

1. Trace and look up as in the light mode (`rimtrace.py trace MOD TERM`,
   `rwfind ... --json`). Keep the evidence IDs. For a compact lookup use
   `rimkit evidence ID --select evidence.0` to retrieve a producer evidence ID
   if available. The report hash itself is not an evidence ID. Resolve any `UNKNOWN` owner,
   caller or API field before planning a change.
2. Select a verified template: `rwtemplates.py TASK --version 1.6 ...`.
3. Draft the typed plan: owner, policy, ownership manifest, evidence IDs,
   expected hashes and, for each XML change, the source, operation, XPath and
   expected match count. Declare the policy's required checks with report
   paths and accepted statuses.
4. Prepare the owned changes in scratch staging. Direct writes to owned mod
   files, paths outside the allowlist, Core, Workshop, the installed game and
   Saves are prohibited.
5. Run the required checks (`rwcheck`, or `rwbuild.py` with a pinned lock for
   C#) on the staged inputs and keep their JSON reports.
6. `rimplan.py validate`, then `rimapply.py dry-run`. `rimapply.py` checks the
   allowlist itself; `rimallow.py --policy POLICY --path FILE` is only for a
   quick scope question.
7. `rimapply.py apply` only with the user's explicit confirmation. Keep the
   backup location.
8. `rwtest` or `rwaccept.py` when runtime evidence is required, then `rwlog`.
9. `rimreceipt.py`: report and diff paths, hashes, unknowns, rollback location
   and what was actually checked.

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
command and packaged files. Use `--pickle-steps` when the suite supplies
custom Pickle steps. The build DLL then goes in `Pickle/Assemblies`, which
must be enabled by the fixture's load folders. An installed mod instead lives in the game's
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

Use `rwcheck --profile ModsConfig.xml --json --history patch FILE` for
a replay through the selected input. For an external candidate, provide
its package ID with `--package`. Use `--expect-matches N` to assert an
exact count for a candidate with one XPath operation. Compare evidence
IDs and selected nodes before inferring an overlap. An unsupported or
failed earlier operation leaves the following replay unchecked.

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
scenario with normal exit and a matching retained summary establishes
`runtime_tested`. Use `--probe` with the named game-state scenario for
`game_state_observed`. The legacy `--map-marker` records only the matched
text. For save/reload, the named scenario must emit the separate report
and retain its save. A relative `--save-reload-report` resolves inside the
current run. Acceptance checks the report against that run's log and
retained save bytes.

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

## Local MCP adapter

`bin/rimkit-mcp` is an optional stdio adapter for the same sequence. Confirm
`initialize` and `tools/list` before using it. It offers only the read-only
lookup tools unless `RIMKIT_MCP_TOOLSET=work` (adds build, stage, test) or
`full` (adds plan, dry-run, apply, rollback, receipts, index and workflow) is
set; see [mcp.md](mcp.md). Read-only calls preserve the
CLI report and evidence IDs. Trace and typed plan remain required before an
edit; apply is a separate confirmed call, and receipt collection follows
apply or rollback. The CLI workflow remains the fallback.

## Supported profile

This branch supports RimWorld 1.6 only: `net472`, Harmony 2, Unity game
assemblies and Pickle 1.6. Future engine migrations are outside this
workflow.

## End-to-end local walkthrough

| Step | Command | Expected status/artifact | Evidence/blocker |
|---|---|---|---|
| setup | `rwfind --context MOD --json` | `found`, context report | exact profile; missing game/profile blocks |
| MCP | `bin/rimcode mcp list` | handshake and `tools/list` | transport discovery only |
| lookup | `rwfind --in MOD -s TERM --json` | `found` or `not_found` | scoped source evidence |
| graph | `rimkit-index.py graph_query --request ...` | checked or `stale_index` | stale index blocks trust |
| XML | `rwcheck --json --history patch FILE` | checked or `unchecked` | raw replay, not loader proof |
| examples | `rimkit-index.py search_local_examples --request ...` | bounded results | local provenance; empty is unknown |
| context | `rimkit-index.py build_context_pack --request ...` | bounded pack | byte cap, IDs, truncation |
| plan/allowlist | `rimplan.py validate PLAN ...`, `rimallow.py ...` | validated/allowed | typed ownership and policy |
| checks/build/stage | `rwcheck`, `rwbuild.py`, `rwstage.py` | checked/compiled/collected | reports and staged hashes |
| preview/apply | `rimapply.py dry-run ...`; explicit `apply` | dry_run; applied only with confirmation | backup location for rollback |
| runtime | `rwtest`/`rwaccept.py` | observed process status | Pickle/runtime may be blocked |
| receipt | `rimreceipt.py ...` | collected | report hashes and unknowns |
| release | `rimrelease.py check PACKAGE --manifest REPORT` | checked or invalid_input | local package only; no publication |

Read-only lookup, graph, history, examples, context and release validation do
not modify their inputs. Preparation creates reports or staged artifacts.
Apply and rollback are destructive, require explicit confirmation/token, and
cannot be self-confirmed by workflow. Workshop publishing is not part of this
walkthrough.

For A7 retrieval use exact lookup, then graph facts, XML patch history, local
examples and a bounded context pack. Every relation needs provenance and an
evidence ID. Never promote inferred or unchecked facts to exact, or static IL
to runtime evidence.
