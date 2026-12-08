# MCP security model

The plan/apply/receipt controls below belong to the optional strict layer
([agent-workflow.md](agent-workflow.md)); the default MCP toolset `lookup`
has only read-only tools.

The MCP process is an adapter, not a general sandbox. It accepts only
registered tools and validates arguments before starting a CLI. Path
arguments reject traversal, symlink escape and roots outside the RimKit,
selected game/decompilation and approved cache areas.

Existing `rimallow.py`, typed `rimplan.py` validation, ownership manifests,
expected hashes, required checks, `rimapply.py` report pinning, backup
manifest and rollback checks remain authoritative. The adapter does not
reimplement or bypass those gates. `dry_run` and `create_plan` are separate
operations; no read-only tool applies changes.

Every call writes an append-only session audit record containing a call ID,
session ID, argument hash, status, exit code, report hashes where available,
mutation flag and confirmation state. It does not store full arguments.

Destructive MCP calls additionally require `confirm: true` and a
host-issued `RIMKIT_MCP_APPROVAL_TOKEN`; the server binds that token to the
running session and never records it. Workflow composition has no arbitrary code
execution or arbitrary access to secrets. It may invoke registered RimKit CLI
owners through bounded subprocess calls; it has no arbitrary environment, network,
or filesystem API. Its limits and failure
stop are enforced before subsequent calls. A workflow cannot self-confirm
apply or rollback. Evidence IDs and producer reports are claims about the
bytes and commands observed; unavailable runtime/profile dependencies remain
unknown.

Read-only index and graph tools preserve path validation, evidence IDs, stale status
and unknowns; they cannot write game, Workshop, Mods, Saves or logs.

Path normalization is checked before command launch, including symlink escape
and workspace allowlists. Ownership manifests, expected hashes, policy gates,
typed plan validation, dry-run, explicit apply, backup rollback, MCP audit and
receipt hashes are separate controls. Receipt hashes identify observed bytes;
they do not provide cryptographic authentication. Stale indexes and inferred
or untrusted evidence cannot be promoted to exact or runtime evidence.
