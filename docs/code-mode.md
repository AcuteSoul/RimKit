# Restricted declarative workflow composition

RimKit deliberately exposes `rimkit.run_workflow`, a declarative workflow
runner rather than executable JavaScript Code Mode. It accepts a list of
registered tool calls.
There is no eval, shell, Python, subprocess, dynamic import, network or
filesystem API.

The runner allows at most 16 calls, one shared runtime/build mutation, 16 KiB
of input and 256 KiB of aggregate results. Plan
creation, dry-run and receipt collection are preparation steps and may be
composed. A failed call stops the workflow. Results can be passed to later calls with
`{"$from":0,"path":"result"}`; the referenced value is copied through the
same normal tool validation.

Only registered RimKit tools are accepted. `get_receipt` and nested
workflows are not callable from a workflow. Apply and rollback always return
`approval_required` inside a workflow, even when arguments contain
`confirm: true` and a token; external confirmation must be a separate
`tools/call` with a host-issued session token.
Each attempt is recorded in the session audit trail.

The whitelist is the registered `rimkit.*` tool set returned by `tools/list`.
Read-only lookup, preparation, build/stage, runtime and destructive apply or
rollback remain separate. The workflow runner is bounded composition, not a
read-only tool: preparation and runtime/build steps can invoke their registered
CLI owners. There is no shell, arbitrary filesystem, network,
`eval` or `exec`; path validation, output caps and the 16-call/256 KiB limits
apply. Apply/rollback need an external confirmation token and cannot be
self-confirmed by a workflow. Context packs are bounded evidence inputs, and
the MCP audit plus final receipt retain the command/report trail.
