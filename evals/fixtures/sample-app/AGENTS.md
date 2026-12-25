# Sample App Conventions

- Architecture: Clean Architecture + Unidirectional Data Flow (`StateFlow` of immutable UI state).
- Testing: Prefer in-memory `FakeGreetingRepository` over mocks. Use `kotlinx.coroutines.test.runTest`.
- Formatting: 4-space indentation for Kotlin, max line length 100.
