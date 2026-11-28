"""Keep the latest two observations of source changes in the local cache."""

import fcntl
import json
import os
import stat
import sys
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from .core import (
    CHANGE_HISTORY_FILE,
    MAX_INVENTORY_BYTES,
    GemError,
    Graph,
    load_graph,
    open_local_cache,
    replace_cache_entry,
)


def _read_history(local_fd: int, workspace_id: str) -> dict[str, Any]:
    try:
        descriptor = os.open(
            CHANGE_HISTORY_FILE,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=local_fd,
        )
    except FileNotFoundError:
        return {}
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise GemError(
                "unsafe_cache", "Source change history must be a regular file."
            )
        if info.st_size > MAX_INVENTORY_BYTES:
            raise GemError("resource_limit", "Source change history is too large.")
        data = handle.read(info.st_size + 1)
    try:
        observation = json.loads(data)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(observation, dict) or observation.get("schema_version") != 1:
        return {}
    if observation.get("workspace_id") != workspace_id:
        raise GemError(
            "workspace_mismatch", "Source change history belongs to another workspace."
        )
    hashes = observation.get("hashes")
    if (
        not isinstance(hashes, dict)
        or any(
            digest is not None and not isinstance(digest, str)
            for digest in hashes.values()
        )
        or not isinstance(observation.get("changes"), list)
    ):
        return {}
    return observation


def _reviewed_baseline(
    graph: Graph, hashes: dict[str, str | None]
) -> dict[str, str | None]:
    reviewed: dict[str, set[str]] = defaultdict(set)
    for node in graph.nodes.values():
        if node["status"] == "verified":
            reviewed[node["path"]].add(node["sha256"])
    return {
        path: next(iter(reviewed[path])) if len(reviewed[path]) == 1 else digest
        for path, digest in hashes.items()
    }


def _remember_changes(local_fd: int, graph: Graph) -> None:
    observation = _read_history(local_fd, graph.workspace_id)
    current = {path: digest or None for path, digest in graph.hashes.items()}
    previous = (
        observation["hashes"] if observation else _reviewed_baseline(graph, current)
    )
    changes = observation.get("changes", [])[-2:]
    changed = {
        path: {"before": previous.get(path), "after": current.get(path)}
        for path in previous.keys() | current.keys()
        if previous.get(path) != current.get(path)
    }
    if changed:
        changes = [*changes, {"sources": changed}][-2:]
    updated = {
        "schema_version": 1,
        "workspace_id": graph.workspace_id,
        "hashes": current,
        "changes": changes,
    }
    if updated != observation:
        replace_cache_entry(local_fd, CHANGE_HISTORY_FILE, updated)


def load_pass_graph(
    root: Path, expected_id: str | None, *, create_cache: bool = True
) -> Graph:
    """Load current evidence and record changes in pass order when writable."""
    with ExitStack() as stack:
        try:
            local_fd = stack.enter_context(
                open_local_cache(root, expected_id, create=create_cache)
            )
            fcntl.flock(local_fd, fcntl.LOCK_EX)
        except (GemError, OSError) as exc:
            graph = load_graph(root, expected_id)
            if create_cache or not isinstance(exc, FileNotFoundError):
                print(f"Could not open source change history: {exc}", file=sys.stderr)
            return graph
        graph = load_graph(root, expected_id)
        try:
            _remember_changes(local_fd, graph)
        except (GemError, OSError, UnicodeError, ValueError) as exc:
            print(f"Could not update source change history: {exc}", file=sys.stderr)
        return graph
