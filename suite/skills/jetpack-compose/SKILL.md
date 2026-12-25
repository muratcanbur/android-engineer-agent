---
name: jetpack-compose
description: Build and review Jetpack Compose UI - state hoisting, recomposition and stability, side effects, lazy lists, modifiers, theming, previews, accessibility. Use when writing composables, fixing UI state bugs or recomposition problems, or reviewing Compose code.
---

# Jetpack Compose

Follow the project's design system and component library before Material defaults.

## State

- Hoist state: screen composables take `state` and event lambdas; they do not own business state.
  Split a stateful route (`FooRoute`, gets the ViewModel, collects state) from a stateless screen
  (`FooScreen(state, onEvent)`) that previews and tests can call directly.
- `remember` for UI-only state; `rememberSaveable` when it must survive configuration change and
  process death (scroll position and text field content mostly are already handled by their state objects).
- Collect with `collectAsStateWithLifecycle()`.
- State is read where it is used. Read late (inside the lambda of `Modifier.offset { }`, `drawBehind { }`,
  `graphicsLayer { }`) for frequently changing values so only layout or draw re-runs.
- `derivedStateOf` when a value computed from state changes less often than its inputs
  (e.g. "show the scroll-to-top button"). Not for plain transformations.

## Recomposition and stability

- Composables must be idempotent and free of side effects; they may run often, in any order, or be skipped.
- Parameters should be stable: immutable data classes of stable types, primitives, lambdas. `List`
  is not stable unless strong skipping is on or you use immutable collections; check how the project handles it.
- Do not pass a ViewModel or a whole state object down the tree when a child needs two fields.
- Lambdas that capture unstable values defeat skipping; hoist the event to a method reference or
  remember it when measurements show a problem. Measure (Layout Inspector recomposition counts,
  compiler reports) before optimising.

## Side effects

- `LaunchedEffect(key)` for suspend work tied to composition; the key decides restart. `Unit` means once.
- `rememberCoroutineScope()` for work started by a user event (e.g. show a snackbar on click).
- `DisposableEffect` for register/unregister; `SideEffect` to publish to non-Compose code;
  `rememberUpdatedState` to use a fresh lambda inside a long-lived effect; `snapshotFlow` to turn
  state reads into a Flow.
- Never launch a coroutine, navigate or mutate state directly in the composable body.

## Layout and lists

- `modifier: Modifier = Modifier` is the first optional parameter, applied to the root element only,
  and passed once. Order matters: `padding` before `clickable` shrinks the touch target.
- Lazy lists: stable `key = { it.id }`, and `contentType` when item layouts differ. No nested
  scrolling in the same direction without a fixed height.
- Sizes and spacing come from the theme or the project's tokens, not magic numbers. Use
  `WindowInsets` handling consistent with the app (edge-to-edge, `Scaffold` padding, `imePadding`).

## Theming, resources, previews

- Colours, typography and shapes from the theme (`MaterialTheme.colorScheme`, or the project's own).
  No hard-coded colours; they break dark theme and dynamic colour.
- All user-visible text via `stringResource`; plurals via `pluralStringResource`. Add every string
  to each locale the project maintains, or follow its translation process.
- Add `@Preview`s for the meaningful states (content, loading, empty, error; dark; large font) if the
  project uses previews. Keep preview composables `private`.

## Accessibility

- Touch targets at least 48dp. `contentDescription` on meaningful images and icon buttons, `null` on
  decorative ones. Merge semantics for rows that act as one item (`Modifier.semantics(mergeDescendants = true)`).
- State conveyed by colour alone needs a text or semantic equivalent (`stateDescription`, `Role`).
- Respect font scaling: no fixed heights on text containers.

## Testing

- Compose UI tests find nodes by text, content description or test tag (use tags sparingly, follow
  the project's convention), act, then assert. Test the stateless screen with fabricated state.
- On the JVM, Robolectric runs `createComposeRule()` tests if the project is set up for it; screenshot
  tests (Paparazzi, Roborazzi) if present are the cheapest visual regression check.
