# RimKit

RimKit is a small, repository-local toolkit for developing and checking
RimWorld mods. It provides API lookup, deterministic C# builds, XML checks,
safe file application, isolated startup tests, log triage, reusable templates,
and an optional OpenCode runner for local models.

The verified and supported profile in this branch is RimWorld 1.6. RimWorld
1.7 is deliberately outside this branch and is reserved for a future
migration branch.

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
manifest. `rwaccept.py` wraps `rwtest` and requires a matching game/profile
version, readiness evidence, clean log triage, and any requested Pickle and
save/reload assertions.

```sh
bin/rimapply.py dry-run apply-plan.json
bin/rwaccept.py /path/to/mod \
  --profile /path/to/ModsConfig.xml \
  --version 1.6 \
  --ready "READY"
```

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
