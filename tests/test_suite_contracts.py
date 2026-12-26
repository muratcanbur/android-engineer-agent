"""Contract checks ensuring canonical suite skills/agents match real CLI & MCP (#54)."""

from __future__ import annotations

import re
from pathlib import Path

from aea.adapters import export_target
from aea.mcp_server import TOOLS

SUITE_DIR = Path(__file__).resolve().parent.parent / "suite"

PHANTOM_TOOLS = (
    "gradle_run",
    "gate_run",
    "app_launch",
    "device_logcat",
    "device_ui",
    "device_screenshot",
    "device_input",
)


def test_suite_contains_no_phantom_tools_or_mismatched_verdicts() -> None:
    md_files = sorted(SUITE_DIR.rglob("*.md"))
    assert md_files, "Expected canonical suite markdown files"

    real_mcp_tools = {t["name"] for t in TOOLS}
    for path in md_files:
        text = path.read_text(encoding="utf-8")
        for phantom in PHANTOM_TOOLS:
            assert not re.search(rf"(?<![a-z0-9_]){re.escape(phantom)}(?![a-z0-9_])", text), (
                f"Phantom tool '{phantom}' referenced in {path}"
            )
        assert "changes_requested" not in text, (
            f"Mismatched verdict 'changes_requested' (expected 'request_changes') in {path}"
        )
        # Any backticked aea_* identifier must be an actual MCP tool
        for match in re.findall(r"`(aea_[a-z0-9_]+)`", text):
            assert match in real_mcp_tools, f"Unknown MCP tool '{match}' referenced in {path}"


def test_suite_does_not_instruct_agent_self_approval() -> None:
    guardrails = (SUITE_DIR / "rules" / "00-core-guardrails.md").read_text(encoding="utf-8")
    engineer = (SUITE_DIR / "skills" / "android-engineer" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    for name, text in (("00-core-guardrails.md", guardrails), ("android-engineer", engineer)):
        assert "Once the user confirms, run" not in text, f"Self-approval phrasing in {name}"
        assert "record it with `python3 -m aea approve" not in text, (
            f"Self-approval phrasing in {name}"
        )
        assert "human operator" in text.lower() or "interactive tty" in text.lower(), (
            f"Expected explicit human TTY operator boundary in {name}"
        )


def test_verifier_agent_matches_strict_verify_evidence_schema() -> None:
    verifier = (SUITE_DIR / "agents" / "aea-verifier.md").read_text(encoding="utf-8")
    assert "criteria_evidence" in verifier
    assert "spec_digest" in verifier
    assert "candidate_hash" in verifier
    assert "junit_test_ids" in verifier


def test_exported_runtimes_preserve_contract_alignment(tmp_path: Path) -> None:
    for target in ("claude", "codex", "antigravity"):
        out = tmp_path / target
        export_target(target, out, suite_dir=SUITE_DIR)
        for md in out.rglob("*.md"):
            content = md.read_text(encoding="utf-8")
            for phantom in PHANTOM_TOOLS:
                assert not re.search(
                    rf"(?<![a-z0-9_]){re.escape(phantom)}(?![a-z0-9_])", content
                ), f"Phantom '{phantom}' leaked into {target}: {md}"
            assert "changes_requested" not in content
