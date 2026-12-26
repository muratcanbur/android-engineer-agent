"""Tests for optional stdio MCP server."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from aea.mcp_server import handle_request


def test_mcp_initialize_and_tools_list(tmp_path: Path) -> None:
    init_resp = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, tmp_path)
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "android-engineer-agent"

    tools_resp = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, tmp_path)
    assert tools_resp is not None
    names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert {"aea_start", "aea_submit", "aea_gate_run", "aea_review_packet", "aea_deliver"} <= names


def test_mcp_gate_run(tmp_path: Path) -> None:
    identity = ["-c", "user.name=AEA Test", "-c", "user.email=aea@example.com"]
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", *identity, "commit", "-q", "--allow-empty", "-m", "init"], cwd=tmp_path, check=True
    )
    resp = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "aea_gate_run", "arguments": {}},
        },
        tmp_path,
    )
    assert resp is not None
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert len(payload["gates"]) == 5
