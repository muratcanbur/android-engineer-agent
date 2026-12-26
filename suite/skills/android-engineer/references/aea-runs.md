# Isolated runs with `aea`

Use this only when `aea` is installed. It keeps the work in its own git worktree, records each stage
and decides from evidence whether a stage passes. The same operations exist as `aea_*` MCP tools.

## Run

1. Start, then work only inside the returned `worktree_path`:
   ```bash
   python3 -m aea start "<task>" --size standard
   ```
   Use `--size trivial` for a small single-file fix and `--size complex` for multi-module work.
2. Submit each stage. If a gate fails, fix the cause and submit again:
   ```bash
   python3 -m aea submit <run_id> --stage <stage> --artifact <path>
   ```
3. Finish. This commits on the run branch and writes `report.md`; it does not push or merge:
   ```bash
   python3 -m aea deliver <run_id>
   ```

## Stages

- **Trivial**: `understand` → `implement` → `verify` → `review` → deliver
- **Standard and complex**: `understand` → `explore` → `spec` → `design` → `implement` → `verify` →
  `review` → deliver

| Stage | Artifact | Role, if your tool has subagents |
|---|---|---|
| `explore` | `explore.md`: modules, architecture, conventions, relevant code | `aea-explorer` |
| `spec` | `spec.md`: scope and numbered criteria (`AC-1`, ...) | `aea-architect` |
| `design` | `design.md`: layers, state, files, files that need approval | `aea-architect` |
| `implement` | code and tests in the worktree | `aea-implementer` |
| `verify` | `verify.json`: evidence for every criterion | `aea-verifier` |
| `review` | `review.md` and a verdict; always required | `aea-reviewer` |

- `python3 -m aea gate run --all` runs all gates: `authority`, `security`, `conventions`, `gradle`
  and `spec`. Add `--with-device` for instrumented tests.
- Every `AC-*` in `spec.md` needs a test or command result in `verify.json`.
- Give the reviewer only the `run_id`. `python3 -m aea review-packet <run_id>` prints what they need.
  Submit the result with `--verdict approve` or `--verdict request_changes`.
- `request_changes` goes back to `implement`; `verify` and `review` must then be repeated.

## Approvals

If a gate reports `approval_required`, stop and tell the user which files and why. The human operator
approves them in their own interactive terminal; agents cannot approve:

```bash
python3 -m aea approve <run_id> --paths <path>
```
