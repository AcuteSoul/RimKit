# RimKit

RimKit is a small, repository-local toolkit for developing and checking
RimWorld mods. It provides API lookup, deterministic C# builds, XML checks,
safe file application, isolated startup tests, log triage, reusable templates,
and an optional OpenCode runner for local models.

This branch supports RimWorld 1.6 with `net472`, Harmony 2, the Unity game
assemblies, and Pickle 1.6.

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

Startup with the readiness marker and clean log establishes load evidence.
Runtime behavior requires a passing named Pickle scenario. Save/reload
requires a separate external report. Run `rwlog --json` on the retained log
snapshot at `log_evidence.log_path`.

For the full workflow, read [docs/game-modding.md](docs/game-modding.md) and
[docs/decompilation.md](docs/decompilation.md). The ownership map in
[docs/architecture.md](docs/architecture.md) explains which RimKit component
owns each responsibility.

The mandatory agent workflow is documented in
[docs/agent-workflow.md](docs/agent-workflow.md).

## Configuration

`oc-home/opencode/opencode.json` is optional. `bin/rimcode` uses it when a
local llama.cpp-compatible endpoint is available. Set `RIMKIT_ROOT` to this
checkout when using the OpenCode runner from another working directory.

Generated files, game-derived data, local model state, and build products are
ignored by `.gitignore`; keep those outside the repository whenever possible.

## License

No license has been selected yet. Add one before publishing a public release.
