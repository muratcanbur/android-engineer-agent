# Kotlin & Jetpack Compose Standards

- **Clean Architecture & UDF**: Keep UI (Composables) decoupled from data sources. Use Unidirectional Data Flow (`StateFlow` of immutable UI state up, events down) with ViewModels/state holders.
- **Jetpack Compose**: Hoist state, prefer immutable/stable state models, collect flows lifecycle-safely (`collectAsStateWithLifecycle`), and provide `@Preview` and accessibility semantics (`contentDescription`, min touch targets).
- **Coroutines & Flow**: Use structured concurrency (`viewModelScope`, injected `CoroutineDispatcher`s). Never use `GlobalScope` or swallow `CancellationException`.
- **Kotlin safety**: Prefer `sealed interface`/`sealed class` for states, `Result`/typed errors over uncaught exceptions, and avoid `!!` in production code.
