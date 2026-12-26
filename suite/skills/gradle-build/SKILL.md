---
name: gradle-build
description: Work with Android Gradle builds - modules, build variants and flavors, version catalogs, convention plugins, dependency configurations, KSP, common build errors, and running the right tasks fast. Use when adding a module or dependency, changing build files, or diagnosing build problems.
---

# Gradle for Android

Build files are part of the project's contract. Most edits to them are `notify` or `approval` under
the authority policy: check with `authority_check` and request approval before, not after.

## Running tasks

- `project_modules` lists modules and the exact task names the gates use (they depend on flavors).
- Compile fast: `:module:compile<Variant>UnitTestKotlin` compiles main and unit-test sources.
- Unit tests: `:module:test<Variant>UnitTest`, narrowed with `--tests 'com.x.FooTest'` or
  `--tests '*FooTest.some method*'`.
- Instrumented: `:module:connected<Variant>AndroidTest` with
  `-Pandroid.testInstrumentationRunnerArguments.class=com.x.FooTest`.
- Static analysis as the project defines it: `detekt`, `ktlintCheck`, `spotlessCheck`, `lint<Variant>`.
- Prefer the narrowest task that answers your question. `assemble`/`build` of everything is rarely it.
- Diagnose with `./gradlew <task> --stacktrace` or `--info` (or `aea_gate_run` / `python3 -m aea gate gradle`); read the Gradle output and test/lint reports.
- Do not use `clean`, `--no-daemon`, `--refresh-dependencies` or `--rerun-tasks` as a reflex.

## Dependencies

- With a version catalog (`gradle/libs.versions.toml`): add the version under `[versions]`, the
  coordinate under `[libraries]`, then reference `libs.some.alias` in the module. Never put raw
  coordinates in a module when a catalog exists. Use BOMs/bundles the way the project does.
- Configurations: `implementation` (not leaked), `api` (part of this module's public API; use
  sparingly), `ksp`/`kapt` for processors, `testImplementation`, `androidTestImplementation`,
  `debugImplementation`. Inter-module: `implementation(project(":core:data"))` or `projects.core.data`
  if type-safe accessors are enabled.
- Before proposing a new library, search the catalog: the capability is often already there.
- Adding or upgrading a dependency needs approval. State why, the alternative, licence and size.

## Modules

- New modules apply the project's convention plugins (`build-logic/`, `buildSrc/`) instead of
  configuring `android { }` by hand, get a `namespace`, and are added to `settings.gradle(.kts)`.
- Copy the build file of the closest sibling module and trim.
- Respect the dependency direction; if a module needs something it may not depend on, the contract
  belongs in a lower module.

## Variants

- Variant = flavor(s) + build type. Source sets: `src/main`, `src/debug`, `src/<flavor>`,
  `src/test`, `src/androidTest`, `src/test<Variant>`.
- A class in a flavor source set must exist in every flavor of that dimension.
- `BuildConfig` fields and `resValue`s are per variant; `buildFeatures.buildConfig` must be enabled.

## Code generation

- KSP/kapt output appears only after a build. Processor errors come first in the log and cause
  downstream "unresolved reference" noise.
- Room: `exportSchema` with a schema directory; schema JSON files are committed and need approval to change.
- Hilt needs the plugin and processor in every module that uses its annotations.

## Compatibility

- AGP, Kotlin, KSP and the Compose compiler have version matrices; Gradle version constrains the JDK.
  Upgrades are their own task, never a side effect.
- `compileSdk` can rise freely-ish; `targetSdk` changes behaviour; `minSdk` drops users. All need approval.
- Configuration cache and build cache: do not write build logic that reads the environment or the
  file system at configuration time.

## R8 / ProGuard

Reflection, serialization and JNI need keep rules; most libraries ship consumer rules. Release-only
crashes with missing classes or fields point here. Rule changes need approval.
