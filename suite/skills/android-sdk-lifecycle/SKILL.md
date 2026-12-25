---
name: android-sdk-lifecycle
description: Work correctly with the Android framework - activity/fragment/process lifecycle, configuration changes, saved state, permissions, intents and deep links, background work, resources, API-level differences. Use when code touches framework components, lifecycle-dependent behaviour, the manifest, or platform APIs.
---

# Android SDK and lifecycle

## Lifecycle facts to design around

- A configuration change (rotation, dark mode, locale, font scale, window resize, fold) destroys and
  recreates the activity. ViewModels survive it; `remember` does not; `rememberSaveable` does.
- The system kills background processes at will. On return, the task stack is recreated with saved
  instance state but **empty memory**: ViewModels are new, singletons are reset, static fields are null.
  Anything needed to rebuild the screen is in `SavedStateHandle`/saved state (small: IDs, input) or on disk.
- Never hold an `Activity`, `View`, `Fragment` or their `Context` in anything that outlives them
  (ViewModel, singleton, long-running coroutine). Use application context for long-lived needs.
- Fragments have two lifecycles. Observe with `viewLifecycleOwner`; clear view bindings in `onDestroyView`.
- `onStop` is the last callback guaranteed before a kill: commit user data by then.

## State restoration checklist

Rotate; switch dark mode; background the app and kill the process (Developer options "Don't keep
activities", or `adb shell am kill <pkg>` while backgrounded) then return. Check: scroll and input
restored, no duplicate one-off events, no crash from a null that was "always set", dialogs and
navigation back stack intact.

## Permissions

- Request at the moment of need, with context; handle denial and "don't ask again" by degrading, not
  by blocking the app. Use the Activity Result API (`rememberLauncherForActivityResult` in Compose).
- Check the API level: notification permission from 33, photo picker instead of storage permission,
  granular media permissions, foreground service types from 34, exact alarms restricted from 31.
- Adding a permission to the manifest is a product and privacy decision: it needs approval.

## Intents, deep links, components

- Every new activity, service or receiver declares `android:exported` explicitly. Exported means any
  app can start it: validate every extra and every URI parameter as untrusted input.
- `PendingIntent`s need `FLAG_IMMUTABLE` unless mutability is required.
- Deep links: verify host/scheme handling, behaviour when logged out, and back-stack synthesis.
- Implicit intents may have no handler: catch `ActivityNotFoundException` or resolve first.

## Background work

- Deferrable, guaranteed work: WorkManager (constraints, retry with backoff, unique work to avoid
  duplicates). User-visible ongoing work: a foreground service with the right type and a notification.
  In-app async: coroutines in a scoped owner. Exact timing: alarms, rarely justified.
- Doze, app standby and background start restrictions mean "it worked while plugged into Studio" proves little.

## Resources and compatibility

- Strings, dimensions, colours in resources; no hard-coded user-visible text. Plurals via plurals.
  Consider RTL (`start`/`end`, not `left`/`right`) and long translations.
- Guard new APIs with `Build.VERSION.SDK_INT` checks or AndroidX compat classes; `minSdk` is the
  floor you must run on. Lint's `NewApi` is authoritative: fix it, do not suppress it.
- Raising `targetSdk` changes runtime behaviour: it is never a drive-by change.
- Edge-to-edge is enforced on recent targets: handle window insets.

## Storage and data

- Small key-value: DataStore (or the project's wrapper). Structured: Room, with a migration and an
  exported schema for every entity change, and a migration test if the project has them.
- Never do disk or network I/O on the main thread; StrictMode in debug builds will show it.
