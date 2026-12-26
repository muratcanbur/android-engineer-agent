"""Regression tests for CLI/MCP structured errors and protocol semantics (#56)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from aea.mcp_server import handle_request


def test_mcp_ping_and_notification_semantics(tmp_path: Path) -> None:
    ping_resp = handle_request({"jsonrpc": "2.0", "id": 42, "method": "ping"}, tmp_path)
    assert ping_resp == {"jsonrpc": "2.0", "id": 42, "result": {}}

    # Unknown notification (no 'id') MUST NOT receive a response
    notif_resp = handle_request(
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
        tmp_path,
    )
    assert notif_resp is None

    # Request with 'id' for unknown method MUST return -32601
    unknown_req = handle_request({"jsonrpc": "2.0", "id": 7, "method": "unknown/method"}, tmp_path)
    assert unknown_req is not None
    assert unknown_req["error"]["code"] == -32601


def test_cli_failure_paths_return_structured_json_without_traceback(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    cases = [
        ["status", "missing-run"],
        ["review-packet", "missing-run"],
        ["impact", "--run-id", "missing-run"],
        ["code", "outline", "../outside.kt"],
    ]
    for args in cases:
        proc = subprocess.run(
            [sys.executable, "-m", "aea", "--repo", str(tmp_path), *args],
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0
        assert "Traceback (most recent call last)" not in proc.stderr
        assert "Traceback (most recent call last)" not in proc.stdout
        payload = json.loads(proc.stdout)
        assert "error" in payload
        assert payload.get("status") in ("error", "rejected")
