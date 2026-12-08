# Analogue audit

This audit records primary public sources checked for the Phase 0 design.
Recommendations are limited to interfaces and ideas visible in those sources;
the local RimKit implementation remains authoritative.

| Project or workflow | Observed interface or practice | Portable decision | Source |
|---|---|---|---|
| RimWorldForge | Separate static validity, runtime proof, and provenance reports; warns against false certainty | Keep evidence levels independent and attach hashes/provenance to receipts | [ARCHITECTURE.md](https://github.com/SenjuWoo/RimWorldForge/blob/main/docs/ARCHITECTURE.md) |
| rimworld-mod-mcp | Structured diagnostics, timestamp/sequence polling, isolated test sessions, explicit destructive confirmation | Use structured diagnostics and isolated artifacts; keep mutation approval explicit | [README.md](https://github.com/mushroomTW/rimworld-mod-mcp/blob/main/README.md) |
| Claude Code | Permission rules and PreToolUse hooks | Enforce allowlists in policy/hooks rather than agent prose | [Permissions](https://code.claude.com/docs/en/permissions) |
| Codex | Sandbox and approval policies | Treat workspace boundaries and approval as enforcement controls | [Agent approvals](https://developers.openai.com/codex/agent-approvals-security) |
| OpenCode | Ordered allow/ask/deny permissions and configured agents/skills | Preserve local policy as the control plane; transports remain adapters | [Permissions](https://opencode.ai/docs/permissions), [Agents](https://opencode.ai/docs/agents) |

## Not carried into the first version

- `rimworld-mod-mcp` has no canonical path allowlist in its published security
  guidance; its write model is therefore insufficient for RimKit's safety gate.
- Broad live-game bridges add mutation surface before the local evidence and
  receipt contracts are stable.
- Hosted indexes and embedding services conflict with local-only provenance.
- Decompiled game assets and analyzed mod assets must remain local and subject
  to the applicable EULA or mod license.

## Unknowns

No authoritative public project matching the requested name `RimDiag` was
identified after exact-name, GitHub, RimWorld, CLI, and MCP searches. No
interface or license claim is made for it.
