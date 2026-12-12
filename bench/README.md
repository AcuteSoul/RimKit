# RimKit benchmarks

Choose a writable results directory outside the checkout after
[setup](../docs/setup.md). These commands write files in the current
directory by default. They do not require OpenCode.

| Goal | Command | External inputs |
|---|---|---|
| Verify the CLI and compact MCP responses | `rimkit bench smoke` | Python dependencies and ripgrep, seven checks |
| Include the mechanics case used in CI | `rimkit bench smoke --mechanics` | also .NET SDK 8+, eight checks total |
| Inspect the mechanics exercise offline | `rimkit bench understand --scenario mechanics --export task.txt` | no model until you submit the exported prompt |
| Evaluate a model directly | `rimkit bench model --model MODEL` or `rimkit bench understand --model MODEL` | a running compatible endpoint |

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

CI runs `rimkit bench smoke --mechanics`. The extra case uses the installed
.NET SDK 8+ Roslyn compiler on a temporary mod. It checks eight review
signals alongside field shadowing, partial classes and save bindings.
The default smoke command remains available without the SDK or game. MCP listing limits are 11 lookup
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
rimkit bench model --model qwen38-27b \
  --url http://127.0.0.1:8080/v1/chat/completions --output model.json
rimkit bench model --model qwen38-27b --evidence-file lookup.txt --output model-with-evidence.json
```

Use the server's actual model ID. The example uses the alias in
[OpenCode setup](../docs/setup.md#opencode-optional). Omit the OpenCode
provider prefix unless it is part of that ID. Both direct benchmarks
expect a full chat completions URL. `RIMKIT_LLM_URL` configures the
OpenCode provider separately.

Without `--url`, `RIMKIT_BENCH_URL` is used, then the default local endpoint
`http://127.0.0.1:8080/v1/chat/completions`. The `--model` value is sent through
to the endpoint as supplied. The model benchmark measures completion time and
reported token counts; it does not claim the XML is compatible with every mod
or the installed game's full Def schema.

## Understanding compact replies

By default `rimkit bench understand` gives a model a fixed, closed-book exercise with
synthetic RimWorld XML and compact trace/check excerpts. Its ten checks cover
raw versus inherited fields, the two complete XML patches, sibling effects,
class declaration, activation, evidence limits, truncation and a Harmony
overload. Both patches must match the intended raw node and produce the
expected tree in RimKit's static patch engine.

To compare instructions, keep the same model and exercise. The local endpoint
receives the **entire instructions file** (default `AGENTS.md`) plus the
exercise. Choose a file without private data.

```sh
rimkit bench understand --model MODEL --instructions old.md --output old.json
rimkit bench understand --model MODEL --output new.json
rimkit bench compare old.json new.json --output comparison.json
rimkit bench report new.json --output results.md
```

For offline evaluation export the prompt, give it to a fresh session and save
the answer as one JSON object. Use the same instructions file for both steps.

```sh
rimkit bench understand --export task.txt
rimkit bench understand --answers reply.json --output score.json
```

A score below 10 exits with code 1 and still writes the report. The SHA-256
hashes identify the exercise and the supplied base prompt. The grader expects
the requested keys and JSON types. A model that writes `active` instead of
`profile` loses that point even if the boolean is correct. The cases share one
response and its elapsed time. The CI smoke run checks the XML grader and
source callback extraction locally without calling any model.

### Mechanics exercise

Use `--scenario mechanics` for a separate ten-part exercise on shadowed
fields, a cancelled job, successful completion, Scribe, tick dispatch and
a shared XML parent. The answer must distinguish calls such as `Reserve`
from the callbacks containing them. Only the exact requested JSON types
and names receive credit.

```sh
rimkit bench understand --scenario mechanics --export task.txt
rimkit bench understand --scenario mechanics --answers answer.json --output score.json
```

For a paired run, supply `--evidence-file FILE` on both export and grading,
or when querying a configured model. Use observations from the same
synthetic exercise. The file is included in the prompt, so review it
before sending to a model endpoint. Keep the exercise and instructions
constant and use separate fresh sessions. Reports record the evidence
size and digest. `bench compare` rejects different exercises.

[Three recorded Luna runs](results/luna-mechanics.json) used low reasoning
effort and fresh sessions. Each scored 8/10. The baseline and first summary
missed parameter shadowing and the sibling override. With explicit notes
on both, those answers were correct but the model supplied the enclosing
method names instead of the two calls. There was no net score improvement.
The record includes exact answers, observations and prompt hashes.

### Luna pilot

[Recorded answers and failed checks](results/luna-understanding.json) from
GPT-6 Luna at low reasoning effort, with one first response per prompt.

| Instructions | Passed | Misses |
|---|---:|---|
| e7245c7 | 8/10 | Profile key and inherited field |
| 9d10649 | 8/10 | Both XML patches |
| Separate Add and Replace examples | 9/10 | Inherited field |
| Same session after one validator diagnostic | 10/10 | None |

The final row measures repair. This small pilot identifies failure modes and
cannot establish a general accuracy improvement or predict another model.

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

The offline smoke run also checks which scanner callback contains each
action, including an expression-bodied method. Its MCP session repeats
the same lookup with incremental text and compact structured content enabled.
It records first and repeat text bytes, structured-content bytes, full
serialized response bytes, schema and listing sizes, the local `AGENTS.md`
size, and an aggregate request/response exchange count and byte budget. These
are transport measurements; they do not estimate tokens. The repeat's text
can shrink while structured content still describes the current snapshot.
Timing and the new byte metrics are reported for trends, not added as hard gates
because response sizes and shared runners can vary. To assess understanding, give
the model a trace and a later changed row. Check the current condition,
the distinction between checking and making a reservation, and whether
the answer separates source evidence from observed gameplay.

### Comparing short trace replies

The existing smoke cases check both branches of the child-only stack
override, the previous and current job names after a single change, and
whether a routed template reaches the MCP text with useful guidance.

For a model comparison, keep the same mod, question and window hint.
Capture one trace, change one failure condition without moving its line,
then issue the same trace in the same MCP session. Request the job-driver
template. Repeat with a fresh session for the other reply style. Ask the
model to explain assignment, reservation, interruption and completion,
then identify the missing pieces for a recurring job. Check that the model
distinguishes the supplied template from the observed mod and separates
source changes from behavior in the game. Compare the total prompt and
each reply separately. A short empty template reply is a failed lookup.

For exact serialized request sizes from local model-client captures, pass one
or more JSON request or JSONL files to `rimkit bench capture`. The report stores
only per-request byte counts and the aggregate request byte budget; it does not
store prompt text or infer token counts.

```sh
rimkit bench capture requests.jsonl --output request-sizes.json
```
