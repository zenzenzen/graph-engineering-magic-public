"""Command-line entry point for the GEM workspace tools."""

import argparse
import json
import stat
import sys
from pathlib import Path
from typing import Any

from . import __version__, handoff, history, migration
from .compiler import compile_packet
from .core import GemError, build_index, load_graph, load_route


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="graph-engineering-magic")
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--workspace-id", help="Independently expected workspace ID")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect")
    commands.add_parser("validate")
    init = commands.add_parser("init", help="Preview setup or apply the preview")
    init.add_argument("--apply", action="store_true")
    init.add_argument("--dry-run", action="store_true")
    graph = commands.add_parser("graph").add_subparsers(dest="operation", required=True)
    graph.add_parser("build")
    impact = graph.add_parser("impact")
    impact.add_argument("--changed", action="append", required=True)
    context = commands.add_parser("context").add_subparsers(
        dest="operation", required=True
    )
    for name in ["compile", "explain"]:
        packet = context.add_parser(name)
        request = packet.add_mutually_exclusive_group(required=True)
        request.add_argument("--request", type=Path, help="Explicit JSON request file")
        request.add_argument("--route", help="Named request in .gem/requests/")
        request.add_argument("--task", help="Task objective")
        packet.add_argument("--seed", action="append")
        packet.add_argument(
            "--path", action="append", help="Include an exact enrolled source path"
        )
        packet.add_argument("--budget", type=int)
        packet.add_argument("--mode", choices=["graph", "direct"])
        packet.add_argument(
            "--markdown", action="store_true", help="Print the packet body"
        )
    migrate = commands.add_parser("migrate").add_subparsers(
        dest="operation", required=True
    )
    migrate.add_parser("inspect")
    migrate.add_parser("plan")
    apply = migrate.add_parser("apply")
    apply.add_argument("--plan", required=True, type=Path)
    rollback = migrate.add_parser("rollback")
    rollback.add_argument("--apply", action="store_true", required=True)
    continuity = commands.add_parser("handoff").add_subparsers(
        dest="operation", required=True
    )
    save = continuity.add_parser(
        "save", help="Store an immutable local continuity note"
    )
    save.add_argument("--key", required=True)
    save.add_argument("--request", required=True, type=Path)
    save.add_argument(
        "--next-step", required=True, help="A short manual continuation note"
    )
    resume = continuity.add_parser(
        "resume", help="Recompile and verify a saved handoff"
    )
    resume.add_argument("--key", required=True)
    return parser


def _json_input(path: Path) -> dict[str, Any]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 16 * 1024 * 1024:
        raise GemError("invalid_input", "Expected a regular JSON file up to 16 MiB.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise GemError("invalid_input", "Expected a JSON object.")
    return data


def _expected_id(expected: str | None, declared: Any = None) -> str:
    if declared is not None and expected is not None and expected != declared:
        raise GemError(
            "workspace_mismatch", "Requested and expected workspace IDs differ."
        )
    value = expected or declared
    if not isinstance(value, str) or not value.strip():
        raise GemError("missing_workspace_id", "Supply the intended workspace ID.")
    return value


def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    root = args.workspace
    if args.command == "handoff":
        expected = _expected_id(args.workspace_id)
        if args.operation == "resume":
            return handoff.resume(root, expected, args.key)
        return handoff.save(
            root, expected, args.key, _json_input(args.request), args.next_step
        )
    if args.command == "context":
        if args.route is not None:
            expected = _expected_id(args.workspace_id)
            graph = history.load_pass_graph(root, expected)
            request = load_route(root, args.route)
            _expected_id(expected, request.get("workspace_id"))
        else:
            request = (
                _json_input(args.request) if args.request else {"objective": args.task}
            )
            expected = _expected_id(args.workspace_id, request.get("workspace_id"))
            graph = history.load_pass_graph(root, expected)
        request["workspace_id"] = expected
        if args.path:
            stored_paths = request.get("requested_paths", [])
            if not isinstance(stored_paths, list):
                raise GemError(
                    "invalid_request", "requested_paths must be a list of strings"
                )
            request["requested_paths"] = [*stored_paths, *args.path]
        for key, value in [
            ("seed_nodes", args.seed),
            ("mode", args.mode),
            ("budget", args.budget),
        ]:
            if value is not None:
                request[key] = value
        result = compile_packet(graph, request)
        if args.operation == "explain":
            return {
                "status": result["status"],
                "workspace_id": expected,
                "manifest": result["manifest"],
            }
        return result

    if args.command in {"migrate", "init"}:
        expected = _expected_id(args.workspace_id)
        if args.command == "init":
            if args.apply and args.dry_run:
                raise GemError("invalid_input", "Choose preview or apply.")
            proposal = migration.plan(root, expected)
            return migration.apply(root, proposal) if args.apply else proposal
        if args.operation == "rollback":
            # Check only control metadata, so missing sources cannot prevent rollback.
            config = root / ".gem" / "workspace.json"
            if (root / ".gem").is_symlink() or root.is_symlink():
                raise GemError("unsafe_path", "Expected a real workspace directory.")
            _expected_id(expected, _json_input(config)["workspace_id"])
            return migration.rollback(root)
        if args.operation == "apply":
            proposal = _json_input(args.plan)
            _expected_id(expected, proposal.get("workspace_id"))
            return migration.apply(root, proposal)
        return migration.plan(root, expected)

    graph = (
        load_graph(root, args.workspace_id)
        if args.command == "inspect"
        else history.load_pass_graph(root, args.workspace_id)
    )
    summary = {
        "workspace_id": graph.workspace_id,
        "graph_revision": graph.revision,
        "policy_revision": graph.policy_revision,
        "sources": len(graph.hashes),
        "nodes": len(graph.nodes),
        "edges": len(graph.edges),
        "mandatory": graph.mandatory,
    }
    if args.command == "inspect":
        return summary
    if args.command == "validate":
        issues = {
            key: freshness
            for key, freshness in graph.freshness.items()
            if freshness != "current" and graph.nodes[key]["status"] == "verified"
        }
        verified_count = sum(
            node["status"] == "verified" for node in graph.nodes.values()
        )
        required = set(graph.closure(graph.mandatory))
        unverified = sorted(
            key for key in required if graph.nodes[key]["status"] != "verified"
        )
        conflicts = [
            [edge["from"], edge["to"]]
            for edge in graph.edges
            if edge["relation"] == "conflicts_with"
            and {edge["from"], edge["to"]} <= required
        ]
        stale_edges = [
            {
                key: edge[key]
                for key in ("from", "to", "relation", "evidence", "evidence_freshness")
            }
            for edge in graph.edges
            if edge["evidence_freshness"] != "current"
        ]
        return {
            **summary,
            "status": "blocked"
            if not verified_count or issues or unverified or conflicts or stale_edges
            else "valid",
            "reviewed_records": verified_count,
            "mandatory_conflicts": conflicts,
            "diagnostic": "Review and enroll at least one source."
            if not verified_count
            else None,
            "outdated": issues,
            "unverified_mandatory": unverified,
            "outdated_relationships": stale_edges,
        }
    if args.operation == "impact":
        return graph.impact(args.changed)
    build_index(root, graph)
    return {**summary, "index": ".gem/.local/graph.json"}


def main(argv: list[str] | None = None) -> int:
    # JSON is the default output and --json is accepted at any argument level.
    tokens = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    args = parser.parse_args([token for token in tokens if token != "--json"])
    try:
        result = _dispatch(args)
    except (GemError, OSError, UnicodeError, ValueError, KeyError) as error:
        result = {
            "status": "blocked",
            "code": error.code if isinstance(error, GemError) else "invalid_input",
            "message": str(error),
        }
    if getattr(args, "markdown", False) and "packet" in result:
        print(result["packet"], end="")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 2 if result.get("status") == "blocked" else 0
