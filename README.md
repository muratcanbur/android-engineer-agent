# Android Engineer Agent (`aea`)

A CLI-independent, multi-platform Android engineering agent suite supporting **Antigravity**, **Claude Code**, and **Codex**, backed by a Python orchestration and automated verification gates engine.

## Features

- **Multi-Platform Canonical Suite (`suite/`)**:
  - **13 Android Skills**: `android-engineer`, `android-architecture`, `kotlin`, `jetpack-compose`, `kotlin-coroutines-flow`, `android-testing`, `android-sdk-lifecycle`, `android-security`, `android-performance`, `gradle-build`, `android-debugging`, `android-code-review`, `android-codebase-onboarding`.
  - **5 Specialized Subagents**: `aea-explorer`, `aea-architect`, `aea-implementer`, `aea-verifier`, `aea-reviewer`.
  - **5 Spec-Driven Workflows**: `feature-end-to-end`, `bug-fix`, `refactor`, `code-review`, `security-audit`.
  - **Guardrails & Authority Policy**: `authority.yaml` (`allowed`, `approval_required`, `forbidden`) + core engineering rules.
- **Automated Verification Gates (`src/aea/gates/`)**:
  - `authority`: diff-audits changed files against `authority.yaml`.
  - `security`: scans added lines for hardcoded secrets, unguarded `android:exported="true"`, WebView JS risks, and sensitive logging.
  - `conventions`: discovers `AGENTS.md`/`CLAUDE.md`/`GEMINI.md`/`detekt.yml` and blocks check-weakening (`@Ignore`, `@SuppressLint`).
  - `gradle`: runs `./gradlew assembleDebug testDebugUnitTest lintDebug` (plus `connectedDebugAndroidTest` when `--with-device` or an `adb` device is attached).
  - `spec`: verifies every `AC-*` in `spec.md` has recorded evidence in `verify.json`.
- **Dual Control Plane**:
  - Standard Python commands (`python3 -m aea ...`) via any agent's native shell tool.
  - Optional zero-dependency stdio MCP server (`python3 -m aea mcp`).

## Quick Start

```bash
# 1. Install into a target Android project (Antigravity + Claude Code + Codex)
python3 -m aea install --target all --scope project --project-dir /path/to/android-app

# 2. Or install globally for your user profile
python3 -m aea install --target all --scope global

# 3. Export bundles for inspection
python3 -m aea export --target all --output ./dist
```

## Development & Tests

```bash
uv sync --dev
uv run ruff check src tests
uv run pytest -v
```
