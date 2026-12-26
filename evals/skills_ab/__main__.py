"""Command line: check the tasks, plan, run and report. Only `run --budget-usd` spends money."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from evals.skills_ab import report
from evals.skills_ab.cases import Case, load_cases, overlay, write_start
from evals.skills_ab.grading import grade
from evals.skills_ab.runner import (
    Settings,
    build_environment,
    clean_environment_note,
    read_records,
    run_experiment,
)

EFFORTS = ["low", "medium", "high", "xhigh", "max"]
EXPECTED = {"start": False, "tempting": False, "reference": True}


def check_case(case: Case, solution: str) -> tuple[bool, str]:
    """The right solution must pass. The start and the tempting wrong solution must not."""
    with tempfile.TemporaryDirectory(prefix="check-") as temporary:
        workspace = Path(temporary, "fieldnotes")
        write_start(case, workspace)
        if solution != "start":
            if not (case.path / solution).is_dir():
                return False, f"{case.id}: no {solution} solution"
            overlay(case.path / solution, workspace)
        result = grade(case, workspace, build_environment(Path(temporary)))
    correct = result.passed is EXPECTED[solution]
    if solution == "tempting":
        # It must fail because of its behaviour, not because it does not compile.
        correct = correct and not any("did not run" in f for f in result.failures)
    detail = "passes" if result.passed else "fails: " + "; ".join(result.failures)[:300]
    return correct, f"{'ok ' if correct else 'BAD'} {case.id} {solution} {detail}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.skills_ab", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="prove that the hidden tests work (free)")
    run = commands.add_parser("run", help="show the plan, or run it with --budget-usd (paid)")
    show = commands.add_parser("report", help="summarise the results (free)")
    for sub in (check, run):
        sub.add_argument("--case", nargs="+", metavar="ID")
        sub.add_argument("--parallel", type=int, default=1)
    run.add_argument("--model", required=True, help="for example claude-sonnet-5-6")
    run.add_argument("--effort", default="medium", choices=EFFORTS)
    run.add_argument("--repeats", type=int, default=1)
    run.add_argument("--max-usd-per-run", type=float, default=2.0)
    run.add_argument("--minutes-per-run", type=float, default=20)
    run.add_argument("--budget-usd", type=float, help="spend at most this much, in total")
    run.add_argument("--claude", default="claude", help="path of the claude command")
    for sub in (run, show):
        sub.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "report":
        records = read_records(args.output)
        if not records:
            print(f"No results in {args.output}", file=sys.stderr)
            return 1
        print(report.render(report.summarise(records), "Skills evaluation"))
        return 0

    try:
        cases = load_cases(args.case)
    except ValueError as error:
        parser.error(str(error))

    if args.command == "check":
        jobs = [(case, solution) for case in cases for solution in EXPECTED]
        with ThreadPoolExecutor(max_workers=args.parallel) as pool:
            results = []
            for correct, line in pool.map(lambda job: check_case(*job), jobs):
                print(line, flush=True)
                results.append(correct)
        return 0 if all(results) else 1

    if min(args.repeats, args.parallel) < 1 or min(args.max_usd_per_run, args.minutes_per_run) <= 0:
        parser.error("Repeats, parallel runs and limits must be positive")
    settings = Settings(
        args.model, args.effort, args.repeats, args.max_usd_per_run, args.minutes_per_run
    )
    try:
        costs = report.estimate(args.model, len(cases), args.repeats)
        print(
            f"{costs['runs']} runs. Rough estimate: ${costs['small']:.2f} to "
            f"${costs['large']:.2f}, "
            f"typically ${costs['typical']:.2f}. "
            f"Limit per run: ${args.max_usd_per_run:.2f}."
        )
    except ValueError as error:
        print(error)
    if args.budget_usd is None:
        print("Nothing was started. Add --budget-usd to run it; this costs money.")
        return 0
    missing = clean_environment_note()
    if not missing and not shutil.which(args.claude):
        missing = f"{args.claude} was not found."
    if missing:
        print(missing, file=sys.stderr)
        return 1
    try:
        records = run_experiment(
            cases, settings, args.budget_usd, args.output.resolve(), args.claude, args.parallel
        )
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print("\n" + report.render(report.summarise(records), "Skills evaluation"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
