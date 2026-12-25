---
name: android-architecture
description: Design Android features that fit an existing architecture - layering, state holders, unidirectional data flow, repositories, modularization, dependency injection, navigation. Use when designing a change, adding a screen or module, or judging whether code is in the right place.
---

# Android architecture

The project's architecture is the architecture. These are defaults for when it is silent, and a
checklist for fitting in. Never introduce a second way of doing something the project already does.

## Layers and direction

- UI (composables/fragments) renders state and forwards events. No business logic, no data access.
- State holder (ViewModel or equivalent) owns screen state, survives configuration change, turns
  events into state changes by calling the layer below. It does not know Views, Context or navigation
  controllers.
- Domain (optional): use cases only where they carry real logic or are reused. Do not add a
  pass-through use case layer to a project that does not have one.
- Data: repositories are the single source of truth for a kind of data; they hide whether it comes
  from network, database or memory, and expose `Flow` for observable data and `suspend` for one-shots.
- Dependencies point inward: UI → state holder → domain → data. Data never imports UI types.

## State

- One immutable UI state object per screen (or a sealed hierarchy), exposed as a read-only stream.
- Derive, do not duplicate: state computable from other state is computed, not stored.
- One-off effects (navigate, snackbar): follow the project. Common shapes are state fields consumed
  and reset, or a `Channel`/`SharedFlow` of events. Do not mix both in one screen.
- State that must survive process death goes through `SavedStateHandle` or persistence; in-memory
  ViewModel state does not survive it.
- Loading, content, empty and error are all designed states, never afterthoughts.

## Errors

- Catch at the boundary that can do something about it. Map exceptions to domain results in the data
  or domain layer in whatever style the project uses (`Result`, sealed types, exceptions).
- Never swallow `CancellationException`. A `catch (e: Exception)` around suspend code must rethrow it.

## Dependency injection

- Constructor injection everywhere it is possible. New classes get wired the way their neighbours are
  (Hilt module and component scope, Koin module, manual graph).
- Scope deliberately: singleton only for genuinely app-wide state. A leaked wider scope is a memory
  leak and a stale-state bug.
- Inject dispatchers and clocks so tests control them.

## Modularization

- A new feature module is a design decision: justify it against the project's existing granularity.
- Respect visibility: `internal` by default in library modules; expose the smallest API.
- Feature modules do not depend on each other; shared contracts live in a lower module.
- New modules apply the project's convention plugins and are added to `settings.gradle`.

## Navigation

- Routes/destinations are defined where the project defines them (type-safe routes, graph DSL, XML).
- Pass identifiers between screens, not objects. The destination loads its own data.
- Decide back-stack behaviour explicitly (popUpTo, launchSingleTop, result passing).

## Design checklist

Where does each new class live and why there? What is the state shape? What happens on rotation,
process death, back, error, empty, slow network, double tap? What is new to the project (pattern,
dependency, table, permission)? Each "new" needs a reason and usually an approval.
