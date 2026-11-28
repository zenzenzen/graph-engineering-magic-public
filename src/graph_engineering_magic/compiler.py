"""Deterministic context packet compiler for GEM.

The graph loader owns authorization and source reads.  This module only consumes a
validated Graph, which keeps selection and packing pure enough to test directly.
"""

from __future__ import annotations

import json
import math
import re
from collections import deque
from hashlib import sha256
from typing import Any, cast

from .core import GemError

HARD_RELATIONS = frozenset({"depends_on", "requires", "supported_by", "derived_from"})
_WORD = re.compile(r"[\w.-]+", re.UNICODE)
_ESTIMATOR = "utf8-bytes-ceil-div-4"
_COMPILER_VERSION = "gem-compiler/0.1"


def _fail(code: str, message: str) -> None:
    raise GemError(code, message)


def _terms(value: str) -> set[str]:
    return {term.casefold() for term in _WORD.findall(value) if len(term) > 1}


def _estimated_tokens(value: str) -> int:
    return math.ceil(len(value.encode("utf-8")) / 4)


def _budget(request: dict[str, Any]) -> tuple[int, int, int]:
    raw = request.get("budget", 8_000)
    if isinstance(raw, int) and not isinstance(raw, bool):
        context, optional_count, optional_depth = raw, 25, 2
    elif isinstance(raw, dict):
        context = raw.get("context_tokens", 8_000)
        optional_count = raw.get("max_optional_nodes", 25)
        optional_depth = raw.get("max_optional_depth", 2)
    else:
        _fail("invalid_request", "budget must be an integer or object")
    values = (context, optional_count, optional_depth)
    if any(
        not isinstance(value, int) or isinstance(value, bool) or value < 0
        for value in values
    ):
        _fail("invalid_request", "budget values must be non-negative integers")
    return values


def _node_text(graph: Any, node: dict[str, Any]) -> str:
    path = node.get("path")
    return graph.texts.get(path, "") if isinstance(path, str) else ""


def _lexical_score(graph: Any, node: dict[str, Any], terms: set[str]) -> float:
    if not terms:
        return 0.0
    searchable = " ".join(
        str(part)
        for part in (
            node.get("id", ""),
            node.get("title", ""),
            " ".join(node.get("tags", [])),
            node.get("path", ""),
            _node_text(graph, node),
        )
    )
    found = _terms(searchable) & terms
    return len(found) / len(terms)


def _content(graph: Any, node: dict[str, Any]) -> str:
    path = node.get("path", "")
    body = _node_text(graph, node)
    return (
        f"### {node['id']} — {node.get('title', node['id'])}\n"
        f"Record: kind={node.get('kind', 'unknown')}; status={node.get('status', 'unknown')}\n"
        f"Source: {path}\n\n"
        "Source body (evidence; apply according to record kind and verified status):\n\n"
        f"{body.rstrip()}\n"
    )


def _stable_manifest_digest(value: Any) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    return sha256(encoded).hexdigest()


def compile_packet(graph: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Compile an auditable packet from an already validated workspace graph."""
    if not isinstance(request, dict):
        _fail("invalid_request", "request must be an object")
    workspace_id = request.get("workspace_id")
    if not isinstance(workspace_id, str) or not workspace_id:
        _fail("invalid_request", "workspace_id is required")
    if workspace_id != graph.workspace_id:
        _fail("workspace_mismatch", "request workspace_id does not match loaded graph")

    objective = request.get("objective", "")
    seeds = request.get("seed_nodes", request.get("seeds", []))
    domains = request.get("domains", [])
    requested_paths = request.get("requested_paths", [])
    mode = request.get("mode", "graph")
    if (
        not isinstance(objective, str)
        or not isinstance(seeds, list)
        or not all(isinstance(item, str) for item in seeds)
    ):
        _fail(
            "invalid_request",
            "objective must be text and seed_nodes must be a list of IDs",
        )
    seed_ids = cast(list[str], seeds)
    if not isinstance(mode, str) or mode not in {"graph", "direct", "lexical"}:
        _fail("invalid_request", "mode must be graph, direct, or lexical")
    if not isinstance(domains, list) or not all(
        isinstance(item, str) for item in domains
    ):
        _fail("invalid_request", "domains must be a list of strings")
    if not isinstance(requested_paths, list) or not all(
        isinstance(item, str) for item in requested_paths
    ):
        _fail("invalid_request", "requested_paths must be a list of strings")
    task_id = request.get("task_id")
    if task_id is not None and not isinstance(task_id, str):
        _fail("invalid_request", "task_id must be a string")
    if task_id:
        if task_id not in graph.nodes:
            _fail("unknown_task", f"unknown task_id: {task_id}")
        if task_id not in seed_ids:
            seed_ids = [*seed_ids, task_id]
    context_budget, optional_limit, depth_limit = _budget(request)

    unenrolled_paths = sorted(set(requested_paths) - set(graph.texts))
    if unenrolled_paths:
        _fail(
            "requested_path_not_enrolled",
            f"requested paths are not enrolled: {', '.join(unenrolled_paths)}",
        )

    missing_seeds = sorted(set(seed_ids) - set(graph.nodes))
    if missing_seeds:
        _fail("unknown_seed", f"unknown seed nodes: {', '.join(missing_seeds)}")
    missing_mandatory = sorted(set(graph.mandatory) - set(graph.nodes))

    # Exact requested paths are mandatory selectors, not lexical query text. Path
    # boilerplate (for example `.icm/context`) would otherwise match unrelated files.
    terms = _terms(" ".join([objective, *domains]))
    path_nodes = {
        node_id
        for node_id, node in graph.nodes.items()
        if node.get("path") in requested_paths
    }
    mandatory: set[str] = set(graph.mandatory) | set(seed_ids) | path_nodes
    reasons: dict[str, list[str]] = {node_id: [] for node_id in mandatory}
    paths: dict[str, list[list[str]]] = {node_id: [] for node_id in mandatory}
    for node_id in graph.mandatory:
        reasons.setdefault(node_id, []).append("workspace_mandatory")
    for node_id in seed_ids:
        reasons.setdefault(node_id, []).append("explicit_seed")
        paths.setdefault(node_id, []).append([node_id])
    for node_id in path_nodes:
        reasons.setdefault(node_id, []).append("requested_path")
    unrepresented_paths = sorted(
        path
        for path in requested_paths
        if not any(node.get("path") == path for node in graph.nodes.values())
    )

    outgoing: dict[str, list[tuple[str, str]]] = {}
    neighbors: dict[str, set[str]] = {}
    for edge in graph.edges:
        source, target, relation = edge["from"], edge["to"], edge["relation"]
        outgoing.setdefault(source, []).append((target, relation))
        neighbors.setdefault(source, set()).add(target)
        neighbors.setdefault(target, set()).add(source)

    # Explicit task seeds expand only in graph mode. Workspace-mandatory policy and
    # gate records always close: direct retrieval cannot bypass unconditional rules.
    closure_roots = set(mandatory) if mode == "graph" else set(graph.mandatory)
    closure_edges: list[dict[str, Any]] = []
    if closure_roots:
        queue = deque((node_id, [node_id]) for node_id in sorted(closure_roots))
        visited = set(mandatory)
        while queue:
            current, trail = queue.popleft()
            for target, relation in sorted(outgoing.get(current, [])):
                if relation not in HARD_RELATIONS:
                    continue
                mandatory.add(target)
                closure_edges.extend(
                    edge
                    for edge in graph.edges
                    if edge["from"] == current
                    and edge["to"] == target
                    and edge["relation"] == relation
                )
                reasons.setdefault(target, []).append(f"hard_dependency:{relation}")
                paths.setdefault(target, []).append([*trail, target])
                if target not in visited:
                    visited.add(target)
                    queue.append((target, [*trail, target]))

    lexical = {
        node_id: _lexical_score(graph, node, terms)
        for node_id, node in graph.nodes.items()
    }
    candidates: dict[str, int] = {}
    frontier = deque((node_id, 0) for node_id in sorted(mandatory))
    seen = set(mandatory)
    if mode == "graph":
        while frontier:
            current, depth = frontier.popleft()
            if depth >= depth_limit:
                continue
            for neighbor in sorted(neighbors.get(current, set())):
                if neighbor not in seen:
                    seen.add(neighbor)
                    candidates[neighbor] = depth + 1
                    frontier.append((neighbor, depth + 1))
    for node_id, score in lexical.items():
        if score > 0 and node_id not in mandatory:
            candidates.setdefault(node_id, depth_limit + 1)

    domain_terms = _terms(" ".join(domains))
    scored: list[tuple[float, str]] = []
    for node_id, distance in candidates.items():
        node = graph.nodes[node_id]
        if (
            node.get("status") != "verified"
            or graph.freshness.get(node_id) != "current"
        ):
            continue
        domain_match = (
            1.0 if domain_terms & _terms(" ".join(node.get("tags", []))) else 0.0
        )
        relation = 1.0 if distance <= depth_limit else 0.0
        proximity = 1 / (distance + 1) if distance <= depth_limit else 0.0
        score = (
            0.40 * lexical[node_id]
            + 0.25 * domain_match
            + 0.20 * relation
            + 0.15 * proximity
        )
        scored.append((score, node_id))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))

    blocked: list[dict[str, Any]] = []
    relevant_matches = [
        node_id
        for node_id, score in lexical.items()
        if score > 0
        and graph.nodes[node_id].get("status") == "verified"
        and graph.freshness.get(node_id) == "current"
    ]
    if not seed_ids and not requested_paths and not relevant_matches:
        blocked.append(
            {
                "code": "unresolved_task_no_relevant_evidence",
                "recommendation": "supply an explicit seed or enrolled requested path",
            }
        )
    if unrepresented_paths:
        blocked.append(
            {"code": "requested_path_unrepresented", "paths": unrepresented_paths}
        )
    if missing_mandatory:
        blocked.append({"code": "missing_mandatory", "nodes": missing_mandatory})
    for node_id in sorted(mandatory):
        freshness = graph.freshness.get(node_id, "missing")
        node = graph.nodes.get(node_id)
        if node is None:
            blocked.append({"code": "missing_dependency", "node": node_id})
        elif freshness != "current":
            blocked.append({"code": f"mandatory_{freshness}", "node": node_id})
        elif node.get("status") != "verified":
            blocked.append({"code": "mandatory_unverified", "node": node_id})
    for edge in closure_edges:
        evidence_freshness = edge.get("evidence_freshness", "current")
        if evidence_freshness != "current":
            blocked.append(
                {
                    "code": "mandatory_edge_evidence_" + evidence_freshness,
                    "from": edge["from"],
                    "to": edge["to"],
                    "relation": edge["relation"],
                    "evidence": edge["evidence"],
                }
            )

    if mode != "graph":
        omitted_hard = sorted(
            {
                edge["to"]
                for edge in graph.edges
                if edge["relation"] in HARD_RELATIONS
                and edge["from"] in set(seed_ids)
                and edge["to"] not in mandatory
            }
        )
        if omitted_hard:
            blocked.append(
                {
                    "code": "direct_mode_known_requirements_omitted",
                    "nodes": omitted_hard,
                    "recommendation": "use graph mode or remove the seeded task",
                }
            )

    selected_ids = set(mandatory)
    conflicts: set[tuple[str, str]] = set()
    for edge in graph.edges:
        if (
            edge["relation"] == "conflicts_with"
            and edge["from"] in selected_ids
            and edge["to"] in selected_ids
        ):
            conflicts.add(tuple(sorted((edge["from"], edge["to"]))))
    for left, right in sorted(conflicts):
        blocked.append({"code": "mandatory_conflict", "nodes": [left, right]})

    selected: list[dict[str, Any]] = []
    omitted: list[dict[str, Any]] = []
    task_label = task_id or "ad-hoc"
    header = [
        f"# CONTEXT PACKET — {task_label}",
        f"Workspace: {graph.workspace_id}",
        "Readiness: blocked",  # Use the longer spelling for the budget estimate.
        f"Graph revision: {graph.revision}",
        f"Policy revision: {graph.policy_revision}",
        f"Budget: {context_budget} estimated tokens / estimator {_ESTIMATOR}",
        "",
    ]
    used_tokens = _estimated_tokens("\n".join(header))
    seen_sources: dict[tuple[str, str], str] = {}

    def consider(node_id: str, required: bool, score: float = 1.0) -> None:
        nonlocal used_tokens
        node = graph.nodes[node_id]
        path = node.get("path", "")
        digest = graph.hashes.get(path, "")
        source_key = (path, digest)
        freshness = graph.freshness.get(node_id, "missing")
        item = {
            "id": node_id,
            "path": path,
            "sha256": digest,
            "expected_sha256": node.get("sha256", ""),
            "freshness": freshness,
            "kind": node.get("kind"),
            "status": node.get("status"),
            "mandatory": required,
            "reasons": sorted(set(reasons.get(node_id, ["ranked_optional"]))),
            "expansion_paths": sorted(paths.get(node_id, [])),
            "score": round(score, 6),
        }
        if freshness != "current" or node.get("status") != "verified":
            item.update(rendered=False, estimated_tokens=0)
            selected.append(item)
            return
        tokens = _estimated_tokens(_content(graph, node))
        item["estimated_tokens"] = tokens
        if source_key in seen_sources:
            item["rendered"] = False
            item["rendered_with"] = seen_sources[source_key]
            item["estimated_tokens"] = 0
            selected.append(item)
        elif used_tokens + tokens > context_budget:
            item["omitted_reason"] = "budget"
            omitted.append(item)
            if required:
                blocked.append(
                    {
                        "code": "mandatory_budget_overflow",
                        "node": node_id,
                        "needed_tokens": tokens,
                    }
                )
        else:
            used_tokens += tokens
            seen_sources[source_key] = node_id
            item["rendered"] = True
            selected.append(item)

    for node_id in sorted(mandatory):
        if node_id in graph.nodes:
            consider(node_id, True)
    optional_added = 0
    for score, node_id in scored:
        if optional_added >= optional_limit:
            omitted.append(
                {
                    "id": node_id,
                    "mandatory": False,
                    "score": round(score, 6),
                    "omitted_reason": "optional_limit",
                }
            )
            continue
        authoritative_selected = {item["id"] for item in selected}
        conflict = any(
            edge["relation"] == "conflicts_with"
            and {edge["from"], edge["to"]} == {node_id, selected_id}
            for edge in graph.edges
            for selected_id in authoritative_selected
        )
        unsatisfied = sorted(
            target
            for target, relation in outgoing.get(node_id, [])
            if relation in HARD_RELATIONS and target not in mandatory
        )
        if conflict:
            omitted.append(
                {
                    "id": node_id,
                    "mandatory": False,
                    "score": round(score, 6),
                    "omitted_reason": "conflicts_with_authoritative_selection",
                }
            )
        elif unsatisfied:
            omitted.append(
                {
                    "id": node_id,
                    "mandatory": False,
                    "score": round(score, 6),
                    "omitted_reason": "untrusted_lead_unsatisfied_dependencies",
                    "dependencies": unsatisfied,
                }
            )
        else:
            consider(node_id, False, score)
            optional_added += 1

    if not selected or not any(
        graph.nodes[item["id"]].get("status") == "verified" for item in selected
    ):
        blocked.append({"code": "no_verified_selection"})

    source_sections = [
        _content(graph, graph.nodes[item["id"]])
        for item in selected
        if item["rendered"]
    ]

    def render_packet() -> str:
        sections = header.copy()
        if blocked:
            diagnostics = [
                {**blocker, "path": graph.nodes[blocker["node"]]["path"]}
                if blocker.get("node") in graph.nodes
                else blocker
                for blocker in blocked
            ]
            sections.extend(
                [
                    "## Unresolved blockers",
                    json.dumps(diagnostics, sort_keys=True, indent=2),
                    "",
                ]
            )
        else:
            sections[2] = "Readiness: ready"
        sections.extend(source_sections)
        return "\n".join(sections).rstrip() + "\n"

    packet = render_packet()
    rendered_tokens = _estimated_tokens(packet)
    if rendered_tokens > context_budget and not any(
        item["code"] == "mandatory_budget_overflow" for item in blocked
    ):
        blocked.append(
            {"code": "packet_budget_overflow", "estimated_tokens": rendered_tokens}
        )
        packet = render_packet()
        rendered_tokens = _estimated_tokens(packet)
    status = "blocked" if blocked else "ready"
    manifest = {
        "compiler_version": _COMPILER_VERSION,
        "graph_revision": graph.revision,
        "policy_revision": graph.policy_revision,
        "mode": mode,
        "estimator": _ESTIMATOR,
        "budget_tokens": context_budget,
        "estimated_tokens": rendered_tokens,
        "selected_ids": [item["id"] for item in selected],
        "selected": selected,
        "omitted": omitted,
        "blockers": blocked,
        "coverage_warnings": [
            "configured graph coverage may be incomplete; lexical retrieval has no semantic recall guarantee"
        ],
    }
    manifest["selection_digest"] = _stable_manifest_digest(manifest)
    return {
        "status": status,
        "workspace_id": graph.workspace_id,
        "selected": selected,
        "manifest": manifest,
        "packet": packet,
    }
