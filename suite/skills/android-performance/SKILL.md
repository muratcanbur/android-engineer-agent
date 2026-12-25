---
name: android-performance
description: Find and fix Android performance problems - startup time, jank and recomposition, main-thread work, memory leaks, list performance, APK size, baseline profiles. Use when the task is a performance issue, when adding work to startup or hot paths, or when reviewing code that runs per frame or per list item.
---

# Performance

Measure, change one thing, measure again. A performance claim without a before/after number is a
guess; report it as such in `not_verified` if you could not measure.

## Where time goes

- **Startup**: work in `Application.onCreate`, eager singletons and initialisers, synchronous disk or
  network on the main thread, heavy first-frame composition. Defer, lazy-init, or move off main.
- **Frames** (16 ms at 60 Hz, 8 ms at 120 Hz): recomposition of large scopes, allocation in draw or
  layout, non-lazy long lists, image decoding on main, deep nested layouts.
- **Main thread**: any I/O, JSON parsing of large payloads, database access, `SharedPreferences`
  commit, bitmap work. Move behind a main-safe suspend function.
- **Memory**: leaked activities/fragments (held by singletons, listeners, coroutines, handlers),
  unbounded caches, full-size bitmaps.

## Compose

- Stable `key` and `contentType` in lazy lists; no heavy work in item composition; do not create
  lambdas or objects per item that could be remembered.
- Defer state reads to layout or draw for animated/scrolling values (`Modifier.offset { }`,
  `graphicsLayer { }`), so composition is skipped.
- `derivedStateOf` for thresholds from fast-changing state (scroll position → boolean).
- Keep parameters stable so skipping works; avoid passing whole state objects deep into the tree.
- `remember` expensive computations with the right keys; move anything non-trivial to the state holder.
- Verify with Layout Inspector recomposition counts or compiler metrics/reports if the project
  enables them. Do not sprinkle `remember` and `@Stable` on speculation.

## Coroutines and data

- `flowOn(io)` at the source; `distinctUntilChanged`, `debounce`, `conflate`, `flatMapLatest` to
  avoid redundant work; `WhileSubscribed` so upstream stops when nobody observes.
- Database: query only needed columns, index what you filter or join on, page large lists (Paging),
  batch writes in a transaction, observe with Flow instead of polling.
- Network: cache, paginate, avoid chatty sequential calls that could be parallel.
- Images: use the project's loader with proper size, placeholders and caching; never decode at full
  resolution for a thumbnail.

## Tools

- Macrobenchmark and Baseline Profiles if the project has the modules: startup and scroll metrics,
  and regenerate the profile when hot paths change. These run on a device.
- `device_logcat` for `Choreographer` skipped frames, StrictMode violations, GC pressure.
- `adb shell am start -W` total time for a rough startup number (use the same build type each time;
  debug builds are much slower than release and are not representative).
- LeakCanary in debug builds reports leaks in logcat if the project includes it.
- APK size: R8 enabled for release, resource shrinking, no large unoptimised assets; inspect with the
  project's size tooling. R8 rule changes need approval.

## Review heuristics

Per-frame or per-item code gets scrutiny; one-off code does not. Flag: I/O without a dispatcher
switch, a new eager singleton, work added to `Application.onCreate`, `collect` without lifecycle,
a list without keys, an image without size constraints, a growing in-memory collection with no bound.
Do not trade readability for unmeasured micro-optimisations.
