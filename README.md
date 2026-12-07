# RimKit

RimKit is a small, repository-local toolkit for developing and checking
RimWorld mods. It provides API lookup, deterministic C# builds, XML checks,
safe file application, isolated startup tests, log triage, reusable templates,
and an optional OpenCode runner for local models.

The 1.6 toolchain also provides exact PE/Def facts, static graph edges, XML
patch history, bounded local-example search and deterministic evidence context
packs through read-only MCP tools. It has no embeddings, vector database,
semantic ranking or required LLM.

This branch supports RimWorld 1.6 with `net472`, Harmony 2, the Unity game
assemblies, and Pickle 1.6. RimWorld 1.7 is outside this profile.

## Contents

- `bin/` — lookup, checking, deterministic build, safe apply, acceptance, and
  log tools.
- `templates/` — starter C#, Def, and patch files.
- `acceptance/` — Pickle-based in-game acceptance fixtures.
- `bench/` — repeatable local-model benchmarks.
- `docs/` — setup, decompilation, and modding guidance.
- `tests/` — unit tests for the repository tools.
- `oc-home/` — optional OpenCode configuration and the `rimmod` agent.

## Quick start

RimKit does not include RimWorld, game assemblies, Workshop mods, saves, or
decompiled game source. Install those locally and point the tools at them with
`RIMWORLD_STEAMAPPS`, `RIMWORLD_DECOMP`, and, when needed,
`RIMWORLD_MODSCONFIG`.

From the repository root:

```sh
export PATH="$PWD/bin:$PATH"
rwfind Building_Door.PawnCanOpen
rwcheck mod /path/to/your/mod
rwlog /path/to/Player.log
python3 -m unittest discover -s tests
```

### Deterministic build

`rwbuild.py` requires an explicit version-specific reference lock. The lock
contains paths and SHA-256 values for every game/mod DLL used by the compiler.
The output is staged separately and contains only the mod DLL and
`manifest.json`:

```sh
bin/rwbuild.py Source/Example.csproj \
  --version 1.6 \
  --references references-1.6.json \
  --stage /path/to/staging
```

### Safe apply and runtime acceptance

`rimapply.py` applies only an owned, hash-checked plan and creates a rollback
manifest. For a testable package, run `rwstage.py` after the build.

- **Build staging** contains the compiled DLL and build manifest from
  `rwbuild.py`.
- **Loadable mod directory** contains the source mod's metadata and assets,
  the versioned DLL and a packaging manifest from `rwstage.py`.
- **Installed mod** is registered through the game's local Mods or Workshop
  directories. `rwtest` can temporarily link a loadable package for a test.

Install the real 1.6 game and any required mods, including Pickle for named
scenarios, separately. Run acceptance against the loadable package and pass
the build staging manifest for an on-disk DLL hash check.

```sh
bin/rimapply.py dry-run apply-plan.json
bin/rwstage.py /path/to/staging \
  --source-mod /path/to/source-mod \
  --output /path/to/loadable-mod \
  --version 1.6
bin/rwcheck mod /path/to/loadable-mod
bin/rwaccept.py /path/to/loadable-mod \
  --profile /path/to/ModsConfig.xml \
  --version 1.6 \
  --build-manifest /path/to/staging/manifest.json \
  --ready "READY" \
  --output /path/to/acceptance.json
```

A verified startup with the requested readiness marker establishes load
evidence. A named Pickle scenario also requires normal process exit and the
matching passing result in the retained summary. Run `rwlog --json` on the
acceptance snapshot at `log_evidence.log_path`.

Use `rwstage.py --pickle-steps` for fixtures that register custom steps.
The [RuntimeProbe walkthrough](acceptance/README.md) runs separate game
state and save/reload scenarios. The probe checks the actual mod order,
current map, advancing ticks and a Def value. Save/reload evidence binds
recorded assertions and the retained save file to the same named run.

For static XML diagnostics, run
`rwcheck --profile ModsConfig.xml --json --history patch FILE --package author.mod`.
The report shows operations in profile order with concrete selected nodes,
before/after XML and inter-mod overlaps. Unsupported loader behavior is
reported as unchecked.

For the full workflow, read [docs/game-modding.md](docs/game-modding.md) and
[docs/decompilation.md](docs/decompilation.md). The ownership map in
[docs/architecture.md](docs/architecture.md) explains which RimKit component
owns each responsibility.

The optional local MCP adapter is documented in [docs/mcp.md](docs/mcp.md).
It uses stdio and the existing CLI contracts; it does not provide arbitrary
shell or filesystem access.

Start with [docs/setup.md](docs/setup.md) and
[docs/graph-and-rag.md](docs/graph-and-rag.md) for index freshness,
provenance and bounded context workflows.

The mandatory agent workflow is documented in
[docs/agent-workflow.md](docs/agent-workflow.md).

## Configuration

`oc-home/opencode/opencode.json` is optional. `bin/rimcode` uses it when a
local llama.cpp-compatible endpoint is available. Set `RIMKIT_ROOT` to this
checkout when using the OpenCode runner from another working directory.

Generated files, game-derived data, local model state, reports, release
manifests and build products belong outside Git, preferably below
`/tmp/opencode/rimkit-a8-a9/` or `$XDG_CACHE_HOME/rimkit/`.

## Environment, OpenCode and local release checks

Set `RIMWORLD_STEAMAPPS`, `RIMWORLD_DECOMP`, `RIMWORLD_MODSCONFIG`,
`RIMKIT_ROOT`, `XDG_CONFIG_HOME` and `XDG_CACHE_HOME` as appropriate. The game,
decompilation, installed mods, saves and Pickle runtime are external
dependencies. A Pickle reference assembly does not replace
`RimWorks.Pickle.dll` at runtime.

```sh
export RIMKIT_ROOT="$PWD"
export PATH="$RIMKIT_ROOT/bin:$PATH"
bin/rimcode mcp list
bin/rimkit-mcp
```

OpenCode uses `oc-home/opencode/opencode.json`; set `RIMKIT_ROOT` when starting
it outside the checkout. Exact lookup, graph query, bounded context pack,
typed plan, allowlist, build/stage, dry-run, explicit apply, rollback and
receipt are documented in `docs/agent-workflow.md`.

```sh
bin/rimrelease.py check /path/to/release \
  --manifest /tmp/opencode/rimkit-a8-a9/release-manifest.json
bin/rimrelease.py check /path/to/release --previous /path/to/previous
```

RimKit does not publish to Workshop, call Workshop APIs, store Workshop IDs,
run an automatic release pipeline, provide visual proof, or claim a production
stable release. JSON validity, static IL, XML replay and an MCP handshake do
not establish gameplay runtime behavior. Pickle runtime evidence is blocked
until its external runtime DLL is installed.

## License

No license has been selected yet. Add one before publishing a public release.

## A7 exact graph boundary

PE metadata and verified metadata/IL extraction carry assembly hashes and
evidence IDs. Def links distinguish `exact`, `inferred`, `unchecked` and
`ambiguous`; text matches never become exact relations. Static IL is not proof
of runtime execution. XML history replays supported raw-Def operations and is
not the complete game loader. Context packs are deterministic and bounded.
Embeddings, vector databases, semantic ranking and required LLM execution are
absent. Pickle runtime evidence remains an external dependency.
