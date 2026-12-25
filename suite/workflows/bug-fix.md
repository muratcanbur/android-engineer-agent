# Bug Fix Workflow

1. **Start Run**: `python3 -m aea start "<bug description>" --size trivial` (or `standard` if multi-module).
2. **Understand & Reproduce**: Identify root cause using `android-debugging` and write a failing regression test first. Submit `understand`.
3. **Implement**: Fix the root cause with minimal diff and verify the regression test passes. Submit `implement`.
4. **Verify**: Run all automated gates (`authority`, `security`, `conventions`, `gradle`, `spec`). Submit `verify`.
5. **Review**: Hand off `run_id` to `aea-reviewer`. Submit `review`.
6. **Deliver**: Commit on the run branch and generate `report.md` via `python3 -m aea deliver <run_id>`.
