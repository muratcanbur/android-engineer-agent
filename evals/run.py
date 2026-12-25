"""Cross-platform eval runner and Markdown/JSON scorecard generator."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from evals.grade import grade_run
from evals.setup import EVALS_DIR, prepare_eval_workspace

DriverFn = Callable[[Path, str, int], str | None]


@dataclass
class RunEntry:
    task_id: str
    target: str
    status: str  # "graded" | "skipped" | "error"
    passed: bool | None = None
    run_id: str | None = None
    detail: str = ""


def _latest_run_id(repo_path: Path) -> str | None:
    runs_dir = repo_path / ".aea" / "runs"
    if not runs_dir.exists():
        return None
    dirs = sorted((d for d in runs_dir.iterdir() if d.is_dir()), key=lambda p: p.name)
    return dirs[-1].name if dirs else None


def _claude_driver(repo_path: Path, prompt: str, timeout: int) -> str | None:
    if not shutil.which("claude"):
        return None
    subprocess.run(
        ["claude", "-p", prompt],
        cwd=repo_path,
        timeout=timeout,
        check=False,
        capture_output=True,
        text=True,
    )
    return _latest_run_id(repo_path)


def _codex_driver(repo_path: Path, prompt: str, timeout: int) -> str | None:
    if not shutil.which("codex"):
        return None
    subprocess.run(
        ["codex", "exec", prompt],
        cwd=repo_path,
        timeout=timeout,
        check=False,
        capture_output=True,
        text=True,
    )
    return _latest_run_id(repo_path)


DEFAULT_DRIVERS: dict[str, DriverFn] = {
    "claude": _claude_driver,
    "codex": _codex_driver,
}


def render_scorecard_markdown(entries: list[RunEntry], generated_at: str) -> str:
    """Render a side-by-side Markdown scorecard from eval run entries."""
    lines = [
        f"# Android Engineer Agent Eval Scorecard ({generated_at})",
        "",
        "| Task | Target | Status | Passed | Run ID | Detail |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for e in entries:
        passed_str = "-" if e.passed is None else ("PASS" if e.passed else "FAIL")
        lines.append(
            f"| `{e.task_id}` | `{e.target}` | `{e.status}` | {passed_str} "
            f"| `{e.run_id or '-'}` | {e.detail} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_eval_suite(
    tasks_dir: Path = EVALS_DIR / "tasks",
    targets: tuple[str, ...] = ("antigravity", "claude", "codex"),
    results_dir: Path = EVALS_DIR / "results",
    drivers: dict[str, DriverFn] | None = None,
    timeout: int = 300,
    run_gradle_grader: bool = False,
) -> tuple[list[RunEntry], Path, Path]:
    """Run all tasks across targets and write Markdown + JSON scorecards."""
    active_drivers = drivers if drivers is not None else DEFAULT_DRIVERS
    task_files = sorted(tasks_dir.glob("*.yaml"))
    entries: list[RunEntry] = []

    for task_file in task_files:
        for target in targets:
            info = prepare_eval_workspace(task_file, target=target)
            repo_path = Path(info["repo_path"])
            driver = active_drivers.get(target)
            if driver is None:
                entries.append(
                    RunEntry(
                        task_id=info["task_id"],
                        target=target,
                        status="skipped",
                        detail=f"No headless driver configured for '{target}'.",
                    )
                )
                continue

            if target in ("claude", "codex") and drivers is None and not shutil.which(target):
                entries.append(
                    RunEntry(
                        task_id=info["task_id"],
                        target=target,
                        status="skipped",
                        detail=f"'{target}' CLI not installed on host; skipped.",
                    )
                )
                continue

            try:
                run_id = driver(repo_path, info["prompt"], timeout)
                if not run_id:
                    entries.append(
                        RunEntry(
                            task_id=info["task_id"],
                            target=target,
                            status="error",
                            detail="Driver completed without creating an .aea run.",
                        )
                    )
                    continue
                score = grade_run(
                    repo_path,
                    run_id,
                    task_file,
                    run_gradle_grader=run_gradle_grader,
                )
                entries.append(
                    RunEntry(
                        task_id=info["task_id"],
                        target=target,
                        status="graded",
                        passed=score.passed,
                        run_id=run_id,
                        detail="; ".join(score.reasons) if score.reasons else "All checks passed.",
                    )
                )
            except Exception as exc:  # noqa: BLE001
                entries.append(
                    RunEntry(
                        task_id=info["task_id"],
                        target=target,
                        status="error",
                        detail=str(exc),
                    )
                )

    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    md_path = results_dir / f"{stamp}.md"
    json_path = results_dir / f"{stamp}.json"
    md_path.write_text(render_scorecard_markdown(entries, stamp), encoding="utf-8")
    json_path.write_text(
        json.dumps([asdict(e) for e in entries], indent=2) + "\n",
        encoding="utf-8",
    )
    return entries, md_path, json_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run cross-platform eval suite.")
    parser.add_argument(
        "--targets",
        nargs="+",
        default=["antigravity", "claude", "codex"],
        choices=["antigravity", "claude", "codex"],
    )
    parser.add_argument("--tasks-dir", type=Path, default=EVALS_DIR / "tasks")
    parser.add_argument("--results-dir", type=Path, default=EVALS_DIR / "results")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--run-gradle-grader", action="store_true")
    args = parser.parse_args(argv)

    entries, md_path, json_path = run_eval_suite(
        tasks_dir=args.tasks_dir,
        targets=tuple(args.targets),
        results_dir=args.results_dir,
        timeout=args.timeout,
        run_gradle_grader=args.run_gradle_grader,
    )
    print(json.dumps({"entries": len(entries), "markdown": str(md_path), "json": str(json_path)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
