# Allowed Workflow Transitions

## Normal Forward Progression
- **Trivial**: `understand` → `implement` → `verify` → `review` → `deliver` (via `deliver_run`)
- **Standard / Complex**: `understand` → `explore` → `spec` → `design` → `implement` → `verify` → `review` → `deliver` (via `deliver_run`)

## Required Artifacts
- **Standard / Complex**: `explore.md`, `spec.md` (with `AC-<n>`), `design.md`, and `review.md` (with verdict).
- **Trivial**: `explore`/`spec`/`design` explicitly exempted; `review.md` (with verdict) is always required.

## Rework & Escalation Transitions
- `review` (`request_changes`) → `implement` (invalidates `verify` and `review` completion).
- `escalate_run` (`trivial` → `standard` → `complex`): if past `design`, returns to `explore` so planning artifacts are produced.
- `deliver` cannot be submitted via `submit_stage`; only `deliver_run()` finalizes delivery.
