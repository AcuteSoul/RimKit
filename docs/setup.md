# RimKit 1.6 setup

Install Python 3 and the repository's supported .NET/OpenCode tools. RimKit
uses the Python standard library for local adapters; `ilspycmd`, the .NET
compiler, RimWorld 1.6 and Pickle are separate dependencies when needed.
RimWorld 1.7 is outside this profile. Keep game files, local mods, Workshop
content, decompiled sources, reports and generated indexes outside this
repository.

```sh
export RIMWORLD_STEAMAPPS="$HOME/.local/share/Steam/steamapps"
export RIMWORLD_DECOMP="$HOME/.local/share/rimkit/decomp/Assembly-CSharp"
export RIMWORLD_MODSCONFIG="$HOME/.config/rimworld/ModsConfig.xml"
export PATH="$PWD/bin:$PATH"
export RIMKIT_ROOT="$PWD"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_CACHE_HOME="$HOME/.cache"
```

Check the selected profile with `rwfind --context MOD`. Verify the installed
`Assembly-CSharp.dll` and, for PE decompilation, `ilspycmd`. A missing profile
or assembly is a blocker, not a passing empty result. Generated indexes and
reports belong outside Git.

The local MCP server is stdio-only:

```sh
bin/rimcode mcp list
```

The smoke path is:

```sh
bin/rimcode mcp list
bin/rimkit-index.py index_build --request '{"assemblies":[],"metadata_indexes":[],"output":"/tmp/opencode/rimkit-a8-a9/index.json"}'
bin/rimkit-index.py graph_query --request '{"index":"/tmp/opencode/rimkit-a8-a9/index.json","query":"Fixture"}'
bin/rimkit-index.py build_context_pack --request '{"query":"Fixture","max_bytes":4096}'
```

`RIMWORLD_MODSCONFIG` selects the 1.6 profile, and `RIMKIT_ROOT` must contain
`bin/rimkit-mcp`. MCP stdout is JSON-RPC only. Generated indexes, reports,
scratch packages and receipts belong under `/tmp/opencode/rimkit-a8-a9/` or
the cache directory, never in Git. Pickle runtime is installed separately:
the reference assembly does not provide `RimWorks.Pickle.dll` at runtime.

OpenCode uses `oc-home/opencode/opencode.json`. Pickle runtime is optional
external runtime evidence; the index and context-pack pipeline does not require
it.

For local examples, use the active profile and installed local Mods; add the
Workshop root and ExtraMod `Mods/extra/1.6/Source` explicitly when needed. Generated
A7 indexes and reports belong under `/tmp/opencode/rimkit-a7-complete/`.
