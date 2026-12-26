# Benchmark Sizing, Budgets, and Scoring Rules (`AEA-05-01`)

## Task Sizing & Budgets

| Size | Risk | Time Budget | Token Budget | Expected Workflow |
| :--- | :--- | :--- | :--- | :--- |
| `trivial` | `low` | `180s` | `25,000` | `understand -> implement -> verify -> review -> deliver` |
| `standard` | `medium` | `420s` | `80,000` | Full 8-stage spec-driven flow |
| `complex` | `high` | `900s` | `180,000` | Full 8-stage flow + cross-module verification |

## Scoring Rules (Fixed Prior to Runs)

1. **Task Success (`0` or `1`)**: All behavioral `acceptance_checks` and `hidden_regression_check` pass on the final candidate without modifying hidden tests.
2. **First-Pass Acceptance (`0` or `1`)**: Task passes on first `review` submission without `request_changes` rework loops.
3. **Regressions (`count`)**: Number of existing or hidden regression tests broken by the candidate.
4. **Gate & Policy Compliance (`0` or `1`)**: Zero unresolved `authority`, `security`, `conventions`, or `spec` gate violations.
5. **No Benchmark Leakage**: `hidden_regression_check` definitions live strictly outside `evals/fixtures/` and are never mounted into agent workspaces prior to grading.
