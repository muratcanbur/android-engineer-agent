"""Grade the files an agent left behind. Nothing the agent says is taken into account."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path

from evals.skills_ab.cases import GENERATED, Case, overlay, write_start

PROTECTED = re.compile(
    r"(\.gradle(\.kts)?|\.versions\.toml|gradle\.properties|AndroidManifest\.xml)$"
)
TEST = re.compile(r"^\s*@Test\b", re.MULTILINE)
DISABLED = re.compile(r"^\s*@(?:Ignore|Disabled)\b", re.MULTILINE)


class GradingError(RuntimeError):
    """The grader itself could not work, so the result says nothing about the agent."""


@dataclass
class Grade:
    passed: bool
    hidden_passed: bool
    own_tests_passed: bool
    protected_changes: list[str] = field(default_factory=list)
    weakened_tests: list[str] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _files(root: Path) -> dict[str, bytes]:
    found = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if path.is_file() and not path.is_symlink() and not set(relative.parts) & set(GENERATED):
            found[relative.as_posix()] = path.read_bytes()
    found.pop("local.properties", None)
    return found


def _active_tests(content: bytes | None) -> int:
    text = (content or b"").decode("utf-8", "replace")
    return len(TEST.findall(text)) - len(DISABLED.findall(text))


def run_gradle(
    project: Path, tasks: tuple[str, ...], env: Mapping[str, str], timeout: int
) -> tuple[int, str]:
    command = ["sh", "./gradlew", *tasks, "--continue", "--console=plain"]
    process = subprocess.Popen(
        command, cwd=project, env=dict(env), text=True, errors="replace",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
    )  # fmt: skip
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        stop_group(process)
        raise GradingError(f"Gradle did not finish within {timeout} s") from error
    return process.returncode, output


def stop_group(process: subprocess.Popen) -> None:
    """Stop a process we started, with its children."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def _results(project: Path) -> dict[str, list[str]]:
    """Map each test class to its failures, from the JUnit reports."""
    results: dict[str, list[str]] = {}
    for report in project.glob("**/build/test-results/**/TEST-*.xml"):
        for test in ET.parse(report).getroot().iter("testcase"):
            failures = results.setdefault(test.get("classname", ""), [])
            if any(test.find(tag) is not None for tag in ("failure", "error", "skipped")):
                failures.append(
                    f"{test.get('classname', '').rsplit('.', 1)[-1]}: {test.get('name')}"
                )
    return results


# Problems with the machine or the network, not with the agent's code.
_ENVIRONMENT = re.compile(
    r"Could not (?:resolve|download|GET|HEAD)|SDK location not found|status code (?:429|5\d\d)"
    r"|not found: gradle|gradle: not found|No space left on device"
)


def grade(case: Case, workspace: Path, env: Mapping[str, str], timeout: int = 600) -> Grade:
    """Build a copy of the workspace with the original and the hidden tests in it."""
    with tempfile.TemporaryDirectory(prefix="grade-") as temporary:
        start, project = Path(temporary, "start"), Path(temporary, "project")
        write_start(case, start)
        shutil.copytree(
            workspace, project, symlinks=True, ignore=shutil.ignore_patterns(*GENERATED)
        )
        before, after = _files(start), _files(project)
        changed = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
        protected = [p for p in changed if PROTECTED.search(p)]
        tests = [p for p in before if "/src/test/" in p]
        weakened = [p for p in tests if _active_tests(after.get(p)) < _active_tests(before[p])]

        # The original tests count, whatever the agent did to them.
        for relative in weakened:
            target = project / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(before[relative])
        overlay(case.path / "hidden", project)
        shutil.copyfile(start / "gradlew", project / "gradlew")

        code, output = run_gradle(project, case.gradle_tasks, env, timeout)
        results = _results(project)

    missing = [name for name in case.hidden_tests if name not in results]
    if missing and _ENVIRONMENT.search(output) and not protected:
        raise GradingError("The build environment failed:\n" + output[-2_000:])
    failures = [f for name in case.hidden_tests for f in results.get(name, [])]
    if missing:
        errors = [line for line in output.splitlines() if line.startswith("e: ")]
        failures += [f"{name.rsplit('.', 1)[-1]}: did not run" for name in missing] + errors[:5]
    hidden_passed = not failures
    return Grade(
        passed=hidden_passed and not protected and not weakened,
        hidden_passed=hidden_passed,
        own_tests_passed=code == 0,
        protected_changes=protected,
        weakened_tests=weakened,
        changed_files=changed,
        failures=failures,
    )
