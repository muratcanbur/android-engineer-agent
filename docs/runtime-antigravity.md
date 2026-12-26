# Antigravity Runtime Validation (`AEA-04-03`)

- **Installation Layout**: `plugin.json`, `.agents/skills/` (13 skills), `.agents/workflows/` (5 workflows), `.agents/rules/`, `agents/` (5 subagent definitions including `aea-reviewer`), `GEMINI.md`.
- **Role Delegation**: Antigravity supports native subagent invocation (`invoke_subagent` with `aea-reviewer` or `research`/`self`), skill discovery from `.agents/skills/`, and stdio MCP tools (`aea_*`).
- **Approval & Gate Boundaries**: Verified `GEMINI.md` merge preservation, MCP `aea_approve` rejection, fail-closed `security` gate on hardcoded secrets, distinct review packet generation (`aea review-packet`), and isolated git worktree delivery.
- **Unsupported / Guarded**: Automated offline smoke validates plugin manifest, skill/workflow/agent registration, MCP JSON-RPC, and workflow gates without invoking paid remote LLM calls.
