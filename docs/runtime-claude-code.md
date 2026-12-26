# Claude Code Runtime Validation (`AEA-04-01`)

- **Validated CLI Version**: `2.1.358 (Claude Code)`
- **Installation Layout**: `.claude/skills/`, `.claude/agents/`, `.claude/commands/`, `.claude/settings.json` (`PreToolUse` hook on `Edit|Write`), `CLAUDE.md`, `.mcp.json`
- **Role Delegation**: Native subagent definitions in `.claude/agents/` (`aea-explorer`, `aea-architect`, `aea-implementer`, `aea-verifier`, `aea-reviewer`) with distinct review context enforced via `aea review-packet <run_id>` and `aea submit --stage review`.
- **Approval & Gate Boundaries**: Verified `PreToolUse` hook (`python3 -m aea gate authority --check-only`), non-TTY `aea approve` rejection, MCP `aea_approve` rejection, and fail-closed `security` gate blocking on hardcoded secrets.
- **Unsupported / Guarded**: Paid remote LLM API execution is not triggered during automated CI/offline smoke tests; runtime smoke exercises deterministic layout, config preservation, MCP JSON-RPC, and isolated git worktree workflow.
