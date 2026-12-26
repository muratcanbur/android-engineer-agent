# Codex Runtime Validation (`AEA-04-02`)

- **Validated CLI Version**: `codex-cli 0.180.0`
- **Installation Layout**: `AGENTS.md`, `.agents/skills/`, `.codex/workflows/`, `.codex/config.toml` (`model_instructions_file = "AGENTS.md"`, `approval_policy = "on-request"`).
- **Honest Capability Parity**:
  - **Supported**: `AGENTS.md` instructions, `.agents/skills/` discovery, `.codex/config.toml` non-destructive merge, `python3 -m aea` CLI and `python3 -m aea mcp` stdio MCP tools, and distinct review handoff via `aea review-packet <run_id>`.
  - **Fallback / Not Native**: Codex does not support native Claude-style `.claude/agents/` subagent definitions or `PreToolUse` hooks; agent role prompts are inlined under `## Agent Roles` in `AGENTS.md` and enforcement relies on `aea submit` / `aea gate` CLI/MCP checks.
- **Approval & Gate Boundaries**: Verified `aea_approve` MCP rejection, `security` gate failure on hardcoded secrets, and isolated git worktree workflow completion.
