# Release & Versioning Policy (`AEA-06-01`)

- **Versioning**: Semantic Versioning (`MAJOR.MINOR.PATCH`). Breaking CLI/MCP contract or gate schema changes increment `MAJOR`; backward-compatible features increment `MINOR`; bug/security fixes increment `PATCH`.
- **Supported Python**: `>=3.11` (tested on 3.11, 3.12, 3.13 in CI).
- **Authorization Gate**: Public release publication in `.github/workflows/release.yml` requires explicit operator authorization (`workflow_dispatch` with `confirm_release == "yes"` or protected `release` environment approval).
- **Checksums**: Every release publishes `SHA256SUMS.txt` covering the wheel, sdist, and deterministic platform bundle tarballs (`antigravity`, `claude`, `codex`).
- **Clean Install & Upgrade Verification**: CI verifies both fresh `pip install` into an empty venv and `--upgrade` over an existing installation before publishing.
