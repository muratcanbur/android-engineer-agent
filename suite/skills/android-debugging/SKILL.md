---
name: android-debugging
description: Find the root cause of Android build failures, test failures, crashes, ANRs and wrong behaviour using Gradle diagnostics, logcat, stack traces, the UI tree and screenshots. Use when a build, test or lint check fails, the app crashes or misbehaves, or a fix did not work.
---

# Debugging

Rule: no fix without a cause you can state in one sentence and point to in the code. Two failed
attempts at the same failure mean you are guessing: stop editing and investigate.

## Method

1. Reproduce and capture the exact failure (first error, full trace, input that triggers it).
2. Read it literally. The first compiler error is the real one; later ones are usually fallout. In a
   stack trace, find the first frame in this project's packages, then the `Caused by:` at the bottom.
3. Form one hypothesis that explains *all* the evidence. Find the cheapest observation that would
   prove it wrong (a log line, a failing test, a symbol lookup) and make that observation.
4. Fix the cause, not the symptom. Then re-run the same reproduction, and the wider checks.
5. Ask why it was possible: missing test? Add it.

## Build failures

- Run the failing task alone: `./gradlew :module:task --stacktrace`. Compiler and lint errors give
  `file:line`; open that line.
- Unresolved reference: wrong import, missing dependency on the module, `internal`/`private`
  visibility across modules, or generated code that failed earlier (look for a KSP/kapt error above).
- KSP/kapt/Hilt errors: read the processor's message, not the downstream "cannot find symbol".
  Hilt: missing `@Inject` constructor or binding, wrong component scope, missing `@AndroidEntryPoint`.
  Room: query does not match entity columns, missing type converter, schema not exported.
- Resource errors: missing resource in one configuration, bad XML, duplicate names across modules.
- Manifest merger: conflicting attributes; the error names both sources.
- Dependency resolution: version conflict or missing repository. Changing dependencies needs approval.
- "Works in Studio, fails here": different JDK (check `./gradlew --version` / `JAVA_HOME`), stale configuration cache, or a task
  that depends on a variant you did not build.
- Do not reach for `clean`, `--no-build-cache` or cache deletion first: they hide the cause and cost minutes.

## Test failures

- Read the assertion message and the first project frame. Expected vs actual tells you whether the
  code or the test's assumption is wrong. Decide which from the spec, not from convenience.
- Coroutine tests that hang or see stale state: dispatcher not injected, `Dispatchers.Main` not
  replaced, virtual time not advanced, or a hot flow with no collector.
- Flaky = an uncontrolled dependency (time, order, threads, shared state). Find it.
- Check whether the test also failed before your change, for example in a `git worktree` of the base
  commit. If so, do not fix it unasked; mention it.

## Runtime (device tools via `adb` / `android` CLI)

- Clear logcat (`adb logcat -c`), launch the app (`adb shell am start ...`), then inspect `adb logcat` for the app's warnings, errors, and crash traces.
- Crash on start: the trace's `Caused by` is usually DI graph, missing manifest entry, theme/resource inflation, or an exception in `Application.onCreate`.
- Wrong UI: inspect the view hierarchy (`adb shell uiautomator dump` / `android layout`) to see what is on screen (text, ids, enabled/checked, bounds), and capture screenshots (`adb exec-out screencap -p`) to verify visual layout. Trace back: is the state wrong (ViewModel/data) or the rendering (composable)?
- Reproduce lifecycle bugs: rotate (`adb shell settings put system user_rotation ...`), background/foreground (`adb shell input keyevent KEYCODE_HOME`), kill the process while backgrounded and return.
- ANR/jank: main-thread I/O or lock contention. Look for StrictMode violations and long frames in the log.
- Add temporary logging if needed, with a unique tag, and remove it before submitting.

## When stuck

Write down what you know, what you assumed, and what you have not checked. Check the smallest
assumption. Compare with the nearest working feature: what does it do that yours does not? If the
design is wrong, say so and go back to the plan rather than piling on patches.
