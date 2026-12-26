"""Read what Gradle says about its own tasks and failures."""

from __future__ import annotations

import re

# Output must list every task, whatever console or log level the project configures.
PLAIN_OUTPUT_FLAGS = ("--console=plain", "-Dorg.gradle.logging.level=lifecycle")

_TASK_LINE_RE = re.compile(r"^> Task (:\S+)(?: ([A-Z][A-Z-]*))?\s*$", re.MULTILINE)
_WENT_WRONG_RE = re.compile(r"^\* What went wrong:\n(.*?)(?=^\* |\Z)", re.MULTILINE | re.DOTALL)

EXECUTED = "EXECUTED"
FAILED = "FAILED"
NO_SOURCE = "NO-SOURCE"
REUSED = frozenset({"UP-TO-DATE", "FROM-CACHE"})


def parse_task_outcomes(output: str) -> dict[str, str]:
    """Map task path to outcome for every `> Task` line.

    A build can print anything, so a task with contradicting lines counts as executed: its
    reports then have to be fresh. FAILED always wins.
    """
    outcomes: dict[str, str] = {}
    for path, label in _TASK_LINE_RE.findall(output):
        outcome = label or EXECUTED
        previous = outcomes.get(path)
        if previous is None or outcome == FAILED:
            outcomes[path] = outcome
        elif previous not in (outcome, FAILED):
            outcomes[path] = EXECUTED
    return outcomes


def outcome_of(task: str, outcomes: dict[str, str]) -> str | None:
    """Outcome of a planned task, or None if Gradle did not report it.

    Gradle runs an unqualified name such as `detekt` in every project that has it.
    """
    if task.startswith(":"):
        return outcomes.get(task)
    found = {o for path, o in outcomes.items() if path.rsplit(":", 1)[1] == task}
    if not found:
        return None
    if FAILED in found:
        return FAILED
    return found.pop() if len(found) == 1 else EXECUTED


def failure_reason(output: str, limit: int = 600) -> str:
    """Return Gradle's own explanation of a failure, or the end of the output."""
    text = " / ".join(
        " ".join(part.split()) for part in dict.fromkeys(_WENT_WRONG_RE.findall(output))
    )
    if not text:
        text = " ".join(output.split())[-limit:]
    return text if len(text) <= limit else text[:limit] + "..."
