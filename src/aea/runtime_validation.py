"""Runtime adapter validation and isolated end-to-end smoke helpers."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aea.installer import install_suite
from aea.mcp_server import handle_request
from aea.models import Stage, TaskSize
from aea.workflow import build_review_packet, deliver_run, start_run, submit_stage


@dataclass
class RuntimeSmokeResult:
    """Structured smoke validation result for a runtime adapter."""

    runtime: str
    cli_binary: str | None
    cli_version: str | None
    layout_valid: bool
    config_preserved: bool
    workflow_exercised: bool
    distinct_review_verified: bool
    gate_failure_verified: bool
    approval_boundary_verified: bool
    mcp_verified: bool
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(
            [
                self.layout_valid,
                self.config_preserved,
                self.workflow_exercised,
                self.distinct_review_verified,
                self.gate_failure_verified,
                self.approval_boundary_verified,
                self.mcp_verified,
            ]
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["passed"] = self.passed
        return data


def detect_cli_version(binary: str, args: list[str] | None = None) -> tuple[str | None, str | None]:
    """Return (binary_path, version_string) without invoking paid APIs."""
    path = shutil.which(binary)
    if not path:
        return None, None
    res = subprocess.run(
        [path, *(args or ["--version"])],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    ver = (res.stdout or res.stderr).strip().splitlines()[0] if (res.stdout or res.stderr) else None
    return path, ver


def _init_isolated_android_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "app" / "src" / "main" / "kotlin").mkdir(parents=True)
    (repo / "app" / "src" / "main" / "kotlin" / "Main.kt").write_text(
        "fun main() = println(\"ok\")\n", encoding="utf-8"
    )
    gradlew = repo / "gradlew"
    gradlew.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    gradlew.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True
    )


def run_runtime_smoke_suite(runtime: str, tmp_dir: Path) -> RuntimeSmokeResult:
    """Exercise install, config preservation, workflow, review, gates, and MCP on a fixture."""
    repo = tmp_dir / f"fixture-{runtime}"
    _init_isolated_android_git_repo(repo)

    # Pre-populate user config to verify non-destructive merge preservation
    if runtime == "claude":
        (repo / "CLAUDE.md").write_text("# Existing Team Notes\n", encoding="utf-8")
        (repo / ".claude").mkdir(parents=True, exist_ok=True)
        (repo / ".claude" / "settings.json").write_text(
            json.dumps({"permissions": {"allow": ["Bash(ls:*)"]}}) + "\n", encoding="utf-8"
        )
    elif runtime == "codex":
        (repo / "AGENTS.md").write_text("# Existing Codex Team Rules\n", encoding="utf-8")
        (repo / ".codex").mkdir(parents=True, exist_ok=True)
        (repo / ".codex" / "config.toml").write_text('model = "o3"\n', encoding="utf-8")
    elif runtime == "antigravity":
        (repo / "GEMINI.md").write_text("# Existing Gemini Rules\n", encoding="utf-8")

    install_suite(target=runtime, scope="project", project_dir=repo, on_conflict="merge")

    # 1. Verify layout and config preservation
    layout_valid = False
    config_preserved = False
    if runtime == "claude":
        layout_valid = (
            (repo / ".claude" / "skills" / "android-engineer" / "SKILL.md").is_file()
            and (repo / ".claude" / "agents" / "aea-reviewer.md").is_file()
            and (repo / ".claude" / "commands" / "feature-end-to-end.md").is_file()
            and (repo / ".claude" / "settings.json").is_file()
        )
        claude_text = (repo / "CLAUDE.md").read_text(encoding="utf-8")
        settings = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))
        config_preserved = (
            "Existing Team Notes" in claude_text
            and settings.get("permissions", {}).get("allow") == ["Bash(ls:*)"]
            and "hooks" in settings
        )
    elif runtime == "codex":
        layout_valid = (
            (repo / ".agents" / "skills" / "android-engineer" / "SKILL.md").is_file()
            and (repo / ".codex" / "workflows" / "feature-end-to-end.md").is_file()
            and (repo / ".codex" / "config.toml").is_file()
        )
        agents_text = (repo / "AGENTS.md").read_text(encoding="utf-8")
        toml_text = (repo / ".codex" / "config.toml").read_text(encoding="utf-8")
        config_preserved = (
            "Existing Codex Team Rules" in agents_text and 'model = "o3"' in toml_text
        )
    elif runtime == "antigravity":
        layout_valid = (
            (repo / ".agents" / "skills" / "android-engineer" / "SKILL.md").is_file()
            and (repo / ".agents" / "workflows" / "feature-end-to-end.md").is_file()
            and (repo / ".agents" / "rules").is_dir()
            and (repo / "agents" / "aea-reviewer.md").is_file()
            and (repo / "plugin.json").is_file()
        )
        gemini_text = (repo / "GEMINI.md").read_text(encoding="utf-8")
        config_preserved = "Existing Gemini Rules" in gemini_text

    # 2. Verify MCP contract
    mcp_init = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, repo)
    mcp_list = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, repo)
    mcp_approve = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "aea_approve", "arguments": {"run_id": "missing"}},
        },
        repo,
    )
    mcp_verified = (
        mcp_init is not None
        and "serverInfo" in mcp_init.get("result", {})
        and mcp_list is not None
        and any(t["name"] == "aea_project_profile" for t in mcp_list["result"]["tools"])
        and mcp_approve is not None
        and mcp_approve["result"]["isError"] is True
    )
    approval_boundary_verified = bool(mcp_approve and mcp_approve["result"]["isError"])

    # 3. Exercise workflow, gate failure, distinct review, and delivery
    state = start_run(
        task=f"Smoke test {runtime}",
        repo_path=repo,
        size=TaskSize.TRIVIAL,
        use_worktree=True,
        on_dirty_baseline="ignore",
    )
    understand_art = tmp_dir / f"understand-{runtime}.md"
    understand_art.write_text("# Understand\nTrivial smoke task.\n", encoding="utf-8")
    state, _ = submit_stage(repo, state.run_id, Stage.UNDERSTAND, artifact_path=understand_art)

    wt = Path(state.worktree_path)
    (wt / "app" / "src" / "main" / "kotlin" / "Feature.kt").write_text(
        'val token = "ghp_1234567890abcdef123456"\n', encoding="utf-8"
    )
    state, fail_results = submit_stage(repo, state.run_id, Stage.IMPLEMENT)
    gate_failure_verified = not all(r.passed for r in fail_results)

    # Fix secret and re-submit IMPLEMENT -> VERIFY -> REVIEW -> DELIVER
    (wt / "app" / "src" / "main" / "kotlin" / "Feature.kt").write_text(
        "fun feature() = 42\n", encoding="utf-8"
    )
    state, _ = submit_stage(repo, state.run_id, Stage.IMPLEMENT)
    state, _ = submit_stage(repo, state.run_id, Stage.VERIFY)
    packet = build_review_packet(repo, state.run_id)
    distinct_review_verified = bool(packet.get("candidate_hash") and "diff" in packet)
    review_art = tmp_dir / f"review-{runtime}.md"
    review_art.write_text("# Independent Review\nApproved.\n", encoding="utf-8")
    state, _ = submit_stage(
        repo,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_art,
        review_verdict="approve",
    )
    delivered = deliver_run(repo, state.run_id)
    workflow_exercised = delivered.status.value == "completed"

    binary_map = {"claude": "claude", "codex": "codex", "antigravity": "agy"}
    cli_bin, cli_ver = detect_cli_version(binary_map[runtime])

    return RuntimeSmokeResult(
        runtime=runtime,
        cli_binary=cli_bin,
        cli_version=cli_ver,
        layout_valid=layout_valid,
        config_preserved=config_preserved,
        workflow_exercised=workflow_exercised,
        distinct_review_verified=distinct_review_verified,
        gate_failure_verified=gate_failure_verified,
        approval_boundary_verified=approval_boundary_verified,
        mcp_verified=mcp_verified,
        details={"run_id": state.run_id, "candidate_hash": packet.get("candidate_hash")},
    )
