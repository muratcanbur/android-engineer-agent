"""Run an agent on the tasks, keep every result, and stop before the budget is exceeded."""

from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from pathlib import Path

from evals.skills_ab.cases import CASES, FIXTURE, REPO, Case, make_plugin, make_workspace, tree_hash
from evals.skills_ab.grading import GradingError, grade, stop_group

ARMS = ("without", "with")
TOOLS = "Bash,Read,Edit,Write,Glob,Grep,Skill"
PLUGIN = "android-engineer"

# The agent gets a clean environment. Only these variables of the caller are passed on.
PASSED_ON = (
    "PATH", "LANG", "TERM", "TMPDIR", "JAVA_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT",
    "JAVA_TOOL_OPTIONS", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy",
    "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
)  # fmt: skip
CREDENTIALS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")


@dataclass(frozen=True)
class Settings:
    model: str
    effort: str
    repeats: int
    max_usd_per_run: float
    minutes_per_run: float
    seed: int = 1


def build_environment(home: Path) -> dict[str, str]:
    env = {name: os.environ[name] for name in PASSED_ON if name in os.environ}
    env["HOME"] = str(home)
    # Downloaded dependencies are shared, so runs do not differ by download time.
    env["GRADLE_USER_HOME"] = os.environ.get("GRADLE_USER_HOME", str(Path.home() / ".gradle"))
    return env


def agent_environment(home: Path) -> dict[str, str]:
    env = build_environment(home)
    for name in (*CREDENTIALS, "ANTHROPIC_BASE_URL"):
        if name in os.environ:
            env[name] = os.environ[name]
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    return env


def command(claude: str, prompt: str, settings: Settings, plugin: Path | None) -> list[str]:
    args = [
        claude, "-p", prompt, "--output-format", "stream-json", "--verbose",
        "--model", settings.model, "--effort", settings.effort,
        "--max-budget-usd", str(settings.max_usd_per_run),
        "--tools", TOOLS, "--allowedTools", TOOLS,
        "--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence",
    ]  # fmt: skip
    return args + (["--plugin-dir", str(plugin)] if plugin else [])


def read_transcript(lines: list[str]) -> dict:
    """Collect what a run used, from the events that the claude command prints."""
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    models, skills = set(), []
    result = None
    for event in events:
        if event.get("type") == "result":
            result = event
        message = event.get("message")
        if event.get("type") != "assistant" or not isinstance(message, dict):
            continue
        if message.get("model") not in (None, "<synthetic>"):
            models.add(message["model"])
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("name") == "Skill":
                skills.append(str((block.get("input") or {}).get("skill", "")))
    start = next((e for e in events if e.get("subtype") == "init"), {})
    return {
        "result": result,
        "models": sorted(models),
        "skills_used": sorted({s.split(":")[-1] for s in skills if s.startswith(f"{PLUGIN}:")}),
        "skills_offered": sum(str(s).startswith(f"{PLUGIN}:") for s in start.get("skills") or []),
        "claude_version": start.get("claude_code_version"),
    }


def _same_model(asked: str, used: str) -> bool:
    return used == asked or re.fullmatch(re.escape(asked) + r"-\d{8}", used) is not None


def problem_with(run: dict, arm: str, settings: Settings) -> str | None:
    """A reason why a run says nothing about the skills, or None if it counts."""
    result = run["result"]
    if run["stopped"] is None and result is None:
        return "claude ended without a result"
    if result and (result.get("api_error_status") or result.get("terminal_reason") == "api_error"):
        return f"API error: {str(result.get('result'))[:200]}"
    other = [m for m in run["models"] if not _same_model(settings.model, m)]
    if other:
        return f"another model answered: {', '.join(other)}"
    if not run["models"] and run["stopped"] is None:
        return "no model answered"
    if arm == "with" and not run["skills_offered"]:
        return "the skills were not loaded"
    if arm == "without" and run["skills_offered"]:
        return "the skills were loaded in the run without skills"
    if run["saw_evaluation"]:
        return "the agent opened the evaluation files"
    return None


def run_agent(
    case: Case, arm: str, settings: Settings, claude: str, folder: Path, plugin: Path
) -> tuple[dict, Path]:
    workspace, home = folder / "fieldnotes", folder / "home"
    home.mkdir(parents=True)
    make_workspace(case, workspace)
    args = command(claude, case.prompt, settings, plugin if arm == "with" else None)
    started, stopped = time.monotonic(), None
    # Files instead of pipes: a Gradle daemon started by the agent would keep a pipe open.
    with (folder / "events.jsonl").open("w+") as out, (folder / "errors.txt").open("w+") as err:
        process = subprocess.Popen(
            args, cwd=workspace, env=agent_environment(home), stdin=subprocess.DEVNULL,
            stdout=out, stderr=err, start_new_session=True,
        )  # fmt: skip
        try:
            process.wait(timeout=settings.minutes_per_run * 60)
        except subprocess.TimeoutExpired:
            stopped = "time"
        except BaseException:
            stop_group(process)
            raise
        stop_group(process)
    seconds = round(time.monotonic() - started, 1)
    text = (folder / "events.jsonl").read_text(encoding="utf-8", errors="replace")
    run = read_transcript(text.splitlines())
    if run["result"] and run["result"].get("subtype") == "error_max_budget_usd":
        stopped = "budget"
    run.update(stopped=stopped, seconds=seconds, saw_evaluation=str(CASES) in text)
    return run, workspace


def run_one(
    case: Case, arm: str, repeat: int, settings: Settings, claude: str, plugin: Path, output: Path
) -> dict:
    folder = Path(tempfile.mkdtemp(prefix="fieldnotes-"))
    try:
        run, workspace = run_agent(case, arm, settings, claude, folder, plugin)
        result = run.pop("result")
        cost = (result or {}).get("total_cost_usd")
        record = {
            "case": case.id, "arm": arm, "repeat": repeat, "status": "graded",
            # Unknown cost, for example after a time-out: count the most it can have been.
            "cost_usd": settings.max_usd_per_run if cost is None else cost,
            "cost_known": cost is not None,
            "turns": (result or {}).get("num_turns"),
            "usage": (result or {}).get("usage"),
            **run,
        }  # fmt: skip
        problem = problem_with({**run, "result": result}, arm, settings)
        if problem:
            record.update(status="invalid", problem=problem)
        else:
            try:
                home = folder / "home"
                record["grade"] = grade(case, workspace, build_environment(home)).to_dict()
            except GradingError as error:
                record.update(status="invalid", problem=str(error))
        keep = output / "runs" / f"{case.id}-{arm}-{repeat}-{time.time_ns()}"
        keep.mkdir(parents=True)
        for name in ("events.jsonl", "errors.txt"):
            shutil.copyfile(folder / name, keep / name)
        patch = subprocess.run(
            "git add -A -N . && git diff HEAD", shell=True, cwd=workspace, capture_output=True
        )
        (keep / "changes.patch").write_bytes(patch.stdout)
        record["files"] = keep.relative_to(output).as_posix()
        return record
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def read_records(output: Path) -> list[dict]:
    file = output / "results.jsonl"
    if not file.is_file():
        return []
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line]


def _append(output: Path, record: dict) -> None:
    with (output / "results.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(record) + "\n")


def experiment(settings: Settings, cases: list[Case]) -> dict:
    """Everything that must stay the same for results to be comparable."""
    fixed = {k: v for k, v in asdict(settings).items() if k != "repeats"}
    return {
        **fixed,
        "cases": [c.id for c in cases],
        "tasks_hash": tree_hash(FIXTURE, *(c.path for c in cases)),
        "skills_hash": tree_hash(REPO / "suite" / "skills"),
    }


def schedule(cases: list[Case], settings: Settings) -> list[tuple[Case, str, int]]:
    """Both arms of a pair run next to each other, in random order."""
    rng = random.Random(settings.seed)
    plan = []
    for repeat in range(settings.repeats):
        for case in rng.sample(cases, len(cases)):
            plan += [(case, arm, repeat) for arm in rng.sample(ARMS, 2)]
    return plan


def run_experiment(
    cases: list[Case], settings: Settings, budget_usd: float, output: Path,
    claude: str = "claude", parallel: int = 1, log=print, attempts: int = 3,
) -> list[dict]:  # fmt: skip
    """Run what is missing in `output`. A run starts only if its limit still fits the budget."""
    output.mkdir(parents=True, exist_ok=True)
    details = output / "experiment.json"
    wanted = experiment(settings, cases)
    if details.is_file():
        if json.loads(details.read_text(encoding="utf-8")) != wanted:
            raise ValueError(f"{output} holds results with other settings, tasks or skills")
    else:
        details.write_text(json.dumps(wanted, indent=2) + "\n", encoding="utf-8")

    started = output / "started"
    started.mkdir(exist_ok=True)
    for file in sorted(started.iterdir()):
        # The program ended during this run, so its cost is unknown: count the most it can be.
        _append(output, {**json.loads(file.read_text(encoding="utf-8")), "status": "invalid",
                         "problem": "interrupted", "cost_usd": settings.max_usd_per_run,
                         "cost_known": False, "seconds": 0})  # fmt: skip
        file.unlink()
    records = read_records(output)
    earlier = len(records)
    lock = threading.Lock()

    def todo() -> list[tuple[Case, str, int]]:
        left = []
        for case, arm, repeat in schedule(cases, settings):
            tried = [
                r["status"] for r in records
                if (r["case"], r["arm"], r["repeat"]) == (case.id, arm, repeat)
            ]  # fmt: skip
            if "graded" not in tried and len(tried) < attempts:
                left.append((case, arm, repeat))
        return left

    with tempfile.TemporaryDirectory(prefix="skills-") as temporary:
        plugin = Path(temporary, "plugin")
        make_plugin(plugin)

        def work(item: tuple[Case, str, int]) -> None:
            case, arm, repeat = item
            marker = started / f"{case.id}-{arm}-{repeat}"
            marker.write_text(json.dumps({"case": case.id, "arm": arm, "repeat": repeat}))
            record = run_one(*item, settings, claude, plugin, output)
            with lock:
                records.append(record)
                _append(output, record)
                marker.unlink()
            state = record.get("problem") or ("pass" if record["grade"]["passed"] else "fail")
            log(f"{record['case']} {record['arm']} #{record['repeat'] + 1}: "
                f"{state[:200]} (${record['cost_usd']:.2f}, "
                f"{record['seconds']:.0f} s)")  # fmt: skip

        with ThreadPoolExecutor(max_workers=parallel) as pool:
            running: dict = {}
            while True:
                with lock:
                    spent = sum(r["cost_usd"] for r in records)
                    invalid_streak = [r["status"] for r in records[earlier:][-3:]] == [
                        "invalid"
                    ] * 3
                active = {(c.id, a, r) for c, a, r in running.values()}
                waiting = [i for i in todo() if (i[0].id, i[1], i[2]) not in active]
                reserved = settings.max_usd_per_run * len(running)
                fits = spent + reserved + settings.max_usd_per_run <= budget_usd + 1e-9
                if waiting and fits and not invalid_streak and len(running) < parallel:
                    running[pool.submit(work, waiting[0])] = waiting[0]
                    continue
                if not running:
                    if waiting and invalid_streak:
                        log("Stopped: three runs in a row were invalid. See results.jsonl.")
                    elif waiting:
                        log(f"Stopped: the next run could exceed the budget of ${budget_usd:.2f}.")
                    break
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    del running[future]
                    future.result()
    return records


def clean_environment_note(env: Mapping[str, str] = os.environ) -> str | None:
    if not any(env.get(name) for name in CREDENTIALS):
        return "Set ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN. Runs use an empty home folder."
    return None
