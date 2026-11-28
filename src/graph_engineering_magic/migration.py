"""Conservative, additive migration from legacy ICM workspaces.

Migration never edits legacy files.  A plan is a byte-hash-pinned proposal;
applying it creates a new ``.gem`` directory only when every observed input is
unchanged.  Legacy documents become draft document nodes.  More specific
types and relationships require later human review.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
from contextlib import contextmanager
import fcntl
from typing import Any, Never, Iterator

from .core import (
    CHANGE_HISTORY_FILE,
    GemError,
    MAX_SOURCE_BYTES,
    MAX_SOURCES,
    MAX_INVENTORY_BYTES,
    _read_source,
)


_PLAN_SCHEMA = 1
_SKIP_PARTS = {".git", ".gem", ".local", "node_modules", "vendor", "__pycache__"}
_GENERATED_ICM = ".icm/generated/"
_CURATED_ICM_DIRS = {
    "catalog",
    "context",
    "contracts",
    "factories",
    "gates",
    "handoffs",
    "pipeline",
    "products",
    "shelf",
    "shelves",
    "system",
    "tasks",
}
_CURATED_ICM_ROOTS = {
    "CONTEXT.md",
    "INDEX.md",
    "catalog.md",
    "project.md",
    "routes.json",
    "system-map.md",
}
_SECRET_NAME = re.compile(
    r"(^|[._-])(secrets?|tokens?|credentials?|passwords?|private|env)([._-]|$)", re.I
)


def _fail(code: str, message: str) -> Never:
    raise GemError(code, message)


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_regular(root: Path, relative: str) -> bytes:
    data = _read_source(root, relative, MAX_SOURCE_BYTES)
    if data is None:
        _fail("migration_input_changed", f"Source disappeared: {relative}")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as error:
        _fail("invalid_source", f"Cannot enroll non-UTF-8 source {relative}: {error}")
    return data


def _safe_root(root: Path) -> Path:
    if root.is_symlink():
        _fail("invalid_workspace", "Expected a real workspace directory")
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        _fail("invalid_workspace", f"workspace root is unavailable: {exc}")
    if not resolved.is_dir():
        _fail("invalid_workspace", "workspace root must be a directory")
    return resolved


def _validate_workspace_id(workspace_id: str) -> None:
    if not isinstance(workspace_id, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", workspace_id
    ):
        _fail(
            "invalid_workspace_id",
            "workspace_id must be 1-128 safe identifier characters",
        )


def _inventory(root: Path) -> tuple[list[str], dict[str, str], list[str]]:
    """Return candidate sources, hashes, and explicitly excluded ICM paths."""
    candidates: list[Path] = []
    excluded: list[str] = []
    icm = root / ".icm"
    if icm.exists():
        if icm.is_symlink() or not icm.is_dir():
            _fail("unsafe_legacy_workspace", ".icm must be a real directory")
        for path in sorted(icm.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                excluded.append(relative)
                continue
            if not path.is_file():
                continue
            if relative.startswith(_GENERATED_ICM):
                excluded.append(relative)
            elif any(_SECRET_NAME.search(part) for part in path.relative_to(icm).parts):
                excluded.append(relative)
            elif path.suffix.lower() in {".md", ".json"} and (
                len(path.relative_to(icm).parts) == 1
                and path.name in _CURATED_ICM_ROOTS
                or path.relative_to(icm).parts[0] in _CURATED_ICM_DIRS
            ):
                candidates.append(path)
            else:
                excluded.append(relative)
    else:
        # Init mode is intentionally small.  Existing human-authored entry
        # points may seed the graph, but migration never creates or edits one.
        for name in ("README.md", "AGENTS.md"):
            path = root / name
            if path.exists() and not path.is_symlink() and path.is_file():
                candidates.append(path)

    sources: list[str] = []
    hashes: dict[str, str] = {}
    total_bytes = 0
    if len(candidates) > MAX_SOURCES:
        _fail(
            "migration_inventory_too_large",
            f"migration inventory exceeds {MAX_SOURCES} sources",
        )
    for path in candidates:
        relative = path.relative_to(root).as_posix()
        if any(part in _SKIP_PARTS for part in PurePosixPath(relative).parts):
            excluded.append(relative)
            continue
        data = _read_regular(root, relative)
        total_bytes += len(data)
        if total_bytes > MAX_INVENTORY_BYTES:
            _fail(
                "migration_inventory_too_large",
                f"migration sources exceed {MAX_INVENTORY_BYTES} total bytes",
            )
        sources.append(relative)
        hashes[relative] = _digest(data)
    return sorted(sources), dict(sorted(hashes.items())), sorted(set(excluded))


def _node_id(relative: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", ".", relative.lower()).strip(".") or "root"
    suffix = _digest(relative.encode())[:10]
    return f"legacy.document.{stem}.{suffix}"


def _title(relative: str) -> str:
    name = PurePosixPath(relative).stem.replace("_", " ").replace("-", " ").strip()
    return name or relative


def _plan_payload(plan: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in plan.items() if key != "plan_sha256"}


def _plan_digest(plan: dict[str, Any]) -> str:
    return _digest(_json_bytes(_plan_payload(plan)))


def plan(root: Path, workspace_id: str) -> dict[str, Any]:
    """Inspect *root* and return a deterministic, non-mutating proposal."""
    root = _safe_root(Path(root))
    _validate_workspace_id(workspace_id)
    if (root / ".gem").exists():
        _fail(
            "migration_collision", ".gem already exists; refusing to plan an overwrite"
        )

    sources, source_hashes, excluded = _inventory(root)
    mode = "icm_migration" if (root / ".icm").is_dir() else "init"
    nodes = [
        {
            "id": _node_id(relative),
            "kind": "document",
            "title": _title(relative),
            "path": relative,
            "sha256": source_hashes[relative],
            "status": "draft",
            "tags": ["legacy-icm"] if mode == "icm_migration" else ["bootstrap"],
        }
        for relative in sources
    ]
    workspace = {
        "schema_version": 1,
        "workspace_id": workspace_id,
        "sources": sources,
        "mandatory": [],
    }
    records = {
        "schema_version": 1,
        "workspace_id": workspace_id,
        "nodes": nodes,
        "edges": [],
    }
    writes = {
        ".gem/.gitignore": _digest(b".local/\n"),
        ".gem/records.json": _digest(_json_bytes(records)),
        ".gem/workspace.json": _digest(_json_bytes(workspace)),
    }
    proposal: dict[str, Any] = {
        "schema_version": _PLAN_SCHEMA,
        "operation": mode,
        "workspace_id": workspace_id,
        # Opaque local binding prevents applying an approved plan to another
        # checkout with identical bytes without disclosing its absolute path.
        "root_fingerprint": _digest(os.fsencode(str(root))),
        "source_hashes": source_hashes,
        "discovered": sources,
        "mappings": [
            {
                "source": node["path"],
                "node_id": node["id"],
                "kind": "document",
                "status": "draft",
            }
            for node in nodes
        ],
        "proposed_nodes": nodes,
        "proposed_edges": [],
        "unresolved": (
            ["No legacy ICM workspace found; generated a minimal init proposal."]
            if mode == "init"
            else ["Semantic node kinds and relationships require explicit review."]
        ),
        "excluded": excluded,
        "legacy_shapes": sorted(
            {
                part
                for relative in sources
                for part in PurePosixPath(relative).parts
                if part in _CURATED_ICM_DIRS
            }
        ),
        "writes": writes,
    }
    proposal["plan_sha256"] = _plan_digest(proposal)
    return proposal


def _validate_plan(
    root: Path, proposal: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(proposal, dict) or proposal.get("schema_version") != _PLAN_SCHEMA:
        _fail("invalid_migration_plan", "unsupported migration plan")
    supplied = proposal.get("plan_sha256")
    if not isinstance(supplied, str) or supplied != _plan_digest(proposal):
        _fail(
            "migration_plan_modified",
            "migration plan digest does not match its contents",
        )
    workspace_id = proposal.get("workspace_id")
    if not isinstance(workspace_id, str):
        _fail("invalid_workspace_id", "workspace_id must be a string")
    _validate_workspace_id(workspace_id)
    # Re-inventory only trusted, locally selected paths and compare the entire
    # deterministic proposal before consulting any proposal-supplied path.
    current = plan(root, workspace_id)
    if proposal != current:
        if proposal.get("root_fingerprint") != current.get("root_fingerprint"):
            _fail(
                "migration_wrong_workspace",
                "migration plan is bound to a different workspace root",
            )
        if proposal.get("plan_sha256") != current.get("plan_sha256"):
            _fail(
                "migration_input_changed",
                "workspace or migration proposal changed after planning",
            )
        _fail(
            "migration_plan_modified",
            "migration plan differs from the current deterministic proposal",
        )
    workspace = {
        "schema_version": 1,
        "workspace_id": workspace_id,
        "sources": current["discovered"],
        "mandatory": [],
    }
    records = {
        "schema_version": 1,
        "workspace_id": workspace_id,
        "nodes": current["proposed_nodes"],
        "edges": current["proposed_edges"],
    }
    return workspace, records


def _exclusive_write(path: Path, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        os.close(descriptor)


@contextmanager
def _workspace_lock(root: Path) -> Iterator[None]:
    """Hold a process-scoped advisory lock without leaving workspace files."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(root, flags)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _fail(
                "migration_busy",
                "another migration or rollback holds the workspace lock",
            )
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def apply(root: Path, plan: dict[str, Any]) -> dict[str, Any]:
    """Apply an approved plan by exclusively creating ``.gem``."""
    root = _safe_root(Path(root))
    gem = root / ".gem"
    staging: Path | None = None
    with _workspace_lock(root):
        # Recheck under our migration lock so another cooperating operation
        # cannot change the approved inputs between validation and creation.
        workspace, records = _validate_plan(root, plan)
        if gem.exists() or gem.is_symlink():
            _fail("migration_collision", ".gem already exists; no files were changed")
        try:
            staging = Path(tempfile.mkdtemp(prefix=".gem.staging.", dir=root))
            os.chmod(staging, 0o700)
            payloads = {
                ".gitignore": b".local/\n",
                "workspace.json": _json_bytes(workspace),
                "records.json": _json_bytes(records),
            }
            for name, data in payloads.items():
                _exclusive_write(staging / name, data)
            rollback = {
                "schema_version": 1,
                "workspace_id": plan["workspace_id"],
                "plan_sha256": plan["plan_sha256"],
                "created": {
                    f".gem/{name}": _digest(data)
                    for name, data in sorted(payloads.items())
                },
            }
            _exclusive_write(staging / "rollback.json", _json_bytes(rollback))
            directory_fd = os.open(staging, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            if gem.exists() or gem.is_symlink():
                _fail(
                    "migration_collision",
                    ".gem appeared during apply; no files were changed",
                )
            os.rename(staging, gem)
            staging = None
        finally:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
    return {
        "status": "applied",
        "workspace_id": plan["workspace_id"],
        "plan_sha256": plan["plan_sha256"],
        "created": [
            ".gem/.gitignore",
            ".gem/records.json",
            ".gem/rollback.json",
            ".gem/workspace.json",
        ],
    }


def rollback(root: Path) -> dict[str, Any]:
    """Remove only unchanged files recorded by the migration manifest."""
    root = _safe_root(Path(root))
    gem = root / ".gem"
    with _workspace_lock(root):
        if gem.is_symlink() or not gem.is_dir():
            _fail("rollback_unavailable", ".gem is missing or is not a real directory")
        manifest_path = gem / "rollback.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            _fail("rollback_unavailable", "no safe rollback manifest exists")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            _fail("rollback_unavailable", f"rollback manifest is unreadable: {exc}")
        if not isinstance(manifest, dict):
            _fail("rollback_unavailable", "rollback manifest must be a JSON object")
        created = manifest.get("created")
        if manifest.get("schema_version") != 1 or not isinstance(created, dict):
            _fail("rollback_unavailable", "rollback manifest has an unsupported shape")
        expected_targets = {
            ".gem/.gitignore",
            ".gem/records.json",
            ".gem/workspace.json",
        }
        if set(created) != expected_targets or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in created.items()
        ):
            _fail(
                "rollback_unavailable",
                "rollback manifest does not name the exact migration outputs",
            )

        allowed_names = {
            ".gitignore",
            ".local",
            "records.json",
            "rollback.json",
            "workspace.json",
        }
        unknown = sorted(
            path.name for path in gem.iterdir() if path.name not in allowed_names
        )
        if unknown:
            _fail(
                "rollback_conflict", f".gem contains unowned data: {', '.join(unknown)}"
            )
        cache = gem / ".local"
        if cache.is_symlink() or (cache.exists() and not cache.is_dir()):
            _fail("rollback_conflict", "Local cache path is not a real directory")
        cache_outputs = list(cache.iterdir()) if cache.is_dir() else []
        if any(
            p.name not in {"graph.json", CHANGE_HISTORY_FILE}
            or p.is_symlink()
            or not p.is_file()
            for p in cache_outputs
        ):
            _fail(
                "rollback_conflict", "Preserve additional local files before rollback"
            )

        targets: list[Path] = []
        for relative, expected in sorted(created.items()):
            target = root / relative
            if target.is_symlink() or not target.is_file():
                _fail(
                    "rollback_conflict",
                    f"created file is missing or replaced: {relative}",
                )
            if _digest(target.read_bytes()) != expected:
                _fail(
                    "rollback_conflict",
                    f"created file has intervening edits: {relative}",
                )
            targets.append(target)
        # Detach the validated directory atomically. A reader sees the whole
        # workspace or no workspace, even if the process stops during cleanup.
        removed = sorted(created) + [".gem/rollback.json"]
        if cache.exists():
            removed += [f".gem/.local/{file.name}" for file in cache_outputs] + [
                ".gem/.local/"
            ]
        temp_dir = Path(tempfile.mkdtemp(prefix=".gem.rollback.", dir=root))
        retired = temp_dir / "retired"
        os.rename(gem, retired)
        for child in cache_outputs:
            (retired / ".local" / child.name).unlink()
        if (retired / ".local").is_dir():
            (retired / ".local").rmdir()
        for target in targets:
            (retired / target.name).unlink()
        (retired / manifest_path.name).unlink()
        retired.rmdir()
        temp_dir.rmdir()
    return {
        "status": "rolled_back",
        "workspace_id": manifest.get("workspace_id"),
        "removed": removed,
        "preserved": [],
    }
