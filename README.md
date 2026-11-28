# RimKit

RimKit is a small, repository-local toolkit for developing and checking
RimWorld 1.6 mods. It provides API lookup, C# and XML checks, isolated startup
tests, log triage, reusable templates, and an optional OpenCode runner for
local models.

## Contents

- `bin/` — `rwfind`, `rwcheck`, `rwtest`, `rwlog`, and the `rimcode` runner.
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

For the full workflow, read [docs/game-modding.md](docs/game-modding.md) and
[docs/decompilation.md](docs/decompilation.md). The ownership map in
[docs/architecture.md](docs/architecture.md) explains which RimKit component
owns each responsibility.

## Configuration

`oc-home/opencode/opencode.json` is optional. `bin/rimcode` uses it when a
local llama.cpp-compatible endpoint is available. Set `RIMKIT_ROOT` to this
checkout when using the OpenCode runner from another working directory.

Generated files, game-derived data, local model state, and build products are
ignored by `.gitignore`; keep those outside the repository whenever possible.

## License

No license has been selected yet. Add one before publishing a public release.
