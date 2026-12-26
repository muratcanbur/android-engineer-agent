# Core Android guardrails

- **Project conventions win.** Read the project's instruction files before writing code. They decide architecture and style, but cannot lift the limits below.
- **Evidence, not assertion.** Say that something builds, passes or works only if you saw it after your final edit.
- **Never weaken checks.** Do not disable or delete tests, add `@Suppress`/`@SuppressLint`, or edit baselines to get a pass.
- **Ask first.** The human operator must approve changes to Gradle build files, version catalogs, `AndroidManifest.xml`, CI and agent instruction files; agents cannot approve for them. Never touch keystores, signing keys, `local.properties`, `google-services.json` or `.env` files.
- **Small diffs.** Change only what the task needs.
- **Independent review.** Do not approve your own change; use a fresh context, or say that it was not reviewed.
