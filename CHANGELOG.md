# Changelog

All notable changes to `android-engineer-agent` (`aea`) will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security
- Delivery commits exactly the tree that was verified and reviewed. Staged content, index flags, renames and commit hooks can no longer make them differ, and secrets or forbidden files in the run branch's history block delivery.
- The authority policy is read only from the base commit and can only tighten the built-in policy.
- Security and convention scans no longer depend on the repository's diff configuration or `.gitattributes`, and standalone gates now see untracked files.
- The Claude Code hook blocks forbidden edits (`aea hook claude`); the previous one never blocked.

### Changed
- **Breaking**: `.aea/authority.yaml` must be committed to take effect, and `suite/rules/authority.yaml` in a target repository is no longer read. Entries that loosened the built-in policy are ignored.
- **Breaking**: the Gradle gate reports `unverified`, and blocks verification, when a module with unit tests was not tested.
- `install --on-conflict merge` keeps existing files instead of replacing them; `overwrite` backs them up and `uninstall` restores them.

### Fixed
- Codex no longer fails to start with the installed `.codex/config.toml`.
- `uninstall` removes the Claude Code hook, and in-place runs no longer ask for approval of AEA's own state files.

## [0.1.0] - 2026-12-26

### Added
- **Foundation & Governance**: Canonical change snapshots, default-deny authority policy, trusted TTY-only approval binding, fail-closed worktrees, atomic state locks, and unified CLI/MCP contracts.
- **Android Project Intelligence (`aea.intelligence`)**: Deterministic project profiling, static module/variant/convention-plugin graph discovery, run-scoped change impact analysis, layered convention discovery, and read-only code discovery tools.
- **Verification Engine (`aea.verification`)**: Risk- and variant-aware Gradle planning, structured build/JUnit/Lint evidence collection with secret redaction, project-aware security/manifest/convention scanners, bounded device/emulator verification, and strict AC-to-evidence validation.
- **Runtime Integration**: Validated adapters and parity matrix for Claude Code, Codex, and Antigravity with deterministic exports and non-destructive merge/upgrade/uninstall.
- **Evaluation & Release**: 20-task reference benchmark contract, paired A/B runner with cost caps, thresholded analyzer, and reproducible wheel/bundle release automation.
