# RimKit benchmarks

`rimkit bench smoke` runs deterministic, offline regression checks. It exercises
RimKit's static patch validator on both matching and nonmatching XML, profile
metadata parsing, C# lookup line parsing, doctor diagnostics, and the MCP lookup
listing. It writes JSON timing and size metrics. The smoke suite has no RimWorld
installation or model-server dependency; its small synthetic fixtures do not
replace in-game acceptance.

```sh
rimkit bench smoke --output bench-results.json
rimkit bench report bench-results.json --format markdown --output bench-report.md
rimkit bench report bench-results.json --format html --output bench-report.html
rimkit bench compare before.json after.json --max-ratio 1.5
```

CI runs only the deterministic smoke suite. MCP listing limits are 11 lookup
tools, under 8 KiB for names/descriptions/schemas, and under 15 KiB for the full
listing. The same call sequence checks that a 30-hit trace returns three examples, a report ID and at most 3900 UTF-8 bytes of model text. Timing is recorded for trend comparisons, not hard-gated in CI because
shared runners are noisy.

## Optional local model run

The model command sends three independent XML tasks to an already-running
OpenAI-compatible endpoint. It never installs or downloads a model. Each task
has an independent XML and semantic oracle. Optional lookup evidence can be
provided as text or as a captured MCP tools/call JSON reply. For an MCP
reply the benchmark forwards only the text blocks seen by the model. Check
that the selected evidence is appropriate to share with your endpoint.
When evidence is provided, the command runs every task twice: with and without
the evidence, using the same semantic oracles.

```sh
rimkit bench model --model llama/qwen38-27b \
  --url http://127.0.0.1:8080/v1/chat/completions --output model.json
rimkit bench model --model llama/qwen38-27b --evidence-file lookup.txt --output model-with-evidence.json
```

Without `--url`, `RIMKIT_BENCH_URL` is used, then the default local endpoint
`http://127.0.0.1:8080/v1/chat/completions`. The `--model` value is sent through
to the endpoint as supplied. The model benchmark measures completion time and
reported token counts; it does not claim the XML is compatible with every mod
or the installed game's full Def schema.

## Existing research scripts

`bench/bench.py`, `bench/agent_bench.py`, and `bench/architecture_bench.py`
are exploratory local-model studies. They require a configured local server and,
for some tasks, an installed RimWorld profile. The archived agent run is 17/18
under the original checks. The stronger check requires a `PatchOperationReplace` targeting the
Steel `stackLimit` XPath and a nested `<value><stackLimit>150</stackLimit></value>`.
Archived results predate this change, so historical totals should not be treated
as directly comparable to a fresh run. The architecture benchmark uses separate
worktrees and compares baseline with grounded editing; `game: null` means no
in-game acceptance was run.
