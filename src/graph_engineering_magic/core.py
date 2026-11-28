"""Deterministic, offline graph loading and impact analysis."""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
from collections import deque
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, cast

KINDS = frozenset(
    {
        "policy",
        "requirement",
        "document",
        "fact",
        "decision",
        "skill",
        "task",
        "artifact",
        "gate",
    }
)
STATUSES = frozenset({"verified", "draft", "retired", "superseded"})
HARD_RELATIONS = frozenset({"depends_on", "requires", "supported_by", "derived_from"})
RELATIONS = HARD_RELATIONS | {"related_to", "conflicts_with"}
MAX_SOURCES = 4096
MAX_RECORDS = 100_000
MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_INVENTORY_BYTES = 64 * 1024 * 1024
CHANGE_HISTORY_FILE = "source-changes.json"


class GemError(Exception):
    """A stable, machine-readable graph error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> NoReturn:
    raise GemError(code, message)


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def _read_workspace_json(root: Path, relative: str, code: str) -> dict[str, Any]:
    try:
        data = _read_source(root, relative, 16 * 1024 * 1024)
        if data is None:
            _fail(code, f"Missing {relative}")
        value = json.loads(data.decode("utf-8"))
    except (GemError, OSError, ValueError, RecursionError) as exc:
        _fail(code, f"Cannot load {relative}: {exc}")
    if not isinstance(value, dict):
        _fail(code, f"{relative} must contain a JSON object")
    return value


def load_route(root: Path, name: str) -> dict[str, Any]:
    """Load a named request from the workspace without following symlinks."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name):
        _fail(
            "invalid_route",
            "Use a route name with up to 64 lowercase letters, digits, hyphens or underscores.",
        )
    return _read_workspace_json(root, f".gem/requests/{name}.json", "invalid_route")


def _assert_directory(path: Path, code: str, *, create: bool = False) -> None:
    if create and not path.exists():
        try:
            path.mkdir(mode=0o700, exist_ok=True)
        except OSError as exc:
            _fail(code, f"cannot create {path.name}: {exc}")
    try:
        info = path.lstat()
    except OSError as exc:
        _fail(code, f"cannot access {path.name}: {exc}")
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        _fail(code, f"{path.name} must be a real directory")


def _safe_relative(raw: Any, field: str) -> str:
    if not isinstance(raw, str) or not raw or "\\" in raw or "\x00" in raw:
        _fail("unsafe_path", f"{field} must be a non-empty POSIX relative path")
    pure = PurePosixPath(raw)
    if (
        not pure.parts
        or pure.is_absolute()
        or any(part in {"", ".", ".."} for part in pure.parts)
    ):
        _fail("unsafe_path", f"unsafe {field}: {raw!r}")
    normalized = pure.as_posix()
    if normalized != raw:
        _fail("unsafe_path", f"non-canonical {field}: {raw!r}")
    if normalized == ".gem" or normalized.startswith(".gem/"):
        _fail("unsafe_path", f"managed metadata is not an authorized source: {raw!r}")
    return normalized


def _strings(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item for item in value
    ):
        _fail("invalid_workspace", f"{field} must be a list of non-empty strings")
    if len(value) != len(set(value)):
        _fail("invalid_workspace", f"{field} contains duplicates")
    return list(value)


def _read_source(
    root: Path, relative: str, limit: int = MAX_SOURCE_BYTES
) -> bytes | None:
    """Read through no-follow directory descriptors, bounding source size."""
    parts = PurePosixPath(relative).parts
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    directory_flags = flags | getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(root, directory_flags)
    try:
        for part in parts[:-1]:
            next_descriptor = os.open(part, directory_flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        try:
            source_fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=descriptor)
        except FileNotFoundError:
            return None
        try:
            info = os.fstat(source_fd)
            if not stat.S_ISREG(info.st_mode):
                _fail("unsafe_path", f"source is not a regular file: {relative!r}")
            if info.st_size > limit:
                _fail(
                    "source_too_large",
                    f"source exceeds {limit} bytes: {relative!r}",
                )
            chunks: list[bytes] = []
            remaining = limit + 1
            while remaining:
                chunk = os.read(source_fd, min(remaining, 64 * 1024))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            data = b"".join(chunks)
            if len(data) > limit:
                _fail(
                    "source_too_large",
                    f"source exceeds {limit} bytes: {relative!r}",
                )
            return data
        finally:
            os.close(source_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        _fail("unsafe_path", f"cannot safely read source {relative!r}: {exc}")
    finally:
        os.close(descriptor)


@dataclass(frozen=True)
class Graph:
    workspace_id: str
    revision: str
    policy_revision: str
    nodes: dict[str, dict[str, Any]]
    edges: list[dict[str, Any]]
    mandatory: list[str]
    texts: dict[str, str]
    hashes: dict[str, str]
    freshness: dict[str, str]

    def closure(
        self, seeds: Iterable[str], relations: Iterable[str] = HARD_RELATIONS
    ) -> list[str]:
        """Return seed plus prerequisite closure in deterministic breadth-first order."""
        allowed = frozenset(relations)
        if not allowed <= RELATIONS:
            _fail("invalid_relation", "closure contains an unknown relation")
        start = sorted(set(seeds))
        unknown = [node_id for node_id in start if node_id not in self.nodes]
        if unknown:
            _fail("unknown_node", f"unknown closure node: {unknown[0]}")
        outgoing: dict[str, list[str]] = {}
        for edge in self.edges:
            if edge["relation"] in allowed:
                outgoing.setdefault(edge["from"], []).append(edge["to"])
        seen = set(start)
        queue = deque(start)
        result = list(start)
        while queue:
            for target in sorted(outgoing.get(queue.popleft(), ())):
                if target not in seen:
                    seen.add(target)
                    result.append(target)
                    queue.append(target)
        return result

    def impact(self, changed: list[str]) -> dict[str, Any]:
        """Reverse-traverse hard dependencies from changed node IDs or source paths."""
        direct: set[str] = set()
        normalized: list[str] = []
        for item in sorted(set(changed)):
            if item in self.nodes:
                direct.add(item)
                normalized.append(item)
                continue
            path = _safe_relative(item, "changed source")
            if path not in self.hashes:
                _fail("unknown_source", f"changed source is not configured: {path}")
            normalized.append(path)
            direct.update(
                edge["from"]
                for edge in self.edges
                if edge["evidence"] == path and edge["relation"] in HARD_RELATIONS
            )
            direct.update(
                node_id for node_id, node in self.nodes.items() if node["path"] == path
            )

        reverse: dict[str, list[tuple[str, str]]] = {}
        for edge in self.edges:
            if edge["relation"] in HARD_RELATIONS:
                reverse.setdefault(edge["to"], []).append(
                    (edge["from"], edge["relation"])
                )
        queue = deque(sorted(direct))
        distance = {node_id: 0 for node_id in direct}
        paths: dict[str, list[str]] = {node_id: [node_id] for node_id in direct}
        while queue:
            target = queue.popleft()
            for dependent, _relation in sorted(reverse.get(target, ())):
                if dependent not in distance:
                    distance[dependent] = distance[target] + 1
                    paths[dependent] = paths[target] + [dependent]
                    queue.append(dependent)
        affected = sorted(distance, key=lambda node_id: (distance[node_id], node_id))
        return {
            "workspace_id": self.workspace_id,
            "graph_revision": self.revision,
            "changed": normalized,
            "direct": sorted(direct),
            "affected": affected,
            "transitive": [node_id for node_id in affected if node_id not in direct],
            "paths": {node_id: paths[node_id] for node_id in affected},
            "coverage": "configured_sources_only",
        }

    def index(self) -> dict[str, Any]:
        """Return disposable canonical index content."""
        return {
            "schema_version": 1,
            "workspace_id": self.workspace_id,
            "revision": self.revision,
            "policy_revision": self.policy_revision,
            "mandatory": list(self.mandatory),
            "nodes": [self.nodes[node_id] for node_id in sorted(self.nodes)],
            "edges": list(self.edges),
            "hashes": {path: self.hashes[path] for path in sorted(self.hashes)},
            "freshness": {
                node_id: self.freshness[node_id] for node_id in sorted(self.freshness)
            },
        }


def load_graph(root: Path, expected_id: str | None = None) -> Graph:
    """Validate canonical metadata, then read only explicitly configured sources."""
    root = Path(root)
    _assert_directory(root, "invalid_workspace")
    root = root.resolve(strict=True)
    gem = root / ".gem"
    _assert_directory(gem, "invalid_workspace")

    # Both authority files are fully validated before any configured source is read.
    workspace = _read_workspace_json(root, ".gem/workspace.json", "invalid_workspace")
    if (
        type(workspace.get("schema_version")) is not int
        or workspace["schema_version"] != 1
    ):
        _fail("unsupported_schema", "workspace schema_version must be integer 1")
    workspace_id = workspace.get("workspace_id")
    if not isinstance(workspace_id, str) or not workspace_id:
        _fail("invalid_workspace", "workspace_id must be a non-empty string")
    if expected_id is not None and expected_id != workspace_id:
        _fail("workspace_mismatch", "expected workspace ID does not match")
    records = _read_workspace_json(root, ".gem/records.json", "invalid_records")
    if type(records.get("schema_version")) is not int or records["schema_version"] != 1:
        _fail("unsupported_schema", "records schema_version must be integer 1")
    if records.get("workspace_id") != workspace_id:
        _fail("workspace_mismatch", "records belong to another workspace")

    workspace_id = cast(str, workspace_id)
    sources = [
        _safe_relative(value, "source")
        for value in _strings(workspace.get("sources"), "sources")
    ]
    if len(sources) > MAX_SOURCES:
        _fail("resource_limit", f"source inventory exceeds {MAX_SOURCES}")
    if len(sources) != len(set(sources)):
        _fail("invalid_workspace", "sources contain repeated normalized paths")
    mandatory = _strings(workspace.get("mandatory"), "mandatory")
    raw_nodes = records.get("nodes")
    raw_edges = records.get("edges")
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        _fail("invalid_records", "nodes and edges must be lists")
    if len(raw_nodes) + len(raw_edges) > MAX_RECORDS:
        _fail("resource_limit", f"record inventory exceeds {MAX_RECORDS}")

    nodes: dict[str, dict[str, Any]] = {}
    for raw in raw_nodes:
        if not isinstance(raw, dict):
            _fail("invalid_node", "each node must be an object")
        required = ("id", "kind", "title", "path", "sha256", "status")
        if any(not isinstance(raw.get(key), str) or not raw[key] for key in required):
            _fail(
                "invalid_node",
                "node requires non-empty id, kind, title, path, sha256, status",
            )
        node = dict(raw)
        node_id = node["id"]
        if node_id in nodes:
            _fail("duplicate_node", f"duplicate node ID: {node_id}")
        if node["kind"] not in KINDS or node["status"] not in STATUSES:
            _fail("invalid_node", f"invalid kind or status for {node_id}")
        node["path"] = _safe_relative(node["path"], "node path")
        if node["path"] not in sources:
            _fail(
                "unauthorized_source", f"node {node_id} references unconfigured source"
            )
        digest = node["sha256"]
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            _fail("invalid_node", f"node {node_id} has invalid sha256")
        tags = node.get("tags", [])
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            _fail("invalid_node", f"node {node_id} tags must be strings")
        nodes[node_id] = node
    if any(node_id not in nodes for node_id in mandatory):
        _fail("invalid_workspace", "mandatory references unknown node")

    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()
    for raw in raw_edges:
        if not isinstance(raw, dict) or any(
            not isinstance(raw.get(key), str)
            for key in ("from", "to", "relation", "evidence")
        ):
            _fail("invalid_edge", "edge requires string from, to, relation, evidence")
        edge = dict(raw)
        source, target, relation = edge["from"], edge["to"], edge["relation"]
        if source not in nodes or target not in nodes:
            _fail("invalid_edge", "edge endpoint does not exist")
        if source == target or relation not in RELATIONS:
            _fail("invalid_edge", "edge self-reference or relation is invalid")
        edge["evidence"] = _safe_relative(edge["evidence"], "edge evidence")
        if edge["evidence"] not in sources:
            _fail("unauthorized_source", "edge evidence is not configured")
        key = (source, relation, target)
        if key in seen_edges:
            _fail("duplicate_edge", f"duplicate edge: {key}")
        seen_edges.add(key)
        edges.append(edge)
    edges.sort(
        key=lambda edge: (edge["from"], edge["relation"], edge["to"], edge["evidence"])
    )
    _validate_hard_acyclic(nodes, edges)

    texts: dict[str, str] = {}
    hashes: dict[str, str] = {}
    inventory_bytes = 0
    for relative in sorted(sources):
        data = _read_source(root, relative)
        if data is None:
            hashes[relative] = ""
            continue
        inventory_bytes += len(data)
        if inventory_bytes > MAX_INVENTORY_BYTES:
            _fail(
                "resource_limit", f"source corpus exceeds {MAX_INVENTORY_BYTES} bytes"
            )
        try:
            texts[relative] = data.decode("utf-8")
        except UnicodeError as exc:
            _fail("invalid_source", f"cannot read UTF-8 source {relative!r}: {exc}")
        hashes[relative] = sha256(data).hexdigest()
    freshness = {
        node_id: (
            "missing"
            if not hashes[node["path"]]
            else "current"
            if hashes[node["path"]] == node["sha256"]
            else "stale"
        )
        for node_id, node in nodes.items()
    }
    verified_evidence: dict[str, set[str]] = {}
    for node_id, node in nodes.items():
        if node["status"] == "verified":
            verified_evidence.setdefault(node["path"], set()).add(node["sha256"])
    for edge in edges:
        evidence = edge["evidence"]
        explicit_digest = edge.get("evidence_sha256")
        if explicit_digest is not None and (
            not isinstance(explicit_digest, str)
            or len(explicit_digest) != 64
            or any(char not in "0123456789abcdef" for char in explicit_digest)
        ):
            _fail(
                "invalid_edge",
                "edge evidence_sha256 must be a lowercase SHA-256 digest",
            )
        enrolled = verified_evidence.get(evidence, set())
        if explicit_digest is None and not enrolled:
            _fail(
                "unverified_evidence",
                f"edge evidence is not enrolled by a verified node: {evidence}",
            )
        if explicit_digest is None and len(enrolled) > 1:
            _fail(
                "ambiguous_evidence",
                f"Specify the reviewed evidence digest for {evidence}",
            )
        expected_digest = explicit_digest or min(enrolled)
        current_digest = hashes[evidence]
        edge["evidence_sha256"] = expected_digest
        edge["evidence_freshness"] = (
            "missing"
            if not current_digest
            else "current"
            if current_digest == expected_digest
            else "stale"
        )
    policy_revision = sha256(_canonical(workspace)).hexdigest()
    revision_input = {"workspace": workspace, "records": records, "hashes": hashes}
    revision = sha256(_canonical(revision_input)).hexdigest()
    return Graph(
        workspace_id,
        revision,
        policy_revision,
        nodes,
        edges,
        mandatory,
        texts,
        hashes,
        freshness,
    )


def _validate_hard_acyclic(
    nodes: dict[str, dict[str, Any]], edges: list[dict[str, Any]]
) -> None:
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in nodes}
    for edge in edges:
        if edge["relation"] in HARD_RELATIONS:
            adjacency[edge["from"]].append(edge["to"])
    incoming = dict.fromkeys(nodes, 0)
    for targets in adjacency.values():
        for target in targets:
            incoming[target] += 1
    queue = deque(key for key, count in incoming.items() if count == 0)
    consumed = 0
    while queue:
        node_id = queue.popleft()
        consumed += 1
        for target in adjacency[node_id]:
            incoming[target] -= 1
            if incoming[target] == 0:
                queue.append(target)
    if consumed != len(nodes):
        _fail("dependency_cycle", "hard dependencies must form an acyclic graph")


@contextmanager
def open_local_cache(
    root: Path, expected_id: str | None, *, create: bool = True
) -> Iterator[int]:
    """Open the disposable store using the workspace's own directory."""
    root = Path(root)
    _assert_directory(root, "unsafe_cache")
    root = root.resolve(strict=True)
    gem = root / ".gem"
    _assert_directory(gem, "unsafe_cache")
    workspace = _read_workspace_json(root, ".gem/workspace.json", "invalid_workspace")
    workspace_id = workspace.get("workspace_id")
    if not isinstance(workspace_id, str) or not workspace_id:
        _fail("invalid_workspace", "workspace_id must be a non-empty string")
    if expected_id is not None and workspace_id != expected_id:
        _fail("workspace_mismatch", "cache cannot be written into another workspace")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    gem_fd = os.open(gem, flags)
    try:
        if create:
            try:
                os.mkdir(".local", mode=0o700, dir_fd=gem_fd)
            except FileExistsError:
                pass
        local_fd = os.open(".local", flags, dir_fd=gem_fd)
    except OSError as exc:
        if not create and isinstance(exc, FileNotFoundError):
            raise
        _fail("unsafe_cache", f"Cannot open the local cache: {exc}")
    finally:
        os.close(gem_fd)
    try:
        yield local_fd
    finally:
        os.close(local_fd)


def replace_cache_entry(local_fd: int, name: str, value: dict[str, Any]) -> None:
    """Atomically replace a regular file in an already opened cache directory."""
    temp_name = f".{name}-" + secrets.token_hex(16)
    temporary_exists = False
    try:
        try:
            info = os.stat(name, dir_fd=local_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(info.st_mode):
                _fail("unsafe_cache", f"{name} must be a regular cache file")
        fd = os.open(
            temp_name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=local_fd
        )
        temporary_exists = True
        with os.fdopen(fd, "wb") as handle:
            handle.write(_canonical(value) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, name, src_dir_fd=local_fd, dst_dir_fd=local_fd)
        temporary_exists = False
        os.fsync(local_fd)
    except OSError as exc:
        _fail("cache_write_failed", f"Cannot write {name}: {exc}")
    finally:
        if temporary_exists:
            os.unlink(temp_name, dir_fd=local_fd)


def build_index(root: Path, graph: Graph) -> Path:
    """Atomically replace the workspace-local disposable graph index."""
    with open_local_cache(root, graph.workspace_id) as local_fd:
        replace_cache_entry(local_fd, "graph.json", graph.index())
    return root.resolve() / ".gem" / ".local" / "graph.json"
