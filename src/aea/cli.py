"""Unified CLI entrypoint for `python3 -m aea`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from aea.adapters import export_target
from aea.gates import run_all_gates
from aea.gates.authority_gate import run_authority_gate
from aea.gates.conventions_gate import run_conventions_gate
from aea.gates.gradle_gate import run_gradle_gate
from aea.gates.security_gate import run_security_gate
from aea.gates.spec_gate import run_spec_gate
from aea.installer import install_suite, uninstall_suite
from aea.intelligence import (
    analyze_change_impact,
    code_outline,
    discover_layered_conventions,
    discover_module_graph,
    discover_project_profile,
    find_references,
    find_symbols,
)
from aea.mcp_server import run_stdio_mcp
from aea.models import Stage, TaskSize
from aea.snapshot import capture_snapshot, resolve_git_identity
from aea.verification.evidence import redact_secrets, redact_structure
from aea.verify import verify_changes
from aea.workflow import (
    approve_paths,
    build_review_packet,
    deliver_run,
    load_run,
    recover_run_state,
    resolve_trust_mode,
    start_run,
    submit_stage,
)


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aea",
        description="Android Engineer Agent — workflow, gates, and multi-platform suite.",
    )
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target repository path.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="Start a new spec-driven run.")
    p_start.add_argument("task", help="Task description.")
    p_start.add_argument(
        "--size",
        choices=[s.value for s in TaskSize],
        default=TaskSize.STANDARD.value,
    )
    p_start.add_argument(
        "--no-worktree",
        action="store_true",
        help="Run in-place without git worktree (requires --allow-in-place).",
    )
    p_start.add_argument(
        "--allow-in-place",
        action="store_true",
        help="Explicitly authorize in-place execution when --no-worktree is set.",
    )
    p_start.add_argument("--project-subpath", default=None, help="Nested Android subpath.")
    p_start.add_argument(
        "--on-dirty-baseline",
        choices=["fail", "ignore", "carry_over"],
        default="fail",
        help="How to handle uncommitted changes in source repository.",
    )

    p_status = sub.add_parser("status", help="Show run state.")
    p_status.add_argument("run_id")

    p_approve = sub.add_parser("approve", help="Record human approval (trusted operator TTY only).")
    p_approve.add_argument("run_id")
    p_approve.add_argument("--paths", nargs="*", help="Specific relative paths to approve.")
    p_approve.add_argument("--operator", default="operator", help="Operator identifier.")
    p_approve.add_argument("--attestation", default=None, help="External approval attestation.")

    p_submit = sub.add_parser("submit", help="Submit a stage and run its automated gates.")
    p_submit.add_argument("run_id")
    p_submit.add_argument("--stage", required=True, choices=[s.value for s in Stage])
    p_submit.add_argument("--artifact", type=Path, default=None)
    p_submit.add_argument("--verdict", choices=["approve", "request_changes"], default=None)
    p_submit.add_argument("--with-device", action="store_true")
    p_submit.add_argument(
        "--review-attestation", default=None, help="External review attestation."
    )

    p_gate = sub.add_parser("gate", help="Run automated gates directly.")
    p_gate.add_argument(
        "name",
        choices=["all", "run", "authority", "security", "conventions", "gradle", "spec"],
    )
    p_gate.add_argument("--all", dest="run_all", action="store_true")
    p_gate.add_argument("--with-device", action="store_true")
    p_gate.add_argument("--check-only", action="store_true")

    p_verify = sub.add_parser(
        "verify",
        help="Check the current changes: safety, conventions and the affected modules.",
        description="Exit codes: 0 passed or no changes, 1 failed, 2 needs approval, 3 incomplete.",
    )
    p_verify.add_argument(
        "--base", default=None, help="Branch or commit to compare with (default: default branch)."
    )
    p_verify.add_argument(
        "--approve",
        nargs="+",
        default=[],
        metavar="PATH",
        help="Approve changed files that need it (interactive terminal only).",
    )
    p_verify.add_argument("--with-device", action="store_true", help="Also run device tests.")
    p_verify.add_argument("--json", action="store_true", help="Print the full result as JSON.")

    p_hook = sub.add_parser("hook", help="Runtime hook entrypoints (fail-closed).")
    hook_sub = p_hook.add_subparsers(dest="hook_command", required=True)
    hook_sub.add_parser("pre-tool-use", help="Evaluate Claude Code PreToolUse JSON on stdin.")

    p_packet = sub.add_parser("review-packet", help="Output independent review packet JSON.")
    p_packet.add_argument("run_id")

    p_deliver = sub.add_parser("deliver", help="Commit on run branch and write report.md.")
    p_deliver.add_argument("run_id")
    p_deliver.add_argument("--message", default=None)

    p_recover = sub.add_parser(
        "recover",
        help="Validate and restore corrupted run state from state.json.bak.",
    )
    p_recover.add_argument("run_id")

    p_export = sub.add_parser("export", help="Export canonical suite to target platform(s).")
    p_export.add_argument(
        "--target",
        choices=["antigravity", "claude", "codex", "all"],
        default="all",
    )
    p_export.add_argument("--output", type=Path, default=Path("dist"))

    p_install = sub.add_parser("install", help="Install suite into a project or global config.")
    p_install.add_argument(
        "--target",
        choices=["antigravity", "claude", "codex", "all"],
        default="all",
    )
    p_install.add_argument("--scope", choices=["project", "global"], default="project")
    p_install.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_install.add_argument("--dry-run", action="store_true")
    p_install.add_argument(
        "--skills-only",
        action="store_true",
        help="Install only the skills: no agents, hooks, rules or policy files.",
    )
    p_install.add_argument(
        "--on-conflict",
        choices=["merge", "fail", "overwrite"],
        default="merge",
    )

    p_uninstall = sub.add_parser("uninstall", help="Safely uninstall AEA-managed files.")
    p_uninstall.add_argument("--scope", choices=["project", "global"], default="project")
    p_uninstall.add_argument("--project-dir", type=Path, default=Path.cwd())

    sub.add_parser("profile", help="Discover deterministic Android project profile (read-only).")
    sub.add_parser("modules", help="Discover module graph, variants, and build logic (read-only).")

    p_conv = sub.add_parser("conventions", help="Discover layered project conventions (read-only).")
    p_conv.add_argument("--path", default=None, help="Optional relative target path for scoping.")

    p_impact = sub.add_parser("impact", help="Analyze run-scoped change impact.")
    p_impact.add_argument("--run-id", default=None, help="Run ID to analyze.")

    p_code = sub.add_parser("code", help="Read-only Android code discovery tools.")
    code_sub = p_code.add_subparsers(dest="code_command", required=True)
    p_sym = code_sub.add_parser("symbols", help="Find Kotlin/Java symbols.")
    p_sym.add_argument("--annotation", default=None)
    p_sym.add_argument("--query", default=None)
    p_sym.add_argument("--path-prefix", default=None)
    p_sym.add_argument("--limit", type=int, default=50)

    p_ref = code_sub.add_parser("references", help="Find textual code references.")
    p_ref.add_argument("query")
    p_ref.add_argument("--path-prefix", default=None)
    p_ref.add_argument("--limit", type=int, default=50)

    p_out = code_sub.add_parser("outline", help="Show declarations in a source file.")
    p_out.add_argument("path")

    sub.add_parser("mcp", help="Run optional stdio MCP server.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    try:
        return _dispatch(args, repo)
    except Exception as exc:  # noqa: BLE001
        _print_json(
            {
                "error": redact_secrets(str(exc)),
                "status": "error",
                "error_type": type(exc).__name__,
            }
        )
        return 1


def _dispatch(args: argparse.Namespace, repo: Path) -> int:
    if args.command == "start":
        state = start_run(
            task=args.task,
            repo_path=repo,
            size=TaskSize(args.size),
            use_worktree=not args.no_worktree,
            allow_in_place=args.allow_in_place,
            project_subpath=args.project_subpath,
            on_dirty_baseline=args.on_dirty_baseline,
        )
        _print_json(state.to_dict())
        return 0

    if args.command == "status":
        _print_json(load_run(repo, args.run_id).to_dict())
        return 0

    if args.command == "approve":
        if not sys.stdin.isatty() and not args.attestation:
            _print_json(
                {
                    "error": (
                        "aea approve requires an interactive trusted operator terminal (TTY) "
                        "or external attestation; agents cannot self-approve."
                    )
                }
            )
            return 1
        try:
            state = approve_paths(
                repo,
                args.run_id,
                paths=args.paths,
                operator=args.operator,
                trusted_operator=True,
                attestation=args.attestation,
            )
        except Exception as exc:  # noqa: BLE001
            _print_json({"error": redact_secrets(str(exc)), "status": "rejected"})
            return 1
        _print_json(state.to_dict())
        return 0

    if args.command == "submit":
        try:
            state, results = submit_stage(
                repo_path=repo,
                run_id=args.run_id,
                stage=Stage(args.stage),
                artifact_path=args.artifact,
                review_verdict=args.verdict,
                with_device=args.with_device,
                review_attestation=args.review_attestation,
            )
        except Exception as exc:  # noqa: BLE001
            _print_json({"error": redact_secrets(str(exc)), "status": "rejected"})
            return 1
        _print_json({"state": state.to_dict(), "gates": [r.to_dict() for r in results]})
        if state.status.value == "awaiting_approval":
            return 2
        if state.status.value == "blocked":
            return 1
        if args.stage == "review" and args.verdict == "request_changes":
            return 3
        return 0 if all(r.passed for r in results) else 1

    if args.command == "gate":
        if args.name == "all" or (args.name == "run" and args.run_all) or args.name == "run":
            results = run_all_gates(repo, with_device=args.with_device)
            _print_json([r.to_dict() for r in results])
            return 0 if all(r.passed for r in results) else 1
        gate_map = {
            "authority": lambda: run_authority_gate(repo),
            "security": lambda: run_security_gate(repo),
            "conventions": lambda: run_conventions_gate(repo),
            "gradle": lambda: run_gradle_gate(repo, with_device=args.with_device),
            "spec": lambda: run_spec_gate(repo),
        }
        res = gate_map[args.name]()
        _print_json(res.to_dict())
        return 0 if res.passed else 1

    if args.command == "verify":
        if args.approve:
            if not sys.stdin.isatty():
                raise PermissionError(
                    "--approve requires an interactive terminal; agents cannot approve changes."
                )
            if resolve_trust_mode() == "enforced":
                raise PermissionError("--approve is not available in enforced trust mode.")
        result = verify_changes(
            repo, base=args.base, approvals=args.approve, with_device=args.with_device
        )
        if args.json:
            _print_json(redact_structure(result.to_dict()))
        else:
            print(redact_secrets(result.to_text()))
        return result.exit_code

    if args.command == "hook":
        if args.hook_command == "pre-tool-use":
            from aea.hooks import evaluate_pre_tool_use_hook

            stdin_data = sys.stdin.read() if sys.stdin is not None else ""
            code, output, err_msg = evaluate_pre_tool_use_hook(stdin_data, repo_hint=repo)
            _print_json(output)
            if err_msg:
                print(err_msg, file=sys.stderr)
            return code
        return 2

    if args.command == "review-packet":
        _print_json(build_review_packet(repo, args.run_id))
        return 0

    if args.command == "deliver":
        try:
            state = deliver_run(repo, args.run_id, commit_message=args.message)
        except Exception as exc:  # noqa: BLE001
            _print_json({"error": redact_secrets(str(exc)), "status": "rejected"})
            return 1
        _print_json(state.to_dict())
        return 0

    if args.command == "recover":
        try:
            state = recover_run_state(repo, args.run_id)
        except Exception as exc:  # noqa: BLE001
            _print_json({"error": redact_secrets(str(exc)), "status": "rejected"})
            return 1
        _print_json(state.to_dict())
        return 0

    if args.command == "export":
        files = export_target(args.target, args.output.resolve())
        _print_json({"exported": len(files), "output": str(args.output.resolve())})
        return 0

    if args.command == "install":
        res = install_suite(
            target=args.target,
            scope=args.scope,
            project_dir=args.project_dir,
            dry_run=args.dry_run,
            on_conflict=args.on_conflict,
            skills_only=args.skills_only,
        )
        _print_json(res)
        return 0

    if args.command == "uninstall":
        res = uninstall_suite(scope=args.scope, project_dir=args.project_dir)
        _print_json(res)
        return 0

    if args.command == "profile":
        _print_json(discover_project_profile(repo).to_dict())
        return 0

    if args.command == "modules":
        _print_json(discover_module_graph(repo).to_dict())
        return 0

    if args.command == "conventions":
        _print_json(discover_layered_conventions(repo, target_path=args.path).to_dict())
        return 0

    if args.command == "impact":
        if args.run_id:
            state = load_run(repo, args.run_id)
            snap = capture_snapshot(Path(state.worktree_path), state.base_sha, state.repo_identity)
        else:
            base_sha, repo_id = resolve_git_identity(repo)
            snap = capture_snapshot(repo, base_sha, repo_id)
        _print_json(analyze_change_impact(snap).to_dict())
        return 0

    if args.command == "code":
        if args.code_command == "symbols":
            _print_json(
                {
                    "symbols": find_symbols(
                        repo,
                        annotation=args.annotation,
                        query=args.query,
                        path_prefix=args.path_prefix,
                        limit=args.limit,
                    )
                }
            )
            return 0
        if args.code_command == "references":
            _print_json(
                {
                    "references": find_references(
                        repo,
                        query=args.query,
                        path_prefix=args.path_prefix,
                        limit=args.limit,
                    )
                }
            )
            return 0
        if args.code_command == "outline":
            _print_json(code_outline(repo, args.path))
            return 0

    if args.command == "mcp":
        run_stdio_mcp(repo_path=repo)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
