# RimWorld 1.7 readiness runbook

This file defines what is required before RimKit can claim operational 1.7
support. The catalog entry alone is not evidence.

## Required external inputs

Obtain, without placing them in git:

- RimWorld 1.7 runtime;
- .NET SDK 10;
- `Assembly-CSharp.dll`;
- `UnityStubs.dll`;
- `Waylith.dll`;
- Harmony 3;
- ExtraMod 1.7 and its source/Defs when ExtraMod work is tested;
- Pickle 1.7 when acceptance scenarios use Pickle.

Record `Version.txt`, every input path and SHA-256 in a version-specific
reference/dependency lock. Do not reuse a 1.6 DLL under a 1.7 filename.

## Preflight

```sh
dotnet --list-sdks
cat "$RIMWORLD_STEAMAPPS/common/RimWorld/Version.txt"
sha256sum \
  "$RIMWORLD_STEAMAPPS/common/RimWorld/RimWorldLinux_Data/Managed/Assembly-CSharp.dll" \
  "$RIMWORLD_STEAMAPPS/common/RimWorld/RimWorldLinux_Data/Managed/UnityStubs.dll" \
  "$RIMWORLD_STEAMAPPS/common/RimWorld/RimWorldLinux_Data/Managed/Waylith.dll"
```

The requested profile and `Version.txt` must both begin with `1.7`. If either
does not, the run is `BLOCKED`.

## Build gate

Use an SDK-style project targeting `net10.0` and `rwbuild.py` with the 1.7
lock. Confirm:

- Harmony major is 3;
- compiler references exactly match the lock;
- no UnityEngine 1.6 DLL is resolved;
- the manifest records all input hashes;
- staging contains only the mod DLL and manifest;
- the staged mod DLL hash is stable on a repeated build.

Generated 1.7 fixture DLLs can test lock mechanics, but cannot pass this gate
as compatibility evidence.

## Template gate

Every template claiming 1.7 must have an explicit `versions` entry and be
checked against real 1.7 inputs. For C# templates:

```sh
rwtemplates.py TASK --version 1.7 --references references-1.7.json
rwbuild.py PROJECT --version 1.7 \
  --references references-1.7.json --stage STAGING
```

For Harmony, verify the exact target overload and run a runtime patch test.
For ExtraMod, verify the selected ExtraMod source, Defs and `Extra.dll`; a 1.6
`extra-racegroup` result cannot be reused.

## Runtime gate

Package the staged assembly into a real mod directory containing
`About/About.xml`, supported version `1.7`, and the correct `1.7` load folder.
Run `rwaccept.py` with a known readiness marker. Retain:

- matching game/profile versions;
- generated ModsConfig;
- command;
- Player.log and log hash;
- clean `rwlog` result;
- map marker where applicable;
- named Pickle report where applicable;
- save/reload report for stateful behavior.

Startup smoke alone is `load_tested`; it is not `runtime_tested`.

## Current status

As of this repository state the gate is `BLOCKED`:

- local game is 1.6;
- only .NET SDK 8 is installed;
- no local ExtraMod 1.7 assembly was found;
- 1.7 build tests are skipped;
- no real 1.7 runtime acceptance exists.

Do not change this status based on stub DLL tests.
