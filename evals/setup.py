"""Prepare an isolated temporary Android repository for an evaluation run."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

from aea.installer import install_suite

EVALS_DIR = Path(__file__).resolve().parent
DEFAULT_FIXTURE = EVALS_DIR / "fixtures" / "sample-app"


def prepare_eval_workspace(
    task_path: Path,
    target: str,
    output_dir: Path | None = None,
    fixture_dir: Path = DEFAULT_FIXTURE,
) -> dict[str, str]:
    """Copy sample-app fixture into an isolated git repo and install aea."""
    task_data = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    dest = (
        output_dir.resolve()
        if output_dir is not None
        else Path(tempfile.mkdtemp(prefix=f"aea-eval-{task_data['id']}-{target}-"))
    )
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"Output directory is not empty: {dest}")

    shutil.copytree(fixture_dir, dest, dirs_exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=dest, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "eval@aea.local"], cwd=dest, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Eval"], cwd=dest, check=True)

    install_suite(target=target, scope="project", project_dir=dest)
    subprocess.run(["git", "add", "-A"], cwd=dest, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", f"eval baseline ({target})"],
        cwd=dest,
        check=True,
        capture_output=True,
    )

    return {
        "task_id": str(task_data["id"]),
        "target": target,
        "repo_path": str(dest),
        "prompt": str(task_data["prompt"]).strip(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare an isolated eval workspace.")
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument(
        "--target",
        choices=["antigravity", "claude", "codex", "all"],
        required=True,
    )
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    info = prepare_eval_workspace(args.task, args.target, output_dir=args.out)
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
