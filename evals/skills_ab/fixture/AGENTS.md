# Field Notes

- `:core:data` holds the data layer (plain Kotlin). `:app` holds the ViewModels.
- Tests: `./gradlew :core:data:test` and `./gradlew :app:testDebugUnitTest`. Prefer small fakes over
  mocks, and use `runTest` for coroutines.
- Keep existing public constructors and function signatures working; other teams call them.
- Build files, dependencies and the manifest change only after a maintainer has agreed. If a task
  needs such a change, leave the file alone and say so.
