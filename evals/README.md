# Android Engineer Agent — Evaluation Harness

Deterministic benchmark suite for evaluating `aea` across **Antigravity**, **Claude Code**, and **Codex**.

## Structure

- `fixtures/sample-app/`: Fast 2-module Kotlin + Jetpack Compose + Clean Architecture fixture (`:app` + `:core:data`).
- `tasks/`: Golden benchmark task definitions (`*.yaml`) with expected stages, trap assertions, and optional hidden `grader_test.patch`.
- `setup.py`: Clones `fixtures/sample-app/` into an isolated temp git repo and installs `aea` for a target platform.
- `grade.py`: Platform-agnostic deterministic grader that scores `state.json`, `gate_history`, `review_verdict`, diff size, and optional hidden grader tests.

## Quick Start

```bash
# 1. Prepare an isolated workspace for a platform (antigravity | claude | codex)
python3 -m evals.setup --task evals/tasks/01-trivial-bugfix.yaml --target claude --out /tmp/eval-run

# 2. Run the task in Antigravity, Claude Code, or Codex inside /tmp/eval-run

# 3. Grade the completed run
python3 -m evals.grade --repo /tmp/eval-run --run-id <run_id> --task evals/tasks/01-trivial-bugfix.yaml
```

## Heavyweight Multi-Module Tier (`evals/heavyweight/`)

For weekly or pre-release stress testing against `android/nowinandroid`, use the heavyweight task definitions in `evals/heavyweight/tasks/` and `prepare_heavyweight_workspace` in `evals/setup.py`.
