# Testing & Automated Gate Standards

- **Fakes over mocks**: Prefer lightweight in-memory fakes for repositories/data sources over brittle mock verification.
- **Coroutines & Flow testing**: Use `kotlinx-coroutines-test` (`runTest`, `StandardTestDispatcher`) and Turbine (if present) for deterministic Flow assertions.
- **Acceptance criteria traceability**: Every `AC-*` in `spec.md` must map to at least one automated test or verification command recorded in `verify.json`.
- **Required gates before review**: `authority`, `security`, `conventions`, `gradle` (`assembleDebug`, `testDebugUnitTest`, `lintDebug`, plus `connectedDebugAndroidTest` if `--with-device` or device attached), and `spec` must pass.
