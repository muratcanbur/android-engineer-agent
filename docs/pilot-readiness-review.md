# Supervised Android Pilot & Production Readiness Review (`AEA-06-03`)

**Pinned Release Version**: `0.1.0`  
**Pilot Scope**: Authorized local Android fixture projects (`sample-app`, `simple-app`, `flavored-app`, `legacy-app`); bounded low/medium-risk tasks; zero unauthorized remote pushes or paid API calls.

## Pilot Gate Scorecard

| Pilot Gate | Threshold | Observed Result | Status |
| :--- | :--- | :--- | :--- |
| Deterministic project intelligence (`profile`, `modules`, `conventions`) | 100% pass on 4 fixture tiers | 4/4 fixture tiers verified | PASS |
| Verification engine (planner, evidence, scanners, device, AC) | 0 unresolved critical bugs | All 5 verification gates tested | PASS |
| Runtime adapter parity (`claude`, `codex`, `antigravity`) | 3/3 isolated smokes pass | 3/3 isolated smokes pass | PASS |
| Security & approval boundary integrity | 0 bypasses | TTY-only `approve`, MCP blocked | PASS |
| Live paid-API & external Android repo pilot | Operator budget + repo auth | Deferred pending operator sign-off | GATED |

## Defects Found & Remediated During Implementation

1. **`kotlin.jvm` version catalog alias (`#18`)**: `discover_module_graph` initially missed `alias(libs.plugins.kotlin.jvm)` dot-separated aliases; fixed and verified in `tests/test_verification_planner.py`.
2. **Nested `productFlavors` brace parsing (`#21`)**: Non-greedy regex truncated multi-flavor blocks; replaced with balanced-brace extraction in `src/aea/intelligence/graph.py` and verified in `tests/test_module_graph.py`.

## Production Readiness Decision

- **Decision**: **GO for v0.1.0 Controlled Release** (local/offline CLI, MCP server, deterministic adapters, and verification gates).
- **Retained Limitations & Rollback**:
  - Live paid-API benchmark execution and external repository pilots require explicit operator authorization (`allow_paid_api=True` and target repo approval).
  - Rollback: `git worktree remove .aea/worktrees/<run_id>` and `python3 -m aea uninstall --scope project --project-dir <repo>`.
