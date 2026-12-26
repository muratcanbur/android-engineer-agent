"""Skills must stand alone and name only tools, commands and files that exist."""

from __future__ import annotations

import json
import re
import shlex
import tomllib
from pathlib import Path

import pytest
import yaml

from aea.cli import build_parser
from aea.installer import install_suite, uninstall_suite
from aea.mcp_server import TOOLS

ROOT = Path(__file__).resolve().parent.parent
SKILLS = sorted(p.parent for p in (ROOT / "suite" / "skills").glob("*/SKILL.md"))
AGENTS = {p.stem for p in (ROOT / "suite" / "agents").glob("*.md")}
DOCS = sorted((ROOT / "suite").rglob("*.md"))
MCP_TOOLS = {t["name"] for t in TOOLS}

# snake_case words in backticks that are not tools: fields, statuses and wildcards.
KNOWN_WORDS = {
    "approval_required",
    "candidate_hash",
    "criteria_evidence",
    "junit_test_ids",
    "manual_exception",
    "request_changes",
    "run_id",
    "spec_digest",
    "task_evidences",
    "worktree_path",
}
SKILL_LIKE = re.compile(r"(?:aea|android|gradle|jetpack|kotlin)(?:-[a-z]+)+")


def code_spans(text: str) -> list[str]:
    blocks = re.findall(r"```\w*\n(.*?)```", text, re.DOTALL)
    inline = re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.DOTALL))
    return [line.strip() for block in blocks for line in block.splitlines()] + inline


def aea_commands(text: str) -> list[str]:
    spans = (re.sub(r"^\s*python3 -m aea\b", "aea", span) for span in code_spans(text))
    return [span for span in spans if re.match(r"aea\s", span)]


def problems(text: str) -> list[str]:
    """Names in a document that do not exist."""
    found = []
    names = {p.name for p in SKILLS} | AGENTS | {"android-engineer-agent"}
    short_tools = {name.removeprefix("aea_") for name in MCP_TOOLS}
    for span in code_spans(text):
        if re.fullmatch(r"[a-z]+(?:_[a-z]+)+", span) and span not in MCP_TOOLS | KNOWN_WORDS:
            hint = " (missing the aea_ prefix)" if span in short_tools else ""
            found.append(f"unknown tool or word: {span}{hint}")
        if SKILL_LIKE.fullmatch(span) and span not in names:
            found.append(f"unknown skill or agent: {span}")
    for command in aea_commands(text):
        if command == "aea --help":
            continue
        # Fill in the placeholders: <a|b> becomes a, <path> becomes "path", [...] is optional.
        concrete = re.sub(r"<([^>|]+)[^>]*>", lambda m: m[1].replace(" ", "-"), command)
        concrete = re.sub(r"[\[\]]|\.\.\.", "", concrete).replace("--stage stage", "--stage spec")
        try:
            build_parser().parse_args(shlex.split(concrete)[1:])
        except SystemExit:
            found.append(f"invalid command: {command}")
    return found


@pytest.mark.parametrize("path", DOCS, ids=lambda p: str(p.relative_to(ROOT / "suite")))
def test_documents_name_only_things_that_exist(path: Path) -> None:
    assert problems(path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "text",
    [
        "Check with `authority_check`.",
        "Call `project_modules`.",
        "Use `android-magic`.",
        "Run `aea verify`.",
        "```bash\npython3 -m aea submit <run_id> --stage ship\n```",
        "`aea gate lint`",
    ],
)
def test_the_check_itself_catches_unknown_names(text: str) -> None:
    assert problems(text)


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_skill_is_well_formed(skill: Path) -> None:
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    meta = yaml.safe_load(text.split("---\n")[1])
    assert meta["name"] == skill.name
    assert "Use when" in meta["description"] or "Use at" in meta["description"] or (
        "Use whenever" in meta["description"]
    )
    assert len(meta["description"]) <= 1024
    assert len(text.splitlines()) < 500

    links = set(re.findall(r"\]\((?!https?:)([^)#]+)\)", text))
    assert all((skill / link).is_file() for link in links)
    extra = {p.relative_to(skill).as_posix() for p in skill.rglob("*") if p.is_file()}
    assert extra - {"SKILL.md"} == links, "every extra file must be linked from SKILL.md"


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_skill_works_without_aea(skill: Path) -> None:
    for path in skill.rglob("*.md"):
        for paragraph in re.split(r"\n\s*\n|\n(?=\s*(?:- |\d+\. ))", path.read_text("utf-8")):
            uses_aea = re.search(r"\baea\b(?!-runs)|\baea_", paragraph)
            if uses_aea and path.name != "aea-runs.md":
                optional = re.search(r"`aea` is\s+installed|With the `aea`", paragraph)
                assert optional, f"{path}: aea is not optional here:\n{paragraph}"


def test_plugin_manifests_match_the_package() -> None:
    def load(name: str) -> dict:
        return json.loads((ROOT / name).read_text(encoding="utf-8"))

    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    claude, codex = load(".claude-plugin/plugin.json"), load(".codex-plugin/plugin.json")
    assert claude["version"] == codex["version"] == version
    for folder in (*claude["skills"], codex["skills"]):
        assert (ROOT / folder / "android-engineer" / "SKILL.md").is_file()
    for market in (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
        assert [p["name"] for p in load(market)["plugins"]] == [claude["name"]] == [codex["name"]]


def files_in(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_skills_only_install_adds_nothing_else(tmp_path: Path) -> None:
    install_suite("all", project_dir=tmp_path, skills_only=True)
    installed = files_in(tmp_path) - {".aea/install-manifest.json"}
    assert ".claude/skills/android-engineer/references/feature.md" in installed
    assert all(f.startswith((".claude/skills/", ".agents/skills/")) for f in installed)
    uninstall_suite(project_dir=tmp_path)
    assert files_in(tmp_path) == set()

    install_suite("antigravity", scope="global", home_dir=tmp_path, skills_only=True)
    plugin = tmp_path / ".gemini/config/plugins/android-engineer-agent"
    assert {f.split("/")[0] for f in files_in(plugin)} == {".agents", "plugin.json", "skills"}


def test_skills_only_keeps_a_full_install(tmp_path: Path) -> None:
    install_suite("all", project_dir=tmp_path)
    before = files_in(tmp_path)
    install_suite("all", project_dir=tmp_path, skills_only=True)
    assert files_in(tmp_path) == before


def test_upgrade_removes_retired_files_but_not_the_users(tmp_path: Path) -> None:
    install_suite("claude", project_dir=tmp_path)
    commands = tmp_path / ".claude" / "commands"
    commands.mkdir()
    manifest = tmp_path / ".aea" / "install-manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    skill = tmp_path / ".claude" / "skills" / "kotlin" / "SKILL.md"
    for name in ("old.md", "edited.md", "mine.md"):
        (commands / name).write_bytes(skill.read_bytes())
        if name != "mine.md":
            data["managed_files"][str(commands / name)] = data["managed_files"][str(skill)]
    (commands / "edited.md").write_text("changed by the user\n", encoding="utf-8")
    manifest.write_text(json.dumps(data), encoding="utf-8")

    assert install_suite("claude", project_dir=tmp_path, dry_run=True)["retired"]
    assert (commands / "old.md").exists()
    result = install_suite("claude", project_dir=tmp_path)
    assert result["retired"] == [str(commands / "old.md")]
    assert {p.name for p in commands.iterdir()} == {"edited.md", "mine.md"}
