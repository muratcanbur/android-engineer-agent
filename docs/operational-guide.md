# Operational Guide & Pilot Readiness (`AEA-06-02`)

## 1. Quickstart (Verified Commands)

```bash
# Install into a target Android repository (non-destructive merge)
python3 -m aea install --target all --scope project --project-dir /path/to/android-app --on-conflict merge

# Inspect project intelligence (read-only)
python3 -m aea --repo /path/to/android-app profile
python3 -m aea --repo /path/to/android-app modules
python3 -m aea --repo /path/to/android-app conventions

# Start a spec-driven run in an isolated git worktree
python3 -m aea --repo /path/to/android-app start "Fix greeting bug" --size trivial

# Submit stages and verify gates
python3 -m aea --repo /path/to/android-app submit <run_id> --stage understand --artifact understand.md
python3 -m aea --repo /path/to/android-app submit <run_id> --stage implement
python3 -m aea --repo /path/to/android-app submit <run_id> --stage verify

# Independent review & delivery
python3 -m aea --repo /path/to/android-app review-packet <run_id>
python3 -m aea --repo /path/to/android-app submit <run_id> --stage review --artifact review.md --verdict approve
python3 -m aea --repo /path/to/android-app deliver <run_id>
```

## 2. Trust Model & Approval Boundaries

- **Default-Deny Authority**: Changes touching `approval_required` paths (e.g., `AndroidManifest.xml`, `build.gradle*`, `gradle/libs.versions.toml`) pause the run with `awaiting_approval`.
- **Project policy can only tighten**: `.aea/authority.yaml` is read from the run's base commit, so commit it for it to take effect. Its `forbidden` and `approval_required` patterns are added to the built-in policy. An `allowed` list, if given, narrows what is allowed; it cannot allow anything the built-in policy does not.
- **Delivery commits the reviewed tree**: verification, review and delivery are bound to one git tree built from the worktree. Staged leftovers are ignored, a commit hook that changes content blocks delivery, and so does a commit on the run branch that contains a forbidden file or a detected secret.
- **Claude Code hook**: `aea hook claude` blocks forbidden edits and asks for approval-required ones. It covers the edit tools only, not files written by shell commands, and it blocks all edits if `aea` cannot run.
- **Trusted Operator TTY Only**: `python3 -m aea approve <run_id>` requires an interactive TTY (`sys.stdin.isatty()`). MCP `aea_approve` always fails closed.
- **Untrusted Repo Conventions**: `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` are tagged `untrusted_repo_data` and never override AEA security or authority gates.

## 3. CLI & MCP Reference

- **CLI**: `start`, `status`, `approve`, `submit`, `gate`, `review-packet`, `deliver`, `export`, `install`, `uninstall`, `profile`, `modules`, `conventions`, `impact`, `code {symbols,references,outline}`, `mcp`.
- **MCP Tools**: `aea_start`, `aea_status`, `aea_approve` (blocked), `aea_submit`, `aea_gate_run`, `aea_review_packet`, `aea_deliver`, `aea_project_profile`, `aea_project_modules`, `aea_conventions_get`, `aea_code_symbols`, `aea_code_references`, `aea_code_outline`.

## 4. Android Support Matrix & Limitations

| Project Type | Support | Notes |
| :--- | :--- | :--- |
| Single-module / Multi-module KTS | Full | Static module graph, variant & task planning |
| Legacy Groovy + Java/XML | Full | `compileSdkVersion`, `build.gradle`, XML layouts |
| Flavored builds (`productFlavors`) | Full | Cartesian variant & task expansion |
| Native CMake / `androidComponents` | Partial / Flagged | Flagged in `uncertainties` / `unsupported_reasons` |

## 5. Evidence Interpretation, Recovery & Rollback

- **JUnit Statuses**: Only `executed_passed` (non-zero tests, 0 failures/errors) counts as passing unit test execution; `no_tests`, `all_skipped`, `malformed`, and `stale` are explicitly surfaced.
- **Gradle `unverified`**: Gradle succeeded, but at least one module with unit tests had no test task run (typically a plain JVM module, whose task is `:module:test`). This blocks the verify stage; `untested_modules` names the modules.
- **Device Statuses**: Unavailable or `unauthorized` adb targets report `not_verified` (never fabricated success).
- **Rollback**: Remove an active run worktree via `git worktree remove .aea/worktrees/<run_id>` and uninstall AEA-managed files with `python3 -m aea uninstall --scope project --project-dir <repo>`.
