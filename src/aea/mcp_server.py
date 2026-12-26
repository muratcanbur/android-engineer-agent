"""Lightweight zero-dependency stdio JSON-RPC MCP server for Android Engineer Agent."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from aea.gates import run_all_gates
from aea.intelligence import (
    code_outline,
    discover_layered_conventions,
    discover_module_graph,
    discover_project_profile,
    find_references,
    find_symbols,
)
from aea.models import Stage, TaskSize
from aea.verification.evidence import redact_secrets, redact_structure
from aea.verify import verify_changes
from aea.workflow import (
    build_review_packet,
    deliver_run,
    load_run,
    start_run,
    submit_stage,
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "aea_start",
        "description": "Start a new spec-driven Android engineering run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "size": {"type": "string", "enum": ["trivial", "standard", "complex"]},
            },
            "required": ["task"],
        },
    },
    {
        "name": "aea_status",
        "description": "Get the current state of an aea run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
        },
    },
    {
        "name": "aea_approve",
        "description": "Record human approval for pending approval_required files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "paths": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "aea_submit",
        "description": "Submit a stage artifact and run its automated gates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "stage": {"type": "string"},
                "artifact": {"type": "string"},
                "verdict": {"type": "string", "enum": ["approve", "request_changes"]},
                "with_device": {"type": "boolean"},
            },
            "required": ["run_id", "stage"],
        },
    },
    {
        "name": "aea_verify",
        "description": "Check the current changes: safety, conventions and the affected modules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "base": {"type": "string", "description": "Branch or commit to compare with."},
                "with_device": {"type": "boolean"},
            },
        },
    },
    {
        "name": "aea_gate_run",
        "description": "Run all automated gates in the repository.",
        "inputSchema": {
            "type": "object",
            "properties": {"with_device": {"type": "boolean"}},
        },
    },
    {
        "name": "aea_review_packet",
        "description": "Fetch the independent review packet for a run_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
        },
    },
    {
        "name": "aea_deliver",
        "description": "Commit on the run branch and write report.md.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
        },
    },
    {
        "name": "aea_project_profile",
        "description": "Discover deterministic Android project profile (read-only).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "aea_project_modules",
        "description": "Discover Gradle module graph, variants, and build logic (read-only).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "aea_conventions_get",
        "description": "Discover layered project conventions with precedence and provenance.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
        },
    },
    {
        "name": "aea_code_symbols",
        "description": "Find Kotlin/Java symbols optionally filtered by annotation or query.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "annotation": {"type": "string"},
                "query": {"type": "string"},
                "path_prefix": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "aea_code_references",
        "description": "Find textual references across project code files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "path_prefix": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "aea_code_outline",
        "description": "List declarations in a relative source file inside the repository.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
]


def _validate_tool_args(name: str, args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    schema = next((t["inputSchema"] for t in TOOLS if t["name"] == name), None)
    if schema is None:
        raise ValueError(f"Unknown tool: {name}")
    for req_key in schema.get("required", []):
        if req_key not in args or args[req_key] is None:
            raise ValueError(f"Missing required argument '{req_key}' for '{name}'.")
    return args


def handle_tool_call(name: str, args: dict[str, Any], repo_path: Path) -> dict[str, Any]:
    """Dispatch an MCP tool call to the Python workflow/gate engine."""
    args = _validate_tool_args(name, args)
    if name == "aea_start":
        state = start_run(
            task=str(args["task"]),
            repo_path=repo_path,
            size=TaskSize(args.get("size", "standard")),
        )
        return state.to_dict()
    if name == "aea_status":
        return load_run(repo_path, str(args["run_id"])).to_dict()
    if name == "aea_approve":
        raise PermissionError(
            "Agents cannot grant human approval via MCP. "
            "A trusted operator must run `python3 -m aea approve` in an interactive terminal."
        )
    if name == "aea_submit":
        artifact = Path(args["artifact"]) if args.get("artifact") else None
        state, results = submit_stage(
            repo_path=repo_path,
            run_id=str(args["run_id"]),
            stage=Stage(args["stage"]),
            artifact_path=artifact,
            review_verdict=args.get("verdict"),
            with_device=bool(args.get("with_device", False)),
        )
        return {
            "status": state.status.value,
            "current_stage": state.current_stage.value,
            "all_gates_passed": all(r.passed for r in results),
            "state": state.to_dict(),
            "gates": [r.to_dict() for r in results],
        }
    if name == "aea_verify":
        result = verify_changes(
            repo_path,
            base=args.get("base"),
            with_device=bool(args.get("with_device", False)),
        )
        return redact_structure(result.to_dict())
    if name == "aea_gate_run":
        results = run_all_gates(repo_path, with_device=bool(args.get("with_device", False)))
        all_passed = all(r.passed for r in results)
        return {
            "all_passed": all_passed,
            "status": "passed" if all_passed else "failed",
            "gates": [r.to_dict() for r in results],
        }
    if name == "aea_review_packet":
        return build_review_packet(repo_path, str(args["run_id"]))
    if name == "aea_deliver":
        state = deliver_run(repo_path, str(args["run_id"]))
        return {"status": state.status.value, "state": state.to_dict()}
    if name == "aea_project_profile":
        return discover_project_profile(repo_path).to_dict()
    if name == "aea_project_modules":
        return discover_module_graph(repo_path).to_dict()
    if name == "aea_conventions_get":
        return discover_layered_conventions(repo_path, target_path=args.get("path")).to_dict()
    if name == "aea_code_symbols":
        return {
            "symbols": find_symbols(
                repo_path,
                annotation=args.get("annotation"),
                query=args.get("query"),
                path_prefix=args.get("path_prefix"),
                limit=int(args.get("limit", 50)),
            )
        }
    if name == "aea_code_references":
        return {
            "references": find_references(
                repo_path,
                query=str(args["query"]),
                path_prefix=args.get("path_prefix"),
                limit=int(args.get("limit", 50)),
            )
        }
    if name == "aea_code_outline":
        return code_outline(repo_path, str(args["path"]))
    raise ValueError(f"Unknown tool: {name}")


def handle_request(req: Any, repo_path: Path) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 MCP request."""
    if not isinstance(req, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: expected JSON object."},
        }
    method = req.get("method")
    req_id = req.get("id")
    if not isinstance(method, str):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request: missing string 'method'."},
        }
    if "id" not in req or (method.startswith("notifications/") and req_id is None):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "android-engineer-agent", "version": "0.1.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = req.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params for tools/call."},
            }
        try:
            payload = handle_tool_call(
                params["name"],
                params.get("arguments", {}),
                repo_path,
            )
            is_err = payload.get("status") == "blocked"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": is_err,
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                },
            }
        except Exception as exc:  # noqa: BLE001
            err_payload = {
                "error": redact_secrets(str(exc)),
                "status": "error",
                "error_type": type(exc).__name__,
            }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps(err_payload)}],
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def run_stdio_mcp(repo_path: Path) -> None:
    """Run the stdio JSON-RPC loop."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp: dict[str, Any] | None = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
        else:
            resp = handle_request(req, repo_path)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
