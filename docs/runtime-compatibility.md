# Runtime Compatibility Matrix & Adapter Lifecycle (`AEA-04-04`)

## Supported Runtimes & Parity Matrix

| Capability | Claude Code (`2.1.x`) | Codex (`0.180.x`) | Antigravity |
| :--- | :--- | :--- | :--- |
| Canonical skills (`suite/skills/`) | `.claude/skills/` | `.agents/skills/` | `.agents/skills/` |
| Skills without `aea` | Plugin or `install --skills-only` | Plugin or `install --skills-only` | `install --skills-only` |
| Role / subagent definitions | `.claude/agents/*.md` (native) | `.codex/aea-roles/*.md`, listed in `AGENTS.md` | `agents/*.md` + `invoke_subagent` |
| Project instructions | `CLAUDE.md` | `AGENTS.md` (natively discovered at repo root) | `GEMINI.md` |
| Pre-edit authority hook | `.claude/settings.json` (`PreToolUse`) | Not native (CLI/MCP enforced) | Not native (CLI/MCP enforced) |
| Stdio MCP server | `.mcp.json` (`python3 -m aea mcp`) | `config.toml` / CLI | MCP config (`python3 -m aea mcp`) |
| Human approval boundary | TTY-only `aea approve` | TTY-only `aea approve` | TTY-only `aea approve` |

## Install, Upgrade, and Uninstall Lifecycle

- **Install**: `python3 -m aea install --target <antigravity|claude|codex|all> --scope <project|global> --on-conflict merge` (preflights symlinks/outside-root escapes and rolls back partial writes on error)
- **Skills only**: Add `--skills-only` to install just the skills, without agents, hooks, rules or policy files. It does not remove a previous full install.
- **Upgrade**: Re-running `install --on-conflict merge` updates unmodified AEA-managed files while preserving pre-existing unmanaged files, user-edited managed files, and user-authored sections in `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `.claude/settings.json`, and `.codex/config.toml`. Unmodified files that AEA no longer ships are removed and listed under `retired`.
- **Uninstall**: `python3 -m aea uninstall --scope <project|global>` removes only AEA-managed files recorded in the install manifest, removes AEA's hook and sections from merged files, and never touches paths outside the install root.
- **Overwrite**: `--on-conflict overwrite` copies each user file it replaces to `.aea/backups/<timestamp>/`; uninstall restores it unless the installed file was edited since.
- **MCP Registration**: Register `{"command": "python3", "args": ["-m", "aea", "mcp"]}` in your runtime's MCP config.
- **Claude Code `PreToolUse` Hook**: `.claude/settings.json` invokes `<installed-python> -m aea hook pre-tool-use` for `Edit|Write|MultiEdit|NotebookEdit`, parsing stdin JSON and failing closed (exit code `2` + `hookSpecificOutput.permissionDecision = "deny"`) on malformed input, outside-repo targets, forbidden paths, or unapproved protected paths. Note: this hook is a runtime-level guardrail on file-editing tools and does not intercept arbitrary shell commands (`Bash`); `aea gate authority` and immutable Git delivery remain the authoritative post-edit enforcement boundary.
