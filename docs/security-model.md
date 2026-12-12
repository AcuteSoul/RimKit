# MCP security model

The plan/apply/receipt controls below belong to the optional strict layer
([agent-workflow.md](agent-workflow.md)); the default MCP toolset `lookup`
has only read-only tools.

## Paths and permissions

MCP validates registered calls and selected path arguments. The approved
roots in [the adapter](../bin/rimkit-mcp) are the checkout, the resolved
decompilation folder, scratch, the RimKit cache (`$XDG_CACHE_HOME/rimkit`)
and explicitly set `RIMWORLD_STEAMAPPS` and `RIMWORLD_MODSCONFIG` paths.
`rimcode` supplies the resolved Steam library when available. A profile
file grants access to that path only. The game, data, Workshop and current
working directories do not automatically become additional roots.

Use absolute paths under these roots for path arguments. The adapter rejects
`..` path components and checks resolved paths against the roots. Prefer a
package ID for installed mod lookups. For an external checkout use the CLI
from the mod directory, for example `rimkit find --context .` or
`rimkit trace . TERM --compact`. Avoid widening scratch to a home directory
or a drive to accommodate one project.

The MCP toolset controls discovery and calls to this server. OpenCode's
edit and shell tools have separate permissions. The bundled edit rules deny
the kit, decompilation, detected game, Workshop and user data paths. The
default agent can edit other files. Restrict its working environment to a
trusted project. MSBuild and runtime checks can execute project or mod code.
Even lookup tools can create caches, logs and helper build files.

## Strict operations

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

Index tools can write generated index files to an explicit output path.
Keep these files separate from input data. Use a fresh path under scratch
and keep reports containing local paths, snippets and logs private.

Path normalization is checked before command launch, including symlink escape
and workspace allowlists. Ownership manifests, expected hashes, policy gates,
typed plan validation, dry-run, explicit apply, backup rollback, MCP audit and
receipt hashes are separate controls. Receipt hashes identify observed bytes;
they do not provide cryptographic authentication. Stale indexes and inferred
or untrusted evidence cannot be promoted to exact or runtime evidence.
