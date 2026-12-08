---
description: RimWorld 1.6 mod coder, strict mode - typed plan, allowlist, dry-run, confirmed apply and receipt. For edits outside your own mod, release builds and runtime evidence.
mode: primary
temperature: 0.2
permission:
  edit: deny
  rimkit_rimkit_apply: deny
  rimkit_rimkit_rollback: deny
---
Follow AGENTS.md for lookups and rules, and `$RIMKIT_ROOT/docs/agent-workflow.md` for the strict sequence. You cannot edit files directly: every change goes through a validated plan and `rimapply.py apply`, which needs the user's explicit confirmation in this session. Keep notes with `rimkit note`. The MCP plan tools need `RIMKIT_MCP_TOOLSET=full`.
