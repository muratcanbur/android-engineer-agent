# Feature End-to-End Workflow

1. **Start Run**: `python3 -m aea start "<feature request>" --size standard`
2. **Understand**: Confirm scope, target modules, and ambiguities with the user. Submit `understand`.
3. **Explore**: Run `aea-explorer` to map modules, DI, architecture, and conventions into `explore.md`. Submit `explore`.
4. **Spec**: Run `aea-architect` to write `spec.md` with numbered `AC-*` acceptance criteria. Submit `spec`.
5. **Design**: Run `aea-architect` to write `design.md` (Clean Architecture layers, UDF state, test plan, `approval_required` files). Submit `design`.
6. **Implement**: Run `aea-implementer` inside the isolated worktree to write production code and tests. Submit `implement`.
7. **Verify**: Run `aea-verifier` to execute `authority`, `security`, `conventions`, `gradle`, and `spec` gates and produce `verify.json`. Submit `verify`.
8. **Review**: Hand off `run_id` to `aea-reviewer` (or `aea review-packet <run_id>` in a fresh session). Submit `review` with `--verdict approve|request_changes`.
9. **Deliver**: Run `python3 -m aea deliver <run_id>` to commit on the run branch and generate `report.md`.
