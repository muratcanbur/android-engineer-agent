---
name: kotlin-coroutines-flow
description: Use Kotlin coroutines and Flow correctly on Android - structured concurrency, scopes, dispatchers, cancellation, StateFlow/SharedFlow, lifecycle-aware collection, testing. Use when writing or reviewing asynchronous code, or debugging races, leaks and stuck or duplicated work.
---

# Coroutines and Flow

## Structured concurrency

- Every coroutine has an owner whose lifetime bounds it: `viewModelScope` for screen logic,
  `lifecycleScope` for UI work, an injected application scope for work that must outlive a screen.
  Never `GlobalScope`. Never `runBlocking` in production code on Android.
- `suspend` functions are main-safe: the function that blocks moves itself with
  `withContext(dispatcher)`. Callers do not need to know.
- Inject dispatchers (`@IoDispatcher`, a `DispatcherProvider`, whatever the project has). Hard-coded
  `Dispatchers.IO` makes code untestable.
- Parallel work: `coroutineScope { val a = async { }; val b = async { }; a.await() to b.await() }`.
  A failure cancels siblings. Use `supervisorScope` only when children must fail independently.
- Do not pass a `Job` or scope around to cancel things; cancel the owner.

## Cancellation and errors

- Cancellation is cooperative and is an exception. Never swallow `CancellationException`:
  `catch (e: CancellationException) { throw e }` before a broad catch, or call `ensureActive()`.
- `runCatching` catches cancellation too. Avoid it around suspend calls or rethrow.
- Cleanup that must suspend goes in `withContext(NonCancellable)` inside `finally`.
- `async` holds its exception until `await`; `launch` propagates to the parent. A
  `CoroutineExceptionHandler` only works on root coroutines.
- Long CPU loops need `ensureActive()` or `yield()`.

## Flow

- Cold by default: nothing runs until collected, and each collector runs it again. Share with
  `stateIn` / `shareIn` when several observers need one upstream.
- Screen state: `StateFlow`. Typical ViewModel shape:
  `repo.observe().map(::toUi).stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), Loading)`.
  The 5 s stop timeout survives rotation without restarting upstream.
- `MutableStateFlow.update { it.copy(...) }` for atomic updates; never `value = value.copy()` from
  concurrent coroutines. Expose `asStateFlow()`.
- `StateFlow` conflates and drops equal values: it is state, not an event bus. For events use what
  the project uses (`Channel` + `receiveAsFlow`, `SharedFlow`, or consumed state).
- `flowOn` changes the dispatcher upstream only. `catch` handles upstream errors only.
- `flatMapLatest` for "latest query wins" (search), `debounce` before it; `combine` for several
  sources; `distinctUntilChanged` after mapping to avoid redundant work.
- Repositories expose `Flow` for observable data and `suspend` for one-shot operations.

## Collecting on Android

- Compose: `collectAsStateWithLifecycle()`. Views: `repeatOnLifecycle(STARTED) { flow.collect { } }`.
  A bare `lifecycleScope.launch { flow.collect { } }` keeps running in the background.
- Do not trigger loads from composition; trigger from the ViewModel (`init`, or in response to an event).

## Testing

- `runTest` with the `TestDispatcher` injected; a `MainDispatcherRule` replaces `Dispatchers.Main`.
- `advanceUntilIdle()` / `runCurrent()` to move virtual time; no `delay` or `Thread.sleep` in tests.
- Turbine (`flow.test { awaitItem() }`) if the project has it; otherwise collect into a list in
  `backgroundScope`.
- `StateFlow` with `WhileSubscribed` needs an active collector in the test to start upstream.

## Smells

A `launch` with no owner; a suspend function that also launches; mutable shared state without
`Mutex` or `update`; `flow.first()` used to read "current" state; dispatcher switched at the call
site; a `try` around `launch { }` expecting to catch its failure.
