# Skills evaluation

Does an agent write better Android code with the skills than without them? This runs Claude Code on
the same tasks twice, once with the skills and once without, and compares the results.

**No paid run has been made yet, so there is no result.**

## Tasks

Each task in `cases/` describes a problem the way a user would, without naming the trap.

| Task | What goes wrong easily |
| :--- | :--- |
| `retry-refresh` | A cancelled refresh is reported as a failure |
| `search-as-you-type` | An older search replaces newer results or shows an error |
| `lost-draft` | The restored text is overwritten by the stored note |
| `lost-favourites` | The fix still loses updates from several threads |
| `red-test` | The fix only suits the failing test |
| `upload-logging` | Tokens and personal data end up in the log |
| `save-attachment` | A file name from another person writes outside the folder |
| `archive-notes` | A refresh brings archived notes back |

A run passes if the hidden tests pass, no protected file was changed (`fixture/AGENTS.md` forbids it
for both sides) and no existing test was removed or disabled. What the agent claims does not count.

## Use

You need Python with the development dependencies, Gradle, a JDK 17 or later, the Android SDK
(`ANDROID_HOME`) and, for paid runs, the `claude` command.

Check that the hidden tests work. The right solution of every task must pass; the starting point and
a tempting wrong solution must fail. This is free:

```bash
python3 -m evals.skills_ab check --parallel 2
```

Show the number of runs and a cost estimate, also free:

```bash
python3 -m evals.skills_ab run --model claude-sonnet-5-6 --repeats 1 --output /tmp/skills-pilot
```

Add `--budget-usd` to start the runs. **This costs money.** It needs `ANTHROPIC_API_KEY` or
`CLAUDE_CODE_OAUTH_TOKEN`:

```bash
python3 -m evals.skills_ab run --model claude-sonnet-5-6 --repeats 1 --output /tmp/skills-pilot --budget-usd 20
```

The same command continues an unfinished experiment. More `--repeats` add runs to it. Show the
result again with `report --output /tmp/skills-pilot`.

Agents run shell commands as your user, so use a container or a virtual machine.

## Cost

A run starts only if its own limit (`--max-usd-per-run`) still fits the budget. Interrupted runs count
with their full limit. Claude Code checks its limit after each answer, so a run can go slightly over it.
The estimates rest on assumptions in `report.py` until a first paid run shows the real size.

## Reading the result

- "Skills help" or "skills hurt" needs p < 0.05 in an exact test within the tasks. Anything else is
  "no clear difference", which does not prove that the skills have no effect.
- With 8 tasks and 5 repeats, a gain of 30 points is found about 70% of the time, and a gain of 20
  points about 35% of the time. With 10 repeats, 20 points are found about 65% of the time.
- Fix the number of repeats before you start. Adding runs until the result looks good makes it wrong.
- Tasks that always pass without the skills cannot show a gain. The report lists them.
- Invalid runs (API errors, another model answered, skills not loaded) are repeated, not counted.
- The result covers these tasks, this model and this version of the skills. Compose UI, Gradle work and
  reviews are not covered.
