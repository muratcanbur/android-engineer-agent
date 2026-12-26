# Runtime Compatibility Matrix & Adapter Lifecycle (`AEA-04-04`)

## Supported Runtimes & Parity Matrix

| Capability | Claude Code (`2.1.x`) | Codex (`0.180.x`) | Antigravity |
| :--- | :--- | :--- | :--- |
| Canonical skills (`suite/skills/`) | `.claude/skills/` | `.agents/skills/` | `.agents/skills/` |
| Workflows (`suite/workflows/`) | `.claude/commands/` | `.codex/workflows/` | `.agents/workflows/` |
| Role / subagent definitions | `.claude/agents/*.md` (native) | Inlined in `AGENTS.md` | `agents/*.md` + `invoke_subagent` |
| Project instructions | `CLAUDE.md` | `AGENTS.md` | `GEMINI.md` |
| Pre-edit authority hook | `.claude/settings.json` (`PreToolUse`) | Not native (CLI/MCP enforced) | Not native (CLI/MCP enforced) |
| Stdio MCP server | `.mcp.json` (`python3 -m aea mcp`) | `config.toml` / CLI | MCP config (`python3 -m aea mcp`) |
| Human approval boundary | TTY-only `aea approve` | TTY-only `aea approve` | TTY-only `aea approve` |

## Install, Upgrade, and Uninstall Lifecycle

- **Install**: `python3 -m aea install --target <antigravity|claude|codex|all> --scope <project|global> --on-conflict merge`
- **Conflicts**: A file that AEA did not write, or that you changed since, is never silently replaced. `merge` keeps it and lists it under `skipped`; `overwrite` copies it to `.aea/backups/` first; `fail` installs nothing.
- **Upgrade**: Re-running `install --on-conflict merge` updates untouched AEA files and the AEA sections in `CLAUDE.md`, `AGENTS.md`, `GEMINI.md` and `.claude/settings.json`.
- **Uninstall**: `python3 -m aea uninstall --scope <project|global>` removes AEA's files, sections and Claude hook, restores files that `overwrite` backed up, and keeps files you changed.
- **MCP Registration**: Register `{"command": "python3", "args": ["-m", "aea", "mcp"]}` in your runtime's MCP config.
