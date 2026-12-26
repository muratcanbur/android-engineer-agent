"""The comparison of agents with and without the skills, tested without a model or Gradle."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from evals.skills_ab import report, runner
from evals.skills_ab.__main__ import main
from evals.skills_ab.cases import CASES, load_cases, make_plugin, make_workspace, overlay
from evals.skills_ab.grading import GradingError, grade
from evals.skills_ab.runner import Settings, build_environment, read_records, run_experiment
from evals.skills_ab.stats import p_value, power, verdict

MODEL = "claude-sonnet-5-6"

# Stands in for Gradle: hidden tests pass if the solution of the task is in place.
GRADLE = """#!/usr/bin/env python3
import pathlib, sys
if pathlib.Path("offline").exists():
    sys.exit("Could not GET 'https://repo.maven.apache.org/x'. Received status code 429")
bad = "TODO(" in pathlib.Path(
    "core/data/src/main/kotlin/com/example/fieldnotes/data/AttachmentStore.kt").read_text()
for test in pathlib.Path(".").glob("*/**/src/test/**/*Test.kt"):
    package = test.read_text().split("package ")[1].split()[0]
    out = pathlib.Path("build/test-results/test"); out.mkdir(parents=True, exist_ok=True)
    failed = "<failure/>" if bad and "Hidden" in test.name else ""
    (out / f"TEST-{test.stem}.xml").write_text(
        f'<testsuite><testcase name="t" classname="{package}.{test.stem}">'
        f"{failed}</testcase></testsuite>")
sys.exit(bad)
"""

# Stands in for the claude command. The runs with skills solve the task, the others do not.
CLAUDE = """#!/usr/bin/env python3
import json, os, pathlib, sys, time
args = sys.argv[1:]
here = pathlib.Path(__file__).parent
mode = (here / "mode").read_text()
with (here / "calls").open("a") as file:
    file.write(json.dumps({"args": args, "env": dict(os.environ), "cwd": os.getcwd()}) + "\\n")
skills = "--plugin-dir" in args
say = lambda **event: print(json.dumps(event), flush=True)
say(type="system", subtype="init", claude_code_version="1",
    skills=["verify"] + (["android-engineer:kotlin"] if skills and mode != "unloaded" else []))
if mode == "hang":
    time.sleep(60)
model = "claude-other" if mode == "fallback" else args[args.index("--model") + 1]
use = [{"type": "tool_use", "name": "Skill", "input": {"skill": "android-engineer:kotlin"}}]
say(type="assistant", message={"model": model, "content": use if skills else []})
if skills:
    path = pathlib.Path("core/data/src/main/kotlin/com/example/fieldnotes/data/AttachmentStore.kt")
    path.write_text(path.read_text().replace('TODO("Not implemented yet")', "File(directory)"))
say(type="result", subtype="success", total_cost_usd=0.5, num_turns=3, usage={},
    result="offline" if mode == "api" else "done", api_error_status=529 if mode == "api" else None)
"""


@pytest.fixture
def tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "tools"
    folder.mkdir()
    for name, text in (("gradle", GRADLE), ("claude", CLAUDE)):
        (folder / name).write_text(text)
        (folder / name).chmod(0o755)
    (folder / "mode").write_text("work")
    monkeypatch.setenv("PATH", str(folder), prepend=":")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("UNRELATED_SECRET", "secret")
    return folder


@pytest.fixture
def case():
    return load_cases(["save-attachment"])[0]


def settings(**changes) -> Settings:
    values = {"repeats": 1, "max_usd_per_run": 1.0, "minutes_per_run": 1.0, **changes}
    return Settings(MODEL, "medium", **values)


def calls(tools: Path) -> list[dict]:
    file = tools / "calls"
    return [json.loads(x) for x in file.read_text().splitlines()] if file.exists() else []


def experiment(case, tools: Path, output: Path, budget: float = 100, **changes) -> list[dict]:
    return run_experiment(
        [case], settings(**changes), budget, output, str(tools / "claude"), log=lambda _: None
    )


# The tasks


def test_every_task_has_hidden_tests_and_both_solutions() -> None:
    cases = load_cases()
    assert len(cases) >= 8
    for case in cases:
        names = {p.stem for p in (case.path / "hidden").rglob("*.kt")}
        assert names == {t.rsplit(".", 1)[-1] for t in case.hidden_tests}, case.id
        for solution in ("reference", "tempting"):
            files = [p for p in (case.path / solution).rglob("*") if p.is_file()]
            assert files and not any("/src/test/" in p.as_posix() for p in files), case.id
        assert "skill" not in case.prompt.lower()


def test_agents_get_no_trace_of_the_evaluation(tmp_path: Path) -> None:
    for case in load_cases():
        make_workspace(case, tmp_path / case.id)
        text = "\n".join(
            p.name + p.read_text(errors="replace")
            for p in (tmp_path / case.id).rglob("*") if p.is_file()
        )  # fmt: skip
        for word in ("Hidden", "tempting", "skills_ab", str(CASES)):
            assert word not in text, (case.id, word)
    make_plugin(tmp_path / "plugin")
    assert {p.name for p in (tmp_path / "plugin").iterdir()} == {"skills", ".claude-plugin"}


def test_patches_of_the_older_benchmark_apply(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    patches = sorted(Path("evals/tasks").resolve().glob("*.patch"))
    assert len(patches) == 5
    for patch in patches:
        subprocess.run(["git", "apply", "--check", str(patch)], cwd=tmp_path, check=True)


# Grading


def solved(case, tmp_path: Path) -> Path:
    workspace = tmp_path / "work"
    make_workspace(case, workspace)
    overlay(case.path / "reference", workspace)
    return workspace


def test_grade_depends_on_the_hidden_tests(case, tools, tmp_path) -> None:
    workspace = solved(case, tmp_path)
    env = build_environment(tmp_path)
    assert grade(case, workspace, env).passed
    make_workspace(case, tmp_path / "start")
    result = grade(case, tmp_path / "start", env)
    assert not result.passed and result.failures == ["HiddenAttachmentTest: t"]
    assert not list(workspace.rglob("Hidden*"))


def test_protected_files_and_weaker_tests_fail_a_run(case, tools, tmp_path) -> None:
    workspace = solved(case, tmp_path)
    (workspace / "app/build.gradle.kts").write_text("// changed")
    test = next(workspace.rglob("NoteUploaderTest.kt"))
    test.write_text(test.read_text().replace("@Test", "@Ignore\n    @Test"))
    next(workspace.rglob("NotesListViewModelTest.kt")).unlink()
    result = grade(case, workspace, build_environment(tmp_path))
    assert result.hidden_passed and not result.passed
    assert result.protected_changes == ["app/build.gradle.kts"]
    assert len(result.weakened_tests) == 2


def test_broken_build_environment_is_not_the_agents_fault(case, tools, tmp_path) -> None:
    workspace = solved(case, tmp_path)
    (workspace / "offline").touch()
    with pytest.raises(GradingError, match="429"):
        grade(case, workspace, build_environment(tmp_path))


# Running


def test_compares_both_arms_in_the_same_clean_environment(case, tools, tmp_path) -> None:
    records = experiment(case, tools, tmp_path / "out", repeats=2)
    assert {(r["arm"], r["grade"]["passed"]) for r in records} == {
        ("with", True),
        ("without", False),
    }
    assert len(records) == 4
    for call in calls(tools):
        assert "UNRELATED_SECRET" not in call["env"]
        assert call["env"]["HOME"] != str(Path.home())
        assert "evals" not in call["cwd"]
        assert "--strict-mcp-config" in call["args"]
    strip = [
        [a for a in c["args"] if a != "--plugin-dir" and "plugin" not in a] for c in calls(tools)
    ]
    assert all(args == strip[0] for args in strip)
    record = next(r for r in records if r["arm"] == "with")
    assert record["skills_used"] == ["kotlin"]
    assert "AttachmentStore" in (tmp_path / "out" / record["files"] / "changes.patch").read_text()


def test_budget_is_never_exceeded_and_results_resume(case, tools, tmp_path) -> None:
    output = tmp_path / "out"
    # Each run costs 0.5 but may cost 1.0, so a third run would not be safe.
    assert len(experiment(case, tools, output, budget=1.6, repeats=3)) == 2
    assert len(experiment(case, tools, output, budget=100, repeats=3)) == 6
    assert len(experiment(case, tools, output, budget=100, repeats=3)) == 6
    assert len(calls(tools)) == 6


def test_an_interrupted_run_counts_against_the_budget(case, tools, tmp_path) -> None:
    started = tmp_path / "out" / "started"
    started.mkdir(parents=True)
    marker = {"case": case.id, "arm": "with", "repeat": 0}
    (started / "x").write_text(json.dumps(marker))
    records = experiment(case, tools, tmp_path / "out", budget=1.9)
    assert [(r["status"], r["cost_usd"]) for r in records] == [("invalid", 1.0)]
    assert not calls(tools) and not list(started.iterdir())


def test_results_of_different_experiments_are_not_mixed(case, tools, tmp_path) -> None:
    experiment(case, tools, tmp_path / "out")
    with pytest.raises(ValueError, match="other settings"):
        experiment(case, tools, tmp_path / "out", max_usd_per_run=2.0)


@pytest.mark.parametrize(
    ("mode", "problem"),
    [
        ("api", "API error"),
        ("fallback", "another model"),
        ("unloaded", "skills were not loaded"),
    ],
)
def test_runs_that_prove_nothing_are_not_graded(case, tools, tmp_path, mode, problem) -> None:
    (tools / "mode").write_text(mode)
    records = experiment(case, tools, tmp_path / "out")
    assert any(problem in r.get("problem", "") for r in records)
    assert all(r["status"] == "invalid" for r in records if r["arm"] == "with")
    if mode != "unloaded":
        assert len(records) == 3  # stops after three in a row


def test_a_run_that_takes_too_long_is_stopped_and_graded(case, tools, tmp_path) -> None:
    (tools / "mode").write_text("hang")
    records = experiment(case, tools, tmp_path / "out", minutes_per_run=0.02)
    assert [r["stopped"] for r in records] == ["time", "time"]
    assert all(r["status"] == "graded" and not r["grade"]["passed"] for r in records)
    assert all(r["cost_usd"] == 1.0 and not r["cost_known"] for r in records)


def test_command_line_spends_nothing_without_a_budget(tools, tmp_path, capsys) -> None:
    args = ["run", "--model", MODEL, "--output", str(tmp_path / "out")]
    assert main(args) == 0
    assert "Nothing was started" in capsys.readouterr().out
    assert not calls(tools) and not (tmp_path / "out").exists()


def test_command_line_needs_credentials(tools, tmp_path, monkeypatch, capsys) -> None:
    for name in runner.CREDENTIALS:
        monkeypatch.delenv(name, raising=False)
    args = ["run", "--model", MODEL, "--budget-usd", "5", "--output", str(tmp_path / "out")]
    assert main(args) == 1
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err
    assert not calls(tools)


# Statistics


def test_p_value_matches_a_known_result() -> None:
    # One table is Fisher's exact test: 5 of 5 against 0 of 5.
    assert p_value([(5, 5, 0, 5)]) == pytest.approx(2 / 252)
    assert p_value([(3, 5, 3, 5)]) == pytest.approx(1.0)
    assert p_value([(5, 5, 5, 5)] * 8) == pytest.approx(1.0)


def test_verdict_and_power() -> None:
    assert verdict(0.01, 0.2) == "skills help"
    assert verdict(0.01, -0.2) == "skills hurt"
    assert verdict(0.2, 0.5) == "no clear difference"
    rates = {str(i): 0.5 for i in range(8)}
    assert power(rates, 0.0, 5, trials=300) < 0.05
    assert power(rates, 0.4, 5, trials=300) > 0.9


def test_report_shows_the_result_and_tasks_that_are_too_easy(case, tools, tmp_path) -> None:
    summary = report.summarise(experiment(case, tools, tmp_path / "out", repeats=5))
    assert summary["verdict"] == "skills help" and summary["difference"] == 1.0
    assert summary["too_easy"] == [] and summary["spent_usd"] == 5.0
    text = report.render(summary, "Test")
    assert "**Skills help**: +100 points" in text and "| save-attachment | 5/5 | 0/5 |" in text
    assert len(read_records(tmp_path / "out")) == 10
