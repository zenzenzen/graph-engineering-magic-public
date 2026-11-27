from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from graph_engineering_magic import handoff
from graph_engineering_magic.compiler import compile_packet
from graph_engineering_magic.core import GemError, build_index, load_graph


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    gem = root / ".gem"
    gem.mkdir(parents=True)
    sources = {
        "docs/policy.md": "Preserve source records.\n",
        "docs/task.md": "Prepare the bounded report.\n",
    }
    for relative, text in sources.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    nodes = [
        {
            "id": "policy.preserve",
            "kind": "policy",
            "title": "Preserve sources",
            "path": "docs/policy.md",
            "sha256": sha256(sources["docs/policy.md"].encode()).hexdigest(),
            "status": "verified",
        },
        {
            "id": "task.report",
            "kind": "task",
            "title": "Bounded report",
            "path": "docs/task.md",
            "sha256": sha256(sources["docs/task.md"].encode()).hexdigest(),
            "status": "verified",
        },
    ]
    _write_json(
        gem / "workspace.json",
        {
            "schema_version": 1,
            "workspace_id": "fixture",
            "sources": sorted(sources),
            "mandatory": ["policy.preserve"],
        },
    )
    _write_json(
        gem / "records.json",
        {
            "schema_version": 1,
            "workspace_id": "fixture",
            "nodes": nodes,
            "edges": [
                {
                    "from": "task.report",
                    "to": "policy.preserve",
                    "relation": "requires",
                    "evidence": "docs/task.md",
                }
            ],
        },
    )
    return root


def _request() -> dict:
    return {
        "workspace_id": "fixture",
        "objective": "prepare report",
        "seed_nodes": ["task.report"],
        "mode": "graph",
        "budget": 4000,
    }


def test_save_and_fresh_process_style_resume(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    saved = handoff.save(
        root, "fixture", "report-1", _request(), "Review the report with the user."
    )

    code = (
        "import json,sys; from pathlib import Path; "
        "from graph_engineering_magic.handoff import resume; "
        "print(json.dumps(resume(Path(sys.argv[1]), 'fixture', 'report-1')))"
    )
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(Path(__file__).parents[1] / "src")
    process = subprocess.run(
        [sys.executable, "-c", code, str(root)],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    resumed = json.loads(process.stdout)

    assert saved["status"] == "saved"
    assert saved["idempotent"] is False
    assert resumed["status"] == "ready"
    assert resumed["next_step"] == "Review the report with the user."
    assert {item["path"] for item in resumed["selected"]} == {
        "docs/policy.md",
        "docs/task.md",
    }
    assert resumed["claims_completed_work"] is False
    assert resumed["actions_replayed"] is False
    raw = (root / ".gem/.local/handoffs/report-1.json").read_text()
    assert "Preserve source records" not in raw


def test_wrong_workspace_identity_fails_before_resume(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    handoff.save(root, "fixture", "report-1", _request(), "Continue manually.")

    with pytest.raises(GemError) as caught:
        handoff.resume(root, "other", "report-1")

    assert caught.value.code == "workspace_mismatch"


def test_resume_without_store_is_read_only(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    with pytest.raises(GemError):
        handoff.resume(root, "fixture", "missing")

    assert not (root / ".gem/.local").exists()


def test_save_rejects_unknown_request_fields_without_persisting_them(
    tmp_path: Path,
) -> None:
    root = _workspace(tmp_path)
    request = _request()
    request["transcript"] = "irrelevant private history"

    with pytest.raises(GemError) as caught:
        handoff.save(root, "fixture", "report-1", request, "Continue manually.")

    assert caught.value.code == "invalid_handoff"
    assert not (root / ".gem/.local").exists()


def test_identical_retry_is_idempotent_but_conflicting_overwrite_fails(
    tmp_path: Path,
) -> None:
    root = _workspace(tmp_path)
    first = handoff.save(root, "fixture", "report-1", _request(), "Continue manually.")
    second = handoff.save(root, "fixture", "report-1", _request(), "Continue manually.")

    assert first["idempotent"] is False
    assert second["idempotent"] is True
    with pytest.raises(GemError) as caught:
        handoff.save(root, "fixture", "report-1", _request(), "Different next step.")
    assert caught.value.code == "handoff_conflict"


def test_concurrent_identical_retries_create_one_receipt(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    def save_once() -> dict:
        return handoff.save(
            root, "fixture", "parallel", _request(), "Continue manually."
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: save_once(), range(2)))

    assert sorted(result["idempotent"] for result in results) == [False, True]
    assert len(list((root / ".gem/.local/handoffs").glob("parallel.json"))) == 1
    assert not list((root / ".gem/.local/handoffs").glob("*.tmp"))


def test_stale_source_blocks_resume_and_does_not_return_next_step(
    tmp_path: Path,
) -> None:
    root = _workspace(tmp_path)
    handoff.save(root, "fixture", "report-1", _request(), "Continue manually.")
    (root / "docs/task.md").write_text("Changed after save.\n", encoding="utf-8")

    resumed = handoff.resume(root, "fixture", "report-1")

    assert resumed["status"] == "blocked"
    assert "next_step" not in resumed
    assert {change["code"] for change in resumed["changes"]} >= {
        "compile_blocked",
        "graph_changed",
    }


def test_tampered_receipt_is_rejected(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    handoff.save(root, "fixture", "report-1", _request(), "Continue manually.")
    receipt = root / ".gem/.local/handoffs/report-1.json"
    value = json.loads(receipt.read_text())
    value["next_step"] = "Injected action."
    receipt.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(GemError) as caught:
        handoff.resume(root, "fixture", "report-1")

    assert caught.value.code == "tampered_handoff"


def test_build_cache_coexists_with_handoff(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    graph = load_graph(root, "fixture")
    cache = build_index(root, graph)

    handoff.save(root, "fixture", "report-1", _request(), "Continue manually.")

    assert cache.exists()
    assert handoff.resume(root, "fixture", "report-1")["status"] == "ready"


def test_failed_publication_leaves_no_partial_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _workspace(tmp_path)

    def fail_link(*args, **kwargs):
        raise OSError("injected publication failure")

    monkeypatch.setattr(handoff.os, "link", fail_link)
    with pytest.raises(OSError, match="injected"):
        handoff.save(root, "fixture", "fault", _request(), "Continue manually.")

    store = root / ".gem/.local/handoffs"
    assert not (store / "fault.json").exists()
    assert not list(store.glob("*.tmp"))


def test_paired_continuity_experiment_reports_counts_without_cost_claims(
    tmp_path: Path,
) -> None:
    root = _workspace(tmp_path)
    request = _request()
    handoff.save(
        root, "fixture", "experiment", request, "Ask the user to approve the report."
    )
    resumed = handoff.resume(root, "fixture", "experiment")
    stateless = compile_packet(load_graph(root, "fixture"), request)

    metrics = {
        "stored_next_steps_retained": int(bool(resumed.get("next_step"))),
        "stateless_next_steps_retained": 0,
        "stored_required_source_pins": len(resumed["selected"]),
        "stateless_recompiled_sources": len(stateless["selected"]),
        "stateless_stored_source_pins": 0,
    }

    assert metrics == {
        "stored_next_steps_retained": 1,
        "stateless_next_steps_retained": 0,
        "stored_required_source_pins": 2,
        "stateless_recompiled_sources": 2,
        "stateless_stored_source_pins": 0,
    }
