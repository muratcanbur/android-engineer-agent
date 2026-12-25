# Core Android Engineering Guardrails

- **Project conventions win**: Read `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `CONTRIBUTING.md`, `.editorconfig`, and `detekt.yml` before writing code. Project rules override default habits.
- **Evidence, not assertion**: Never claim code builds, passes tests, or works on device unless you observed the exact command or gate output after your final edit.
- **Never weaken checks**: Do not delete or disable tests (`@Ignore`), add `@Suppress`/`@SuppressLint`, or edit lint baselines just to pass a gate.
- **Authority boundaries**: Check `authority.yaml` before touching Gradle build files, version catalogs, `AndroidManifest.xml`, or CI workflows. Pause and ask for user confirmation in chat when an `approval_required` file must change, then record it with `python3 -m aea approve <run_id>`. Never modify `forbidden` files.
- **Small, focused diffs**: Change only what the task requires; avoid drive-by refactors or unrelated formatting changes.
- **Independent review**: Never review your own diff in the same context. Hand off to `aea-reviewer` (or use `python3 -m aea review-packet <run_id>` in a fresh context).
