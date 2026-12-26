"""Integration tests for layered conventions, code discovery, CLI, and MCP tools (#31)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aea.cli import main as cli_main
from aea.intelligence.conventions import discover_layered_conventions
from aea.intelligence.search import code_outline, find_references, find_symbols
from aea.mcp_server import handle_request

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_APP = REPO_ROOT / "evals" / "fixtures" / "sample-app"


def test_layered_conventions_precedence_and_trust(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("Root rules\n", encoding="utf-8")
    (tmp_path / ".editorconfig").write_text("root = true\n", encoding="utf-8")
    (tmp_path / "feature" / "home").mkdir(parents=True)
    (tmp_path / "feature" / "home" / "AGENTS.md").write_text("Home rules\n", encoding="utf-8")
    (tmp_path / "feature" / "other").mkdir(parents=True)
    (tmp_path / "feature" / "other" / "AGENTS.md").write_text("Other rules\n", encoding="utf-8")
    (tmp_path / "app" / "src" / "test" / "kotlin").mkdir(parents=True)
    (tmp_path / "app" / "src" / "test" / "kotlin" / "MainTest.kt").write_text(
        "class MainTest\n", encoding="utf-8"
    )

    scoped = discover_layered_conventions(tmp_path, target_path="feature/home/Screen.kt")
    paths = [e.path for e in scoped.entries]
    assert paths == ["AGENTS.md", ".editorconfig", "feature/home/AGENTS.md"]
    assert scoped.entries[-1].precedence > scoped.entries[1].precedence
    assert all(e.trust == "untrusted_repo_data" for e in scoped.entries)
    assert scoped.test_conventions["test_file_count"] == 1
    assert scoped.test_conventions["naming_styles"] == ["*Test"]


def test_code_discovery_and_path_traversal_guard(tmp_path: Path) -> None:
    (tmp_path / "app" / "src" / "main" / "kotlin").mkdir(parents=True)
    kt = tmp_path / "app" / "src" / "main" / "kotlin" / "HomeScreen.kt"
    kt.write_text(
        "@Composable\nfun HomeScreen() {\n    val vm = HomeViewModel()\n}\n",
        encoding="utf-8",
    )

    syms = find_symbols(tmp_path, annotation="Composable", path_prefix="app/")
    assert len(syms) == 1
    assert syms[0]["symbol"] == "HomeScreen"

    refs = find_references(tmp_path, query="HomeViewModel")
    assert len(refs) == 1
    assert refs[0]["line"] == 3

    outline = code_outline(tmp_path, "app/src/main/kotlin/HomeScreen.kt")
    assert outline["declarations"][0]["symbol"] == "HomeScreen"

    with pytest.raises(ValueError, match="escapes project root"):
        code_outline(tmp_path, "../outside.kt")


def test_cli_and_mcp_onboarding_tools_on_sample_app(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["--repo", str(SAMPLE_APP), "profile"]) == 0
    prof_out = json.loads(capsys.readouterr().out)
    assert prof_out["is_android_project"] is True

    assert cli_main(["--repo", str(SAMPLE_APP), "modules"]) == 0
    mod_out = json.loads(capsys.readouterr().out)
    assert [m["path"] for m in mod_out["modules"]] == [":app", ":core:data"]

    assert cli_main(["--repo", str(SAMPLE_APP), "conventions"]) == 0
    conv_out = json.loads(capsys.readouterr().out)
    assert any(e["path"] == "AGENTS.md" for e in conv_out["entries"])

    mcp_resp = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "aea_project_profile", "arguments": {}},
        },
        SAMPLE_APP,
    )
    assert mcp_resp is not None
    assert mcp_resp["result"]["isError"] is False
    mcp_payload = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert mcp_payload["is_android_project"] is True
