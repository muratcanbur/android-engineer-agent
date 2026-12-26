# Android Engineer Agent — Evaluation Harness

Deterministic benchmark suite for evaluating `aea` across **Antigravity**, **Claude Code**, and **Codex**.

To find out whether the skills help an agent, use [the skills evaluation](skills_ab/README.md). The five
tasks below test `aea` runs. They mostly state the solution in the prompt, so they are too easy for
that question.

## Structure

- `fixtures/sample-app/`: Fast 2-module Kotlin + Jetpack Compose + Clean Architecture fixture (`:app` + `:core:data`).
- `tasks/`: 5 benchmark task definitions (`01-trivial-bugfix` through `05-greeting-history`) with non-leaky hidden regression patches (`*.patch`).
- `setup.py`: Clones `fixtures/sample-app/` into an isolated temp git repo and installs `aea` for a target platform.
- `grade.py`: Platform-agnostic deterministic grader that scores `state.json`, `gate_history`, `review_verdict`, diff size, and hidden grader tests (missing hidden checks or `./gradlew` fail closed when `--run-gradle-grader` or `require_hidden_checks=True` is active).
- `ab_runner.py` & `analyze.py`: Paired baseline vs. AEA evaluation reporting correctness, cost, execution time, token usage, and security outcomes separately (`GO` requires AEA pass rate `>=` baseline pass rate, no regression/security degradation, and zero blocked runs). Live paid model inference is disabled unless `allow_paid_api=True` and an explicit authorized driver are provided.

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
