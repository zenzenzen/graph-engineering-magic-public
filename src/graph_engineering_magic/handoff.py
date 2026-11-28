"""Private, source-verified continuity notes for one later manual resume.

A handoff records compilation inputs and evidence, not completed work.  Resume
loads and recompiles the workspace; it never executes the saved next step.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
from contextlib import contextmanager
from typing import Any, Never

from .compiler import compile_packet
from .core import GemError, load_graph
from .history import load_pass_graph


_SCHEMA_VERSION = 1
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_MAX_REQUEST_BYTES = 64 * 1024
_MAX_NEXT_STEP_BYTES = 4096
_MAX_RECEIPT_BYTES = 1024 * 1024
_REQUEST_FIELDS = frozenset(
    {
        "workspace_id",
        "objective",
        "seed_nodes",
        "seeds",
        "domains",
        "requested_paths",
        "mode",
        "task_id",
        "budget",
    }
)


def _fail(code: str, message: str) -> Never:
    raise GemError(code, message)


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        _fail("invalid_handoff", f"handoff data must be bounded JSON: {exc}")


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _validate_identity(expected_id: str) -> None:
    if not isinstance(expected_id, str) or not _KEY.fullmatch(expected_id):
        _fail(
            "invalid_workspace_id",
            "expected_id must be a safe 1-128 character identifier",
        )


def _validate_key(key: str) -> None:
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        _fail(
            "invalid_handoff_key",
            "handoff key must be a safe 1-128 character identifier",
        )


def _normalized_request(request: dict[str, Any], expected_id: str) -> dict[str, Any]:
    if not isinstance(request, dict):
        _fail("invalid_handoff", "request must be a JSON object")
    if request.get("workspace_id") != expected_id:
        _fail("workspace_mismatch", "request workspace_id must match expected_id")
    unknown = sorted(set(request) - _REQUEST_FIELDS)
    if unknown:
        _fail(
            "invalid_handoff",
            f"request contains fields not retained by handoff: {', '.join(unknown)}",
        )
    encoded = _canonical(request)
    if len(encoded) > _MAX_REQUEST_BYTES:
        _fail("handoff_too_large", "normalized request exceeds 64 KiB")
    return json.loads(encoded.decode("utf-8"))


def _receipt_digest(receipt: dict[str, Any]) -> str:
    return _digest(
        _canonical(
            {key: value for key, value in receipt.items() if key != "receipt_sha256"}
        )
    )


def _open_directory(
    name: str | Path, *, parent_fd: int | None = None, create: bool = False
) -> int:
    if create:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
        except OSError as exc:
            _fail(
                "unsafe_handoff_store",
                f"cannot create private handoff directory: {exc}",
            )
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        _fail(
            "unsafe_handoff_store",
            f"cannot open private handoff directory safely: {exc}",
        )


@contextmanager
def _store_fd(root: Path, *, create: bool):
    try:
        root_info = root.lstat()
    except OSError as exc:
        _fail("unsafe_handoff_store", f"cannot access workspace root: {exc}")
    if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode):
        _fail("unsafe_handoff_store", "workspace root must be a real directory")
    root_fd = _open_directory(root)
    gem_fd = local_fd = handoffs_fd = -1
    try:
        gem_fd = _open_directory(".gem", parent_fd=root_fd)
        local_fd = _open_directory(".local", parent_fd=gem_fd, create=create)
        handoffs_fd = _open_directory("handoffs", parent_fd=local_fd, create=create)
        yield handoffs_fd
    finally:
        for descriptor in (handoffs_fd, local_fd, gem_fd, root_fd):
            if descriptor >= 0:
                os.close(descriptor)


def _read_receipt(directory_fd: int, name: str) -> tuple[dict[str, Any], bytes]:
    try:
        info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            _fail("unsafe_handoff_receipt", "handoff receipt must be a regular file")
        if info.st_size > _MAX_RECEIPT_BYTES:
            _fail("handoff_too_large", "handoff receipt exceeds 1 MiB")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(name, flags, dir_fd=directory_fd)
        try:
            current = os.fstat(descriptor)
            if (
                not stat.S_ISREG(current.st_mode)
                or current.st_size > _MAX_RECEIPT_BYTES
            ):
                _fail("unsafe_handoff_receipt", "handoff receipt changed during read")
            raw = os.read(descriptor, _MAX_RECEIPT_BYTES + 1)
        finally:
            os.close(descriptor)
        value = json.loads(raw.decode("utf-8"))
    except GemError:
        raise
    except FileNotFoundError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        _fail("invalid_handoff_receipt", f"cannot read handoff receipt: {exc}")
    if not isinstance(value, dict):
        _fail("invalid_handoff_receipt", "handoff receipt must be a JSON object")
    supplied = value.get("receipt_sha256")
    if not isinstance(supplied, str) or supplied != _receipt_digest(value):
        _fail("tampered_handoff", "handoff receipt digest does not match its contents")
    return value, raw


def _selection(result: dict[str, Any]) -> list[dict[str, Any]]:
    selected = result.get("selected")
    if not isinstance(selected, list):
        _fail("invalid_compile_result", "compiler did not return selected evidence")
    output: list[dict[str, Any]] = []
    for item in selected:
        if not isinstance(item, dict):
            _fail("invalid_compile_result", "compiler selection is malformed")
        output.append(
            {
                "id": item.get("id"),
                "kind": item.get("kind"),
                "path": item.get("path"),
                "sha256": item.get("sha256"),
                "mandatory": item.get("mandatory"),
                "reasons": item.get("reasons", []),
                "expansion_paths": item.get("expansion_paths", []),
            }
        )
    return output


def save(
    root: Path,
    expected_id: str,
    key: str,
    request: dict[str, Any],
    next_step: str,
) -> dict[str, Any]:
    """Save one immutable continuity receipt after a ready compilation."""
    _validate_identity(expected_id)
    _validate_key(key)
    if not isinstance(next_step, str) or not next_step.strip():
        _fail("invalid_handoff", "next_step must be non-empty user-supplied text")
    if len(next_step.encode("utf-8")) > _MAX_NEXT_STEP_BYTES:
        _fail("handoff_too_large", "next_step exceeds 4096 UTF-8 bytes")
    normalized = _normalized_request(request, expected_id)
    graph = load_graph(Path(root), expected_id)
    compiled = compile_packet(graph, normalized)
    if compiled.get("status") != "ready":
        _fail("handoff_not_ready", "cannot save a handoff from a blocked compilation")
    selected = _selection(compiled)
    receipt: dict[str, Any] = {
        "schema_version": _SCHEMA_VERSION,
        "workspace_id": expected_id,
        "key": key,
        "scope": "continuity_note_and_context_check",
        "request": normalized,
        "request_sha256": _digest(_canonical(normalized)),
        "graph_revision": graph.revision,
        "policy_revision": graph.policy_revision,
        "selected": selected,
        "selected_sha256": _digest(_canonical(selected)),
        "next_step": next_step,
        "claims_completed_work": False,
        "actions_replayed": False,
    }
    receipt["receipt_sha256"] = _receipt_digest(receipt)
    encoded = _canonical(receipt) + b"\n"
    if len(encoded) > _MAX_RECEIPT_BYTES:
        _fail("handoff_too_large", "handoff receipt exceeds 1 MiB")
    root = Path(root)
    target = f"{key}.json"
    with _store_fd(root, create=True) as store_fd:
        try:
            existing, raw = _read_receipt(store_fd, target)
        except FileNotFoundError:
            pass
        else:
            if raw.rstrip(b"\n") == encoded.rstrip(b"\n") and existing == receipt:
                return {
                    "status": "saved",
                    "idempotent": True,
                    "key": key,
                    "receipt_sha256": receipt["receipt_sha256"],
                }
            _fail(
                "handoff_conflict",
                "handoff key already has a different immutable receipt",
            )

        temporary = f".{key}.{secrets.token_hex(12)}.tmp"
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=store_fd
        )
        try:
            try:
                with os.fdopen(descriptor, "wb", closefd=False) as handle:
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
            finally:
                os.close(descriptor)
            idempotent = False
            try:
                os.link(
                    temporary,
                    target,
                    src_dir_fd=store_fd,
                    dst_dir_fd=store_fd,
                    follow_symlinks=False,
                )
            except FileExistsError:
                existing, raw = _read_receipt(store_fd, target)
                if raw.rstrip(b"\n") != encoded.rstrip(b"\n") or existing != receipt:
                    _fail(
                        "handoff_conflict",
                        "concurrent save used the handoff key differently",
                    )
                idempotent = True
            return {
                "status": "saved",
                "idempotent": idempotent,
                "key": key,
                "receipt_sha256": receipt["receipt_sha256"],
            }
        finally:
            try:
                os.unlink(temporary, dir_fd=store_fd)
            except FileNotFoundError:
                pass


def resume(root: Path, expected_id: str, key: str) -> dict[str, Any]:
    """Recompile a saved note and return it only when every pin still matches."""
    _validate_identity(expected_id)
    _validate_key(key)
    root = Path(root)
    graph = load_pass_graph(root, expected_id, create_cache=False)
    with _store_fd(root, create=False) as store_fd:
        receipt, _ = _read_receipt(store_fd, f"{key}.json")
    if (
        receipt.get("schema_version") != _SCHEMA_VERSION
        or receipt.get("workspace_id") != expected_id
        or receipt.get("key") != key
    ):
        _fail(
            "handoff_identity_mismatch",
            "handoff receipt identity does not match this workspace and key",
        )
    request = receipt.get("request")
    if not isinstance(request, dict) or receipt.get("request_sha256") != _digest(
        _canonical(request)
    ):
        _fail("tampered_handoff", "stored request pin is invalid")
    request = _normalized_request(request, expected_id)
    next_step = receipt.get("next_step")
    if (
        not isinstance(next_step, str)
        or not next_step.strip()
        or len(next_step.encode("utf-8")) > _MAX_NEXT_STEP_BYTES
    ):
        _fail("invalid_handoff_receipt", "stored next_step is invalid")
    compiled = compile_packet(graph, request)
    selected = _selection(compiled) if compiled.get("status") == "ready" else []
    changes: list[dict[str, Any]] = []
    if compiled.get("status") != "ready":
        changes.append(
            {
                "code": "compile_blocked",
                "blockers": compiled.get("manifest", {}).get("blockers", []),
            }
        )
    if graph.policy_revision != receipt.get("policy_revision"):
        changes.append({"code": "policy_changed"})
    if graph.revision != receipt.get("graph_revision"):
        changes.append({"code": "graph_changed"})
    if selected != receipt.get("selected") or _digest(
        _canonical(selected)
    ) != receipt.get("selected_sha256"):
        changes.append({"code": "selection_or_dependency_changed"})
    if changes:
        return {
            "status": "blocked",
            "workspace_id": expected_id,
            "key": key,
            "changes": changes,
            "actions_replayed": False,
            "scope": "continuity_note_and_context_check",
        }
    return {
        "status": "ready",
        "workspace_id": expected_id,
        "key": key,
        "request": request,
        "next_step": next_step,
        "selected": selected,
        "receipt_sha256": receipt.get("receipt_sha256"),
        "claims_completed_work": False,
        "actions_replayed": False,
        "scope": "continuity_note_and_context_check",
    }
