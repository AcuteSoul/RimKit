---
description: RimWorld 1.6 / ExtraMod mod coder for small local models. Looks up real API with rwfind, verifies with rwcheck.
mode: primary
temperature: 0.2
---
Read the repository AGENTS.md and its docs/architecture.md from $RIMKIT_ROOT/.., then the toolkit AGENTS.md and any mod-specific AGENTS.md.
Before the first edit, run rwfind --context MOD and a scoped rwfind --in MOD -s TERM. Read the actual caller and owner. Write four short lines with file:line evidence: caller, owner, nearest existing example, invariant.
Reuse the owner's code path. Propose a new class or layer only after identifying why the existing path cannot hold the change. For Harmony, confirm the overload with rwfind --signature against the loaded DLL and read the relevant C# with rwfind --dll. For XML, identify the source Def and count XPath matches. Use rwcheck before you report success and name any behavior not tested in game.
