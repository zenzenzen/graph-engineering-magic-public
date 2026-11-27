from __future__ import annotations

import json
from pathlib import Path

import pytest

from graph_engineering_magic.core import GemError
from graph_engineering_magic import migration


def _code(error: GemError) -> str:
    return error.code


def test_plan_maps_only_curated_legacy_files_without_writing(tmp_path: Path) -> None:
    (tmp_path / ".icm" / "context").mkdir(parents=True)
    (tmp_path / ".icm" / "generated").mkdir()
    (tmp_path / ".icm" / "project.md").write_text("# Project\n", encoding="utf-8")
    (tmp_path / ".icm" / "context" / "domain.md").write_text(
        "# Domain\n", encoding="utf-8"
    )
    (tmp_path / ".icm" / "generated" / "map.md").write_text(
        "generated\n", encoding="utf-8"
    )

    proposal = migration.plan(tmp_path, "fixture")

    assert proposal["operation"] == "icm_migration"
    assert proposal["discovered"] == [".icm/context/domain.md", ".icm/project.md"]
    assert proposal["excluded"] == [".icm/generated/map.md"]
    assert all(
        node["kind"] == "document" and node["status"] == "draft"
        for node in proposal["proposed_nodes"]
    )
    assert proposal["proposed_edges"] == []
    assert not (tmp_path / ".gem").exists()


def test_empty_non_icm_workspace_gets_minimal_init(tmp_path: Path) -> None:
    proposal = migration.plan(tmp_path, "empty")

    assert proposal["operation"] == "init"
    assert proposal["source_hashes"] == {}
    assert proposal["proposed_nodes"] == []
    result = migration.apply(tmp_path, proposal)
    assert result["status"] == "applied"
    assert (
        json.loads((tmp_path / ".gem" / "workspace.json").read_text())["sources"] == []
    )
    assert (tmp_path / ".gem" / ".gitignore").read_text() == ".local/\n"


def test_apply_rejects_source_changed_after_approval(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("one\n", encoding="utf-8")
    proposal = migration.plan(tmp_path, "fixture")
    (tmp_path / "README.md").write_text("two\n", encoding="utf-8")

    with pytest.raises(GemError) as caught:
        migration.apply(tmp_path, proposal)

    assert _code(caught.value) == "migration_input_changed"
    assert not (tmp_path / ".gem").exists()


def test_apply_rejects_modified_plan_even_if_content_looks_valid(
    tmp_path: Path,
) -> None:
    proposal = migration.plan(tmp_path, "fixture")
    proposal["workspace_id"] = "other"

    with pytest.raises(GemError) as caught:
        migration.apply(tmp_path, proposal)

    assert _code(caught.value) == "migration_plan_modified"


def test_apply_never_clobbers_existing_gem(tmp_path: Path) -> None:
    proposal = migration.plan(tmp_path, "fixture")
    (tmp_path / ".gem").mkdir()
    sentinel = tmp_path / ".gem" / "owned.txt"
    sentinel.write_text("keep", encoding="utf-8")

    with pytest.raises(GemError) as caught:
        migration.apply(tmp_path, proposal)

    assert _code(caught.value) == "migration_collision"
    assert sentinel.read_text() == "keep"


def test_apply_cleans_partial_owned_write_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposal = migration.plan(tmp_path, "fixture")
    original = migration._exclusive_write
    calls = 0

    def fail_second(path: Path, data: bytes) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected")
        original(path, data)

    monkeypatch.setattr(migration, "_exclusive_write", fail_second)
    with pytest.raises(OSError, match="injected"):
        migration.apply(tmp_path, proposal)

    assert not (tmp_path / ".gem").exists()
    assert not list(tmp_path.glob(".gem.staging.*"))


def test_rollback_removes_only_unchanged_migration_outputs(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("source\n", encoding="utf-8")
    proposal = migration.plan(tmp_path, "fixture")
    migration.apply(tmp_path, proposal)

    result = migration.rollback(tmp_path)

    assert result["status"] == "rolled_back"
    assert not (tmp_path / ".gem").exists()
    assert (tmp_path / "README.md").read_text() == "source\n"


def test_rollback_refuses_intervening_edit_without_removing_anything(
    tmp_path: Path,
) -> None:
    proposal = migration.plan(tmp_path, "fixture")
    migration.apply(tmp_path, proposal)
    workspace = tmp_path / ".gem" / "workspace.json"
    records = tmp_path / ".gem" / "records.json"
    records_before = records.read_bytes()
    workspace.write_text("edited\n", encoding="utf-8")

    with pytest.raises(GemError) as caught:
        migration.rollback(tmp_path)

    assert _code(caught.value) == "rollback_conflict"
    assert workspace.read_text() == "edited\n"
    assert records.read_bytes() == records_before
    assert (tmp_path / ".gem" / "rollback.json").exists()


def test_rollback_clears_disposable_cache_then_allows_remigration(
    tmp_path: Path,
) -> None:
    proposal = migration.plan(tmp_path, "fixture")
    migration.apply(tmp_path, proposal)
    local = tmp_path / ".gem" / ".local"
    local.mkdir()
    (local / "graph.json").write_text("{}\n", encoding="utf-8")

    result = migration.rollback(tmp_path)

    assert result["status"] == "rolled_back"
    assert not (tmp_path / ".gem").exists()
    second = migration.plan(tmp_path, "fixture")
    assert migration.apply(tmp_path, second)["status"] == "applied"


def test_rollback_refuses_unknown_data_before_removing_managed_files(
    tmp_path: Path,
) -> None:
    proposal = migration.plan(tmp_path, "fixture")
    migration.apply(tmp_path, proposal)
    extra = tmp_path / ".gem" / "user.txt"
    extra.write_text("keep\n", encoding="utf-8")

    with pytest.raises(GemError) as caught:
        migration.rollback(tmp_path)

    assert _code(caught.value) == "rollback_conflict"
    assert extra.read_text() == "keep\n"
    assert (tmp_path / ".gem" / "workspace.json").exists()


def test_plan_is_bound_to_one_root_even_with_identical_layout(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "README.md").write_text("same\n", encoding="utf-8")
    (second / "README.md").write_text("same\n", encoding="utf-8")
    proposal = migration.plan(first, "fixture")

    with pytest.raises(GemError) as caught:
        migration.apply(second, proposal)

    assert _code(caught.value) == "migration_wrong_workspace"
    assert not (second / ".gem").exists()


def test_secret_like_parent_directory_is_excluded(tmp_path: Path) -> None:
    secret = tmp_path / ".icm" / "context" / "private-data"
    secret.mkdir(parents=True)
    (secret / "notes.md").write_text("do not ingest\n", encoding="utf-8")

    proposal = migration.plan(tmp_path, "fixture")

    assert proposal["discovered"] == []
    assert proposal["excluded"] == [".icm/context/private-data/notes.md"]


def test_source_read_bound_is_enforced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "README.md").write_text("12345", encoding="utf-8")
    monkeypatch.setattr(migration, "MAX_SOURCE_BYTES", 4)

    with pytest.raises(GemError) as caught:
        migration.plan(tmp_path, "fixture")

    assert _code(caught.value) == "source_too_large"


def test_malformed_receipt_array_returns_structured_error(tmp_path: Path) -> None:
    proposal = migration.plan(tmp_path, "fixture")
    migration.apply(tmp_path, proposal)
    receipt = tmp_path / ".gem" / "rollback.json"
    receipt.write_text("[]\n", encoding="utf-8")

    with pytest.raises(GemError) as caught:
        migration.rollback(tmp_path)

    assert _code(caught.value) == "rollback_unavailable"
    assert (tmp_path / ".gem" / "workspace.json").exists()


def test_stale_legacy_lockfile_does_not_block_apply(tmp_path: Path) -> None:
    proposal = migration.plan(tmp_path, "fixture")
    stale = tmp_path / ".gem.apply.lock"
    stale.write_text("stale\n", encoding="utf-8")

    assert migration.apply(tmp_path, proposal)["status"] == "applied"
    assert stale.read_text() == "stale\n"


def test_local_handoffs_survive_rollback_attempt(tmp_path):
    migration.apply(tmp_path, migration.plan(tmp_path, "fixture"))
    local = tmp_path / ".gem" / ".local"
    (local / "handoffs").mkdir(parents=True)
    handoff = local / "handoffs" / "manual.json"
    handoff.write_text("existing work")
    with pytest.raises(GemError) as failure:
        migration.rollback(tmp_path)
    assert failure.value.code == "rollback_conflict"
    assert handoff.read_text() == "existing work"
    assert (tmp_path / ".gem" / "workspace.json").is_file()
