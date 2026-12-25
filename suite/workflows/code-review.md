# Independent Code Review Workflow

1. Load `android-code-review` and project convention files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `detekt.yml`).
2. If reviewing an `aea` run, fetch `python3 -m aea review-packet <run_id>`. Otherwise inspect `git diff`.
3. Check correctness, Clean Architecture boundaries, lifecycle/coroutine safety, Compose stability, test quality, and security.
4. Report findings grouped by severity (`blocker`, `major`, `minor`, `nit`) with exact file/line references. Do not edit files during review.
