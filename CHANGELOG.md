# Changelog

All notable changes to `android-engineer-agent` (`aea`) will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Skills evaluation**: `python -m evals.skills_ab` compares an agent with and without the skills on eight Android tasks with hidden tests. It spends money only with `--budget-usd`.
- **`aea verify`**: Checks the current changes without a run and builds, tests and lints only the affected modules. Also available as the MCP tool `aea_verify`.
- **Project settings**: `.aea/config.toml` sets the Gradle folder, preferred variants, extra tasks and a timeout.
- **Security gate**: Warns about unencrypted traffic in XML and `http://` addresses in build files.
- **Conventions gate**: Entries added to a lint or detekt baseline need approval.
- **Plugins**: The skills can be installed as a Claude Code or Codex plugin, without Python.
- **Installer**: `aea install --skills-only` installs the skills without agents, hooks, rules or policy files.
- **Skill checks**: Tests reject skills that name unknown tools, commands, skills or files, or that need `aea`.

### Changed
- **Skills**: All skills work without `aea`, using `./gradlew`, `git` and `adb`. `android-engineer` is now a short guide with feature, bug-fix, refactor and `aea` run references.
- **Rules**: Only the core guardrails are always loaded; the Kotlin, Compose and testing rules live in their skills. Codex's `AGENTS.md` links to the roles instead of including them.
- **Slash commands**: The separate workflow files (such as `/feature-end-to-end`) are gone; use the `android-engineer`, `android-code-review` and `android-security` skills. Upgrading removes the old files unless you edited them.
- **Gradle gate**: All planned tasks run in one Gradle call instead of one call each.
- **Gradle gate**: The result is `incomplete` instead of `blocked` when affected modules cannot be identified. It names them and says why the live Gradle query failed. Unaffected modules no longer matter.

### Removed
- `run_project_scanners` and `run_instrumented_verification`, which nothing used. Their checks are now part of the gates.

### Fixed
- **Benchmark**: The hidden test of task `04-security-check` could not be applied, and its prompt did not name the method that the test calls.
- **Device tests**: `--with-device` was ignored for projects with a settings file, so the gate could pass without running them. They now run, or the result is `incomplete`. Device tests no longer start just because a device is connected.
- **Approvals**: A suppression approved for `implement` no longer fails again in `verify`.
- **Change impact**: Text files inside `src/` and `CMakeLists.txt` no longer count as documentation, and shared Gradle scripts affect every module.
- **Gradle gate**: A module without tests no longer fails. It is listed under `untested_modules`, unless `src/test` does contain tests that Gradle did not run.
- **Gradle gate**: Repeating a check no longer fails with stale reports when Gradle confirms that they are up to date.
- **Module discovery**: The live query works when the project uses Gradle's configuration cache or on-demand configuration, and reads the variants that really exist.
- **Module discovery**: Benchmark modules (`com.android.test`) are compiled instead of blocking the plan. Static discovery reports modules it cannot identify when `settings.gradle` computes them.
- **Branch history**: Forbidden files (such as keystores) and secrets committed and later removed on the run branch now block the run; previously a removed keystore was still delivered in the history.
- **Policy files**: A `.aea/` file committed on the run branch is now reported and checked instead of being delivered unseen.
- **Snapshots**: Capturing changes no longer fails when `.aea` is listed in `.gitignore`. `.gitattributes`, git config, and unusual line separators can no longer hide content from the reviewer or the security scan.
- **Standalone gates**: `aea gate` uses the same snapshot as runs, sees files hidden with git index flags, and reports `unavailable` when it cannot read the git state.
- **Claude Code hook**: Allowed edits are left to Claude Code's own permission prompt instead of being approved, and a project file named `aea.py` can no longer replace the hook. Re-run `aea install` to update an installed hook.
- **Installer**: `--on-conflict overwrite` backs up user files to `.aea/backups/` and uninstall restores them; uninstall also removes AEA's hook from merged Claude settings and never touches files outside the project.

## [0.1.0] - 2026-12-26

### Added
- **Foundation & Governance**: Canonical change snapshots, default-deny authority policy, trusted TTY-only approval binding, fail-closed worktrees, atomic state locks, and unified CLI/MCP contracts.
- **Android Project Intelligence (`aea.intelligence`)**: Deterministic project profiling, static module/variant/convention-plugin graph discovery, run-scoped change impact analysis, layered convention discovery, and read-only code discovery tools.
- **Verification Engine (`aea.verification`)**: Risk- and variant-aware Gradle planning, structured build/JUnit/Lint evidence collection with secret redaction, project-aware security/manifest/convention scanners, bounded device/emulator verification, and strict AC-to-evidence validation.
- **Runtime Integration**: Validated adapters and parity matrix for Claude Code, Codex, and Antigravity with deterministic exports and non-destructive merge/upgrade/uninstall.
- **Evaluation & Release**: 20-task reference benchmark contract, paired A/B runner with cost caps, thresholded analyzer, and reproducible wheel/bundle release automation.
