"""Check the current changes with one command, without starting a run."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aea.config import CONFIG_PATH, ConfigError, read_at_commit
from aea.gates import run_check_gates
from aea.models import GateResult
from aea.snapshot import capture_snapshot, repository_root, resolve_base, resolve_git_identity

# Statuses from worst to best, with the exit code of `aea verify`.
EXIT_CODES = {"failed": 1, "approval_required": 2, "incomplete": 3, "passed": 0, "no_changes": 0}


@dataclass
class VerifyResult:
    status: str
    base: str
    base_sha: str
    changed_files: list[str] = field(default_factory=list)
    gates: list[GateResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.status]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "base": self.base,
            "base_sha": self.base_sha,
            "changed_files": self.changed_files,
            "gates": [g.to_dict() for g in self.gates],
            "notes": self.notes,
        }

    def to_text(self) -> str:
        lines = [
            f"Result: {self.status.replace('_', ' ')}",
            f"Compared with {self.base} ({self.base_sha[:12]}): "
            f"{len(self.changed_files)} changed file(s)",
        ]
        for gate in self.gates:
            lines.append(f"\n{gate.gate}: {gate.status.replace('_', ' ')}\n  {gate.summary}")
            for finding in (f for f in gate.findings if f.message != gate.summary):
                where = f"{finding.file}:{finding.line}" if finding.line else finding.file
                text = "\n    ".join(finding.message.strip().splitlines())
                lines.append(f"  - {finding.severity}: {f'{where}: ' if where else ''}{text}")
        if self.notes:
            lines.append("\nNotes:")
            lines.extend(f"  - {note}" for note in self.notes)
        return "\n".join(lines)


def _overall_status(gates: list[GateResult]) -> str:
    by_name = {g.gate: g for g in gates}
    safety_stopped = not (by_name["authority"].passed and by_name["security"].passed)
    found = {"passed"}
    for gate in gates:
        if gate.passed or (gate.gate == "gradle" and safety_stopped):
            continue  # Gradle was not started; the safety gate says why.
        if gate.status == "approval_required":
            found.add("approval_required")
        elif gate.status in ("incomplete", "unavailable"):
            found.add("incomplete")
        else:
            found.add("failed")
    return next(status for status in EXIT_CODES if status in found)


def _policy_notes(root: Path, base_sha: str) -> list[str]:
    notes = []
    for path in (CONFIG_PATH, ".aea/authority.yaml"):
        current = root / path
        now = current.read_bytes() if current.is_file() else None
        if now != read_at_commit(root, base_sha, path):
            effect = "The settings from the base were used." if path == CONFIG_PATH else ""
            notes.append(f"{path} differs from the base of this change. {effect}".strip())
    return notes


def verify_changes(
    repo: Path,
    base: str | None = None,
    approvals: list[str] | None = None,
    with_device: bool = False,
) -> VerifyResult:
    """Run the safety checks and the Gradle tasks that the current changes need."""
    root = repository_root(repo)
    base_name, base_sha, is_fallback = resolve_base(root, base)
    _, identity = resolve_git_identity(root)
    snapshot = capture_snapshot(root, base_sha, identity)
    result = VerifyResult("no_changes", base_name, base_sha, list(snapshot.changed_files))
    try:
        result.notes = _policy_notes(root, base_sha)
    except (ConfigError, OSError) as exc:
        result.notes = [str(exc)]
    if is_fallback:
        result.notes.append(
            "No default branch was found, so only uncommitted changes were checked. "
            "Use --base to compare with a branch."
        )
    if not snapshot.changed_files:
        if is_fallback:
            result.status = "incomplete"
        return result

    here = repo.resolve()
    subpath = here.relative_to(root).as_posix() if (here / "gradlew").exists() else ""
    result.gates = run_check_gates(
        root,
        approvals=approvals,
        with_device=with_device,
        snapshot=snapshot,
        project_subpath="" if subpath == "." else subpath,
    )
    result.status = _overall_status(result.gates)
    if capture_snapshot(root, base_sha, identity).tree_sha != snapshot.tree_sha:
        result.notes.append(
            "Files changed while the checks ran. The result describes the earlier state."
        )
    return result
