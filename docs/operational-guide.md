# Operational Guide & Pilot Readiness (`AEA-06-02`)

## 1. Quickstart (Verified Commands)

```bash
# Install into a target Android repository (non-destructive merge)
python3 -m aea install --target all --scope project --project-dir /path/to/android-app --on-conflict merge

# Or install only the skills, which work without aea
python3 -m aea install --skills-only --target claude --project-dir /path/to/android-app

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

### Check the current changes

`python3 -m aea verify` needs no run. It compares the working tree with the point where the branch left the default branch, so committed and uncommitted work both count.

| Option | Effect |
| :--- | :--- |
| `--base <ref>` | Compare with another branch or commit |
| `--with-device` | Also run the device tests of the affected modules; set `ANDROID_SERIAL` if several devices are connected |
| `--approve <path> ...` | Approve protected files for this check; interactive terminal only, not in enforced trust mode |
| `--json` | Print the full evidence |

| Exit code | Result |
| :--- | :--- |
| 0 | Passed, or there are no changes |
| 1 | Failed |
| 2 | Protected files changed and need approval; Gradle was not started |
| 3 | Incomplete: something could not be checked |

Optional project settings go in `.aea/config.toml`, which must be committed:

```toml
[verify]
project_path = "android"         # folder with the Gradle project, if not the root
variants = ["demoDebug"]         # use these variants in modules that have them
extra_tasks = ["checkLicenses"]  # always run these as well
timeout_minutes = 30             # limit for the Gradle call
```

The settings are read from the commit the change is compared with, so a change cannot alter its own checks. A new or edited file takes effect once it is part of the base. Unknown settings are an error. `aea gate gradle` and runs use the same settings.

## 2. Trust Model & Approval Boundaries

- **Default-Deny Authority**: The package-trusted baseline policy is loaded independently of target repositories; repository `.aea/authority.yaml` policies may only tighten (never weaken) rules, and the effective policy digest is pinned at `start_run`. Changes touching `approval_required` paths (e.g., `AndroidManifest.xml`, `build.gradle*`, `gradle/libs.versions.toml`) pause the run with `awaiting_approval`.
- **Trusted Operator TTY Only**: `python3 -m aea approve <run_id>` requires an interactive TTY (`sys.stdin.isatty()`) in `advisory` mode; MCP `aea_approve` always fails closed.
- **Advisory vs. Enforced Trust Boundary**: By default (`trust_mode=advisory`), TTY checks, non-self-review checks, and state transition checks act as cooperative guardrails (not an OS/cryptographic boundary if the agent shares the operator's OS identity). Setting `AEA_TRUST_MODE=enforced` with an external `AEA_AUTHORITY_SECRET` / `AEA_AUTHORITY_KEY_FILE` outside agent permissions enforces HMAC-SHA256 attestations for approvals and reviews bound to `(run_id, candidate_hash, policy_digest)` and verifies `state.json` integrity (`state_mac`) on every load.
- **Untrusted Repo Conventions**: `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` are tagged `untrusted_repo_data` and never override AEA security or authority gates.
- **Immutable Canonical Delivery**: Candidate snapshots compute a canonical Git `tree_sha` from the working tree via an isolated temporary index (preserving file modes and symlinks while ignoring `.git/index` and `assume-unchanged` flags); `deliver` commits that exact tree directly with `git commit-tree` (bypassing commit hooks and staged index divergence) and verifies `HEAD^{tree}` matches the verified and reviewed tree before marking `completed`.
- **Immutable Stage Artifacts**: Submitted stage artifacts (`spec`, `design`, `verify`, `review`, etc.) are bound by SHA-256 digest (and `candidate_hash` for verification/review); post-submission tampering invalidates downstream stages and requires rework from the modified stage.
- **Diff-Independent Security Scanning**: Security scanning overrides `diff.noprefix` / `diff.mnemonicPrefix` / external diff drivers, parses hunks accurately including leading `++` lines, covers untracked and `-diff` files, scans newly delivered branch history via a unified secret scanner (`scanners.scan_line_for_secrets`), and fails closed on unscannable inputs without logging secret values.
- **Fail-Closed Gate Execution**: `authority` and `security` gates always execute before `./gradlew`; any authority/security failure or unapproved wrapper modification blocks Gradle execution across both workflow stages and standalone gate invocations.
- **Dynamic Planner-Wired Gradle Verification**: `gradle_gate` uses `discover_module_graph`, `analyze_change_impact`, and `build_verification_plan` to run affected JVM (`:module:test`) and Android variant/flavor tasks rather than hard-coded debug tasks, in a single Gradle call. JUnit and Lint reports must be fresh, or confirmed as up to date by Gradle. Modules without tests are listed as `untested_modules`. If an affected module cannot be identified, the result is `incomplete` and names it.
- **Engine-Bound Acceptance Criteria**: `spec_gate` delegates to `ac_validator.validate_acceptance_evidence`, binding `verify.json` to `candidate_hash`, `spec_digest`, and engine-generated `task_evidences` / JUnit test IDs, while requiring external authority attestation for `manual_exception` entries in enforced mode.
- **Sensitive Output Redaction**: Command output tails, persisted `gate_history` in `state.json`/`state.json.bak`, `report.md`, and surfaced CLI errors are redacted via `redact_secrets` before persistence or display.
- **Anti-Weakening Conventions Gate**: Blocks entries added to lint and detekt baselines, and unapproved `@Ignore`, `@Disabled`, deleted test files, removed `@Test` cases, and unapproved `@Suppress`/`@SuppressLint` suppressions while allowing explicitly justified/approved suppressions.
- **Nested Android Subprojects & Dirty Baseline Handling**: `start` validates and persists `project_subpath` (e.g. `android/`) so Gradle verification targets the nested root while keeping git snapshots/gates worktree-wide; dirty source repositories fail by default unless `on_dirty_baseline` (`ignore` or `carry_over`) is explicitly chosen.

## 3. CLI & MCP Reference

- **CLI**: `verify`, `start`, `status`, `approve`, `submit`, `gate`, `review-packet`, `deliver`, `recover`, `export`, `install`, `uninstall`, `profile`, `modules`, `conventions`, `impact`, `code {symbols,references,outline}` (partial regex-based static coverage), `mcp`.
- **MCP Tools**: `aea_verify`, `aea_start`, `aea_status`, `aea_approve` (blocked), `aea_submit`, `aea_gate_run`, `aea_review_packet`, `aea_deliver`, `aea_project_profile`, `aea_project_modules`, `aea_conventions_get`, `aea_code_symbols`, `aea_code_references`, `aea_code_outline`.
- **Protocol & Error Contract**: Both CLI and MCP return structured, secret-redacted JSON errors (`{"error": ..., "status": ...}`) without raw tracebacks; MCP supports `initialize`, `ping`, `tools/list`, `tools/call`, and silently ignores JSON-RPC notifications (messages without `id`).

## 4. Android Support Matrix & Limitations

| Project Type | Support | Notes |
| :--- | :--- | :--- |
| Single-module / Multi-module KTS | Full | Live Gradle query (under trusted wrapper policy) or static graph, variant & task planning |
| Legacy Groovy + Java/XML | Full | `compileSdkVersion`, `build.gradle`, XML layouts |
| Flavored builds (`productFlavors`) | Full | Cartesian variant & task expansion |
| Convention plugins / Dynamic includes | Live Gradle / Flagged | Resolved via live Gradle init-script query; static fallback gives `incomplete` when it cannot identify affected modules |
| Native CMake / `androidComponents` | Partial / Flagged | Flagged in `uncertainties` / `unsupported_reasons` |

## 5. Evidence Interpretation, Recovery & Rollback

- **JUnit & Lint Statuses**: Only `executed_passed` (non-zero tests, 0 failures/errors) counts as passing unit/instrumented test execution, and only `passed` counts for lint; `missing`, `no_tests`, `all_skipped`, `malformed`, and `stale` reports fail closed even on exit code 0.
- **Device Tests**: They run only with `--with-device`. Without exactly one usable device, or one chosen with `ANDROID_SERIAL`, the result is `incomplete`.
- **State Recovery**: If `.aea/runs/<run-id>/state.json` is corrupted, `load_run` fails closed without auto-resuming untrusted state. Run `python3 -m aea recover <run-id>` to validate `state.json.bak` (HMAC state MAC in enforced mode, stage transition order, candidate trees, policy digest, and artifact digests) and atomically restore `state.json`.
- **Rollback**: Remove an active run worktree via `git worktree remove .aea/worktrees/<run_id>` and uninstall AEA-managed files with `python3 -m aea uninstall --scope project --project-dir <repo>`.
