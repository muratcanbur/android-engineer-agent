---
name: kotlin
description: Write idiomatic, safe Kotlin - null safety, data and sealed types, scope functions, collections, visibility, generics, value classes. Use when writing or reviewing Kotlin code.
---

# Kotlin

Match the file you are editing first; these apply where the project has no stated preference.

## Types and nullability

- Model absence with nullable types and make illegal states unrepresentable with sealed
  interfaces/classes. `when` over a sealed type is exhaustive: do not add `else`, so new cases fail to compile.
- No `!!` in production code. Use `?.`, `?:`, `requireNotNull(x) { "why" }` or `checkNotNull` with a
  message that explains the invariant.
- `lateinit` only for framework-injected fields. Prefer constructor parameters and `val`.
- Platform types from Java: declare the nullability you rely on at the boundary.
- `data class` for values; do not put mutable collections or lambdas in one. Use `copy` for updates.
- `@JvmInline value class` for typed identifiers and units that must not be mixed up.
- `data object` for sealed singletons; `enum` when you need ordering, names or iteration.

## Functions and style

- `val` over `var`; read-only collection types (`List`, `Map`) in signatures; expose immutable views.
- Expression bodies for one-liners; named arguments when a call has several same-typed or boolean
  parameters; default arguments over overloads.
- Scope functions by intent: `let` for null-chains and scoping a result, `apply` to configure an
  object, `also` for side effects, `run`/`with` to compute from a receiver. Never nest them.
- Extension functions for behaviour that belongs to a type you do not own; keep them `private` or
  `internal` unless they are a real shared API. Do not hide surprising work in an extension property.
- `require` for arguments, `check` for state, `error()` for the impossible.
- Visibility: the narrowest that compiles. `internal` in library modules. Explicit return types on
  public API (mandatory in explicit-API mode).

## Collections

- Chain operators for clarity; switch to `asSequence()` only for large collections with several
  steps or early termination. `buildList { }` over a mutable list that leaks.
- `associateBy`, `groupBy`, `partition`, `firstOrNull`, `sumOf`, `maxByOrNull` say more than loops.
- `first()` / `single()` throw: use the `OrNull` form unless emptiness is a bug you want to crash on.

## Generics and interop

- Declare variance at the definition (`out T` for producers). `reified` needs `inline`.
- `@Throws`, `@JvmStatic`, `@JvmOverloads` only where Java callers exist.
- `object` singletons holding state are globals: prefer injected instances.

## Common mistakes

- Catching `Exception` in suspend code and swallowing cancellation.
- `equals` on arrays or lambdas inside data classes; data classes used as mutable entities.
- `lazy` capturing a `Context` or anything shorter-lived than the holder.
- String templates building SQL, URLs or shell commands from untrusted input.
- `runCatching` around suspend calls (it catches cancellation) without rethrowing it.
