"""Contract tests for CLI/MCP parity, exit codes, and malformed request handling (#13)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from aea.cli import main as cli_main
from aea.mcp_server import handle_request


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# App\n", encoding="utf-8")
    gw = repo / "gradlew"
    gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gw.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_cli_gate_run_all_and_invalid_deliver(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    assert cli_main(["--repo", str(tmp_path), "gate", "run", "--all"]) == 0
    assert cli_main(["--repo", str(tmp_path), "gate", "all"]) == 0
    assert cli_main(["--repo", str(tmp_path), "deliver", "run-20261225-000000-abcdef"]) == 1
    assert (
        cli_main(
            [
                "--repo",
                str(tmp_path),
                "submit",
                "run-20261225-000000-abcdef",
                "--stage",
                "deliver",
            ]
        )
        == 1
    )


def test_mcp_malformed_requests_and_review_rejection(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    # Malformed request & unknown method
    bad = handle_request("not-a-dict", tmp_path)
    assert bad is not None and bad["error"]["code"] == -32600

    unknown = handle_request({"jsonrpc": "2.0", "id": 1, "method": "nope"}, tmp_path)
    assert unknown is not None and unknown["error"]["code"] == -32601

    missing_arg = handle_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "aea_status"}},
        tmp_path,
    )
    assert missing_arg is not None and missing_arg["result"]["isError"] is True

    # Start -> understand -> implement -> verify -> review(request_changes) via MCP
    start_resp = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "aea_start", "arguments": {"task": "Fix", "size": "trivial"}},
        },
        tmp_path,
    )
    assert start_resp is not None
    run_id = json.loads(start_resp["result"]["content"][0]["text"])["run_id"]

    for stage in ("understand", "implement", "verify"):
        handle_request(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "aea_submit", "arguments": {"run_id": run_id, "stage": stage}},
            },
            tmp_path,
        )

    review_md = tmp_path / "review.md"
    review_md.write_text("Needs fix\n", encoding="utf-8")
    rej = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "aea_submit",
                "arguments": {
                    "run_id": run_id,
                    "stage": "review",
                    "artifact": str(review_md),
                    "verdict": "request_changes",
                },
            },
        },
        tmp_path,
    )
    assert rej is not None
    payload = json.loads(rej["result"]["content"][0]["text"])
    assert payload["current_stage"] == "implement"
