---
name: android-codebase-onboarding
description: Understand an unfamiliar Android codebase quickly and accurately before changing it - module structure, architecture, conventions, where a feature lives. Use at the start of work in a project, when sizing a task, or when asked how something in the app works.
---

# Reading an Android codebase

Defaults only: what the project documents or does consistently overrides anything here.

## Order of reading (cheap to expensive)

1. `conventions_get`: what the team wrote down. Then `project_profile`: what the code shows, with counts.
2. `project_modules`: the module graph. The dependency direction tells you the architecture
   (feature → domain → data, or feature → core:*), and what a module may not import.
3. Build setup: `settings.gradle(.kts)`, `gradle/libs.versions.toml`, `build-logic/` or `buildSrc/`
   convention plugins. These tell you which libraries exist and how a new module must be configured.
4. The app shell: `Application` class, the single activity, the navigation graph/host, DI entry points.
5. One complete vertical slice near your task: screen → state holder → use case/repository → data
   source → its tests. This is your template. Copy its shape, not your memory of how apps are built.

## Finding things with the index

- Screens: `code_symbols(annotation="Composable", path_prefix="feature/x")`, or fragments by name.
- State holders: `code_symbols(annotation="HiltViewModel")` or `query="ViewModel"`.
- DI wiring: annotations `Module`, `Provides`, `Binds`, `Inject`; Koin `module {` via `code_references`.
- Persistence: annotations `Entity`, `Dao`, `Database`. Network: `query="Api"`, `query="Service"`.
- Navigation: `code_references("NavHost")`, route/destination types, `composable(`.
- Who uses a thing: `code_references(name)`. It is textual: confirm overloads and same-named symbols.
- A file's shape without reading it: `code_outline(path)`.

## What to write down (explore stage)

- The path a user action takes through the layers, with file references.
- How state is modelled and exposed (one UiState? sealed? separate events channel?).
- How errors and loading are represented, and who maps exceptions to UI.
- How dependencies are provided and how tests replace them (fakes, test modules, mocks).
- Threading: where dispatchers come from; whether they are injected.
- The test for the nearest similar feature: location, naming, libraries, fixtures.
- Anything surprising or inconsistent. Do not fix it; note it.

## Sizing signals

Trivial: one file, pattern already present, no new state. Standard: one feature area, existing
patterns. Complex: new module/dependency/table/permission, cross-feature contracts, concurrency,
navigation structure, public API of a shared module, or two plausible designs.

## Traps

- Generated code (Hilt, Room, KSP, navigation args, BuildConfig) is not in the source tree; a missing
  symbol may simply be ungenerated. Build before concluding.
- Product flavors and build types change source sets: check `src/<flavor>/`, `src/debug/`.
- Old and new patterns coexist in most apps (LiveData and StateFlow, XML and Compose). Follow the
  pattern of the feature you are in, and whatever the docs name as the target.
