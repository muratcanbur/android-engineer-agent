# Android Engineer Agent (`aea`)

[![CI](https://github.com/muratcanbur/android-engineer-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/muratcanbur/android-engineer-agent/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Android engineering skills for **Claude Code**, **Codex**, and **Antigravity** that work on their own, plus an optional command line tool, `aea`, that adds deterministic project intelligence, isolated git worktree workflows, and fail-closed verification gates.

## Why `aea`?

Autonomous coding agents often explore Android repos ad hoc, run hard-coded Gradle tasks, weaken checks (`@Ignore`, `@SuppressLint`), or self-approve sensitive changes. `aea` enforces a structured, auditable engineering lifecycle across runtimes:

```text
understand ─▶ explore ─▶ spec ─▶ design ─▶ implement ─▶ verify ─▶ review ─▶ deliver
                                              │           │         │
                                              ▼           ▼         ▼
                                       authority/sec   gradle/   independent
                                        & conventions  scanners  review packet
```

## Features

- **Canonical Multi-Platform Suite (`suite/`)**:
  - **13 Android Skills** (need only `./gradlew`, `git` and `adb`): `android-engineer`, `android-architecture`, `kotlin`, `jetpack-compose`, `kotlin-coroutines-flow`, `android-testing`, `android-sdk-lifecycle`, `android-security`, `android-performance`, `gradle-build`, `android-debugging`, `android-code-review`, `android-codebase-onboarding`.
  - **5 Specialized Roles**: `aea-explorer`, `aea-architect`, `aea-implementer`, `aea-verifier`, `aea-reviewer`.
  - **Guides & Guardrails**: feature, bug-fix, refactor and `aea` run guides inside the `android-engineer` skill, a short always-loaded guardrail file, and default-deny `authority.yaml`.
- **Android Project Intelligence (`src/aea/intelligence/`)**:
  - Read-only project profiling (`profile`), static Gradle module/flavor/variant graph (`modules`), layered convention discovery (`conventions`), run-scoped change impact analysis (`impact`), and symbol/reference/outline search (`code`).
- **Verification Engine (`src/aea/verification/` & `src/aea/gates/`)**:
  - Dynamic variant- and module-aware Gradle verification plans, structured JUnit/Lint evidence with secret redaction and stale-report detection, secret, manifest and dependency checks, device tests on a chosen `adb` device or emulator (`--with-device`), and strict AC-to-evidence validation.
- **Dual Control Plane & Safe Lifecycle**:
  - Identical contracts via CLI (`python3 -m aea ...`) and zero-dependency stdio MCP (`python3 -m aea mcp`).
  - Non-destructive `--on-conflict merge` installer and manifest-tracked `uninstall`.

## Skills Only

No Python needed. In Claude Code:

```text
/plugin marketplace add muratcanbur/android-engineer-agent
/plugin install android-engineer@android-engineer-agent
```

With Codex:

```bash
codex plugin marketplace add muratcanbur/android-engineer-agent
codex plugin add android-engineer@android-engineer-agent
```

For Antigravity, or to commit the skills to a project, use `aea install --skills-only` or copy the folders from `suite/skills/`. Use either the plugin or `aea install` in a project, not both; otherwise each skill appears twice.

## Prerequisites (for `aea`)

- **Python** `>= 3.11` (and [`uv`](https://docs.astral.sh/uv/) or `pip`)
- **Git** (for isolated run worktrees and canonical diff snapshots)
- **Optional**: Android project with `./gradlew` and Android SDK (`adb`) for live Gradle/device verification

## Quick Start

### 1. Install `aea`

```bash
git clone https://github.com/muratcanbur/android-engineer-agent.git
cd android-engineer-agent
uv sync --extra dev
```

### 2. Install the Suite into an Android Project

```bash
# Install for Antigravity, Claude Code, and Codex without overwriting existing configs
uv run aea install --target all --scope project --project-dir /path/to/android-app --on-conflict merge
```

### 3. Check Your Changes

```bash
uv run aea --repo /path/to/android-app verify
```

`verify` compares your branch, including uncommitted work, with the default branch. It looks for secrets, protected files and weakened checks, then builds, tests and lints only the changed modules and those that depend on them. See the [operational guide](docs/operational-guide.md#check-the-current-changes) for options, exit codes and `.aea/config.toml`.

### 4. Inspect a Project & Run a Spec-Driven Task

```bash
# Read-only project intelligence
uv run aea --repo /path/to/android-app profile
uv run aea --repo /path/to/android-app modules
uv run aea --repo /path/to/android-app conventions

# Start an isolated worktree run
uv run aea --repo /path/to/android-app start "Trim whitespace in greeting repository" --size trivial
```

For stdio MCP integration in your runtime, register:

```json
{
  "command": "python3",
  "args": ["-m", "aea", "mcp"]
}
```

## Documentation

- [Operational Guide & CLI/MCP Reference](docs/operational-guide.md) — Quickstart, trust model, approval boundaries, evidence statuses, and rollback.
- [Runtime Compatibility Matrix](docs/runtime-compatibility.md) — Parity across Claude Code, Codex, and Antigravity, plus install/upgrade/uninstall lifecycle.
- [Evaluation Harness](evals/README.md) & [Benchmark Scoring](evals/benchmark/SCORING.md) — 5-task Android benchmark suite with hidden checks and paired A/B runner.
- [Skills Evaluation](evals/skills_ab/README.md) — Compares an agent with and without the skills.
- [Changelog](CHANGELOG.md) — Release history.

## Verification & Readiness Status

- **Runtimes**: Claude Code (`2.1.358` settings/hook/MCP), Codex (`0.180.0` startup/config/`doctor`), and Antigravity (adapter/layout/MCP) verified in disposable workspaces without paid model inference; live end-to-end LLM sessions remain `NOT VERIFIED`.
- **Android Builds**: Verified with real Gradle 9.6.1 + JDK 25.0.3 (`evals/fixtures/sample-app` `:core:data:test` and multi-module JUnit 5); connected Android emulator/device `adb` execution and offline `nowinandroid` heavyweight cloning remain `NOT VERIFIED`.
- **Benchmarks**: 5-task suite with hidden regression checks and paired A/B analyzer; live paid paired model runs have not been executed.

## Development & Testing

```bash
uv sync --extra dev
uv run ruff check src tests evals
uv run pytest -v
```

## Contributing

Contributions are welcome!

1. Fork the repository and create a feature branch from `main`.
2. Make focused changes with tests covering positive and negative cases.
3. Ensure `uv run ruff check src tests evals` and `uv run pytest -v` pass before opening a Pull Request.

## License

Released under the [MIT License](LICENSE).
