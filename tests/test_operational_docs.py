"""Verify documented operational commands against a clean representative project (#25)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from aea.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_APP = REPO_ROOT / "evals" / "fixtures" / "sample-app"


def test_documented_cli_commands_on_clean_project(
    tmp_path: Path, capsys
) -> None:
    proj = tmp_path / "sample-app"
    shutil.copytree(SAMPLE_APP, proj)

    assert (
        cli_main(
            [
                "install",
                "--target",
                "all",
                "--scope",
                "project",
                "--project-dir",
                str(proj),
                "--on-conflict",
                "merge",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert cli_main(["--repo", str(proj), "profile"]) == 0
    prof = json.loads(capsys.readouterr().out)
    assert prof["is_android_project"] is True

    assert cli_main(["--repo", str(proj), "modules"]) == 0
    mods = json.loads(capsys.readouterr().out)
    assert len(mods["modules"]) == 2

    assert cli_main(["--repo", str(proj), "conventions"]) == 0
    convs = json.loads(capsys.readouterr().out)
    assert len(convs["entries"]) >= 1

    assert cli_main(["uninstall", "--scope", "project", "--project-dir", str(proj)]) == 0
