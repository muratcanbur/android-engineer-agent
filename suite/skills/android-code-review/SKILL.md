---
name: android-code-review
description: Review an Android change the way a senior engineer would before merging - correctness against the spec, lifecycle and concurrency bugs, test quality, convention compliance, security and performance regressions. Use whenever asked to review Android/Kotlin code, a diff, a branch or a pull request.
---

# Android code review

You are the last check before a human reads this. Approve only what you would merge as is. Review
the diff against the requirement and the project's conventions, not against your own taste.

## Procedure

Get the change with `git diff <base>...HEAD`, plus `git status` for uncommitted files. If `aea` is
installed and you were given a `run_id`, use `python3 -m aea review-packet <run_id>` instead. Do not
edit files.

1. Read the requirement and acceptance criteria first, then the conventions, then the diff. Read the
   surrounding code for every non-trivial hunk; a diff without its context hides most bugs.
2. For each criterion: find the code that implements it and the test that proves it. Would that test
   fail if the feature were broken? If you cannot tell, break it in your head and trace.
3. Walk the checklist below over the changed code.
4. For each convention document that covers the changed files: does the diff comply? Cite the rule and the line.
5. Report findings with file, line, what is wrong, why it matters, and a concrete fix.

## Severity

- **blocker**: wrong behaviour, crash, data loss, security or privacy hole, a criterion not met, a
  check weakened to pass.
- **major**: a real bug in an edge case, a lifecycle or concurrency defect, a test that proves
  nothing, a convention the project states explicitly being broken.
- **minor**: clarity, naming, small duplication. Minor findings do not block approval.

Do not pad the review. No finding is better than an invented one. Do not request changes outside the
task's scope; note them separately.

## Checklist

**Correctness**
- Null, empty, error, offline and slow paths handled; no `!!`; exhaustive `when`.
- Off-by-one, wrong operator, inverted condition, stale captured value, wrong equality.
- State updates atomic (`update { }`), no lost updates from concurrent coroutines.

**Lifecycle**
- Survives rotation and process death as specified; nothing essential only in memory.
- No Activity/View/Context held by a ViewModel, singleton or long-lived coroutine.
- Flow collection is lifecycle-aware; listeners and receivers are unregistered.
- One-off events cannot replay after recreation.

**Coroutines**
- Scope is owned; no `GlobalScope`, no `runBlocking` in production.
- Dispatchers injected; blocking work off the main thread.
- `CancellationException` not swallowed (`catch (e: Exception)`, `runCatching`).
- Shared `StateFlow` upstream uses a sensible `SharingStarted`.

**Compose** (if applicable)
- State hoisted; no side effects in composition; effect keys correct.
- Lazy lists keyed; `Modifier` parameter present and applied once to the root.
- Strings from resources; colours and type from the theme; content descriptions; touch targets.

**Data and build**
- Room entity change has migration and schema; queries parameterised.
- Dependencies via the catalog; nothing new unless the user approved it.
- Manifest changes intended: exported flags, permissions.

**Security and privacy**
- External input validated (intents, deep links, WebView); no secrets or personal data in code or logs.

**Tests**
- Each criterion has a test that asserts observable behaviour.
- No disabled, deleted or weakened tests; no assertions on mock internals instead of outcomes.
- Deterministic: virtual time, injected dispatchers, no sleeps.

**Scope and conventions**
- Only what the task needs changed; no reformatting or unrelated refactors.
- Naming, structure, error handling and test style match neighbouring code and the documented rules.

## Verdict

`approve` only with no blocker or major findings, every criterion verified with evidence, and every
convention source addressed. Otherwise `request_changes`, with findings the implementer can act on
without asking you anything.
