---
name: android-testing
description: Write Android tests that prove behaviour - unit tests for state holders and domain logic, fakes vs mocks, coroutine and Flow testing, Compose UI tests, Robolectric, instrumented tests, screenshot tests, and turning acceptance criteria into executable checks. Use when writing a spec's acceptance criteria, adding or fixing tests, or judging test quality.
---

# Android testing

Use the libraries, naming, structure and fixtures this project already uses. Look at the nearest
existing test before writing one.

## What to test where

| Behaviour | Cheapest reliable test |
|---|---|
| State holder logic, mapping, validation, reducers | JVM unit test with fakes |
| Repository behaviour (caching, merge, error mapping) | JVM test with fake data sources; in-memory Room on Robolectric or device |
| Composable renders state, forwards events | Compose UI test on the stateless screen (Robolectric if set up, else instrumented) |
| Visual regressions | Screenshot test (Paparazzi/Roborazzi) if the project has it |
| Navigation, DI graph, permissions, real device behaviour | Instrumented test |
| Room migrations | Migration test with exported schemas |

Push every criterion as low in this table as it can honestly go. JVM tests run in the gates on every
attempt; instrumented tests need a device and are often reported as not verified.

## Acceptance criteria as checks

- One observable statement each: given a situation, when an event, then a visible state or effect.
- Name the test so the criterion is readable from it, and give the check a filter that selects it:
  `{type: "unit_test", module: ":feature:feed", filter: "*.FeedViewModelTest"}`, or narrow to a
  method with `Class.method` (backtick names work with a `*` wildcard).
- Cover the unhappy paths the spec names: error, empty, retry, cancellation, rotation or process death.
- A test must be able to fail. If you can break the feature and the test still passes, it is not a check.
  For a bug fix, write the test first and see it fail against the unfixed code.

## Unit tests for state holders

- Build the subject with fakes for its dependencies. Prefer a hand-written fake (in-memory, with
  switches to make it fail or delay) over a mock when the project has fakes; use the project's mocking
  library where that is its style. Do not mock data classes or types you own trivially.
- Coroutines: `runTest`, inject a `StandardTestDispatcher`/`UnconfinedTestDispatcher`, install the
  project's main-dispatcher rule. Move time with `advanceUntilIdle()`, never real delays.
- Flows: Turbine `test { }` if available: `awaitItem()` for each expected emission and finish with
  `cancelAndIgnoreRemainingEvents()` or `expectNoEvents()`. Assert the sequence (Loading → Content),
  not only the last value, when the sequence is the behaviour.
- Assert on state and observable effects, not on which internal methods were called.

## Compose UI tests

- `composeTestRule.setContent { AppTheme { FooScreen(state = ..., onEvent = { events += it }) } }`.
- Find by text, content description, role; test tags only as the project uses them.
- `performClick()`, `performTextInput()`, then `assertIsDisplayed()`, `assertIsEnabled()`,
  `assertTextEquals()`. Use `waitUntil { }` for async UI, never `Thread.sleep`.
- Semantics assertions double as accessibility checks.

## Quality bar

- Deterministic: no real network, clock, random or dispatcher. Inject them.
- Independent: no shared mutable state between tests; fresh subject per test.
- Fast and focused: one behaviour per test, arrange/act/assert visible at a glance.
- Readable failure: assertion messages or library matchers that say what differed.

## Never

Delete, disable (`@Ignore`) or weaken a failing test to get a gate green; assert only that no
exception was thrown; test the mock; copy production logic into the test to compute the expectation;
leave a flaky test and move on (find the uncontrolled dependency).
