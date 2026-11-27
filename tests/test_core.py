from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest

from graph_engineering_magic.core import GemError, build_index, load_graph


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    gem = root / ".gem"
    gem.mkdir(parents=True)
    sources = {
        "docs/policy.md": "policy\n",
        "docs/requirement.md": "requirement\n",
        "docs/task.md": "task\n",
        "docs/artifact.md": "artifact\n",
    }
    for relative, text in sources.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    nodes = []
    for node_id, kind, relative in (
        ("policy.security", "policy", "docs/policy.md"),
        ("requirement.safe", "requirement", "docs/requirement.md"),
        ("task.build", "task", "docs/task.md"),
        ("artifact.output", "artifact", "docs/artifact.md"),
    ):
        nodes.append(
            {
                "id": node_id,
                "kind": kind,
                "title": node_id,
                "path": relative,
                "sha256": sha256(sources[relative].encode()).hexdigest(),
                "status": "verified",
            }
        )
    _write(
        gem / "workspace.json",
        {
            "schema_version": 1,
            "workspace_id": "fixture",
            "sources": sorted(sources),
            "mandatory": ["policy.security"],
        },
    )
    _write(
        gem / "records.json",
        {
            "schema_version": 1,
            "workspace_id": "fixture",
            "nodes": nodes,
            "edges": [
                {
                    "from": "requirement.safe",
                    "to": "policy.security",
                    "relation": "requires",
                    "evidence": "docs/requirement.md",
                },
                {
                    "from": "task.build",
                    "to": "requirement.safe",
                    "relation": "depends_on",
                    "evidence": "docs/task.md",
                },
                {
                    "from": "artifact.output",
                    "to": "task.build",
                    "relation": "derived_from",
                    "evidence": "docs/artifact.md",
                },
            ],
        },
    )
    return root


def mutate_json(path: Path, operation) -> None:
    value = json.loads(path.read_text())
    operation(value)
    _write(path, value)


def test_load_closure_impact_and_deterministic_index(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    graph = load_graph(root, "fixture")
    assert graph.closure(["artifact.output"]) == [
        "artifact.output",
        "task.build",
        "requirement.safe",
        "policy.security",
    ]
    impact = graph.impact(["docs/policy.md"])
    assert impact["direct"] == ["policy.security"]
    assert impact["transitive"] == ["requirement.safe", "task.build", "artifact.output"]
    first = build_index(root, graph).read_bytes()
    second_graph = load_graph(root, "fixture")
    second = build_index(root, second_graph).read_bytes()
    assert first == second
    assert second_graph.revision == graph.revision
    assert all(edge["evidence_freshness"] == "current" for edge in graph.edges)


def test_stale_and_missing_sources_are_explicit(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    (root / "docs/task.md").write_text("changed\n")
    (root / "docs/artifact.md").unlink()
    graph = load_graph(root)
    assert graph.freshness["task.build"] == "stale"
    assert graph.freshness["artifact.output"] == "missing"
    assert "docs/artifact.md" not in graph.texts
    by_source = {edge["evidence"]: edge["evidence_freshness"] for edge in graph.edges}
    assert by_source["docs/task.md"] == "stale"
    assert by_source["docs/artifact.md"] == "missing"


@pytest.mark.parametrize(
    "bad_path",
    ["../secret.md", "/tmp/secret.md", ".gem/records.json", "docs\\policy.md"],
)
def test_unsafe_configured_paths_fail(tmp_path: Path, bad_path: str) -> None:
    root = workspace(tmp_path)
    mutate_json(
        root / ".gem/workspace.json", lambda value: value["sources"].append(bad_path)
    )
    with pytest.raises(GemError, match="path|source") as error:
        load_graph(root)
    assert error.value.code == "unsafe_path"


def test_source_symlink_escape_fails(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    (root / "docs/policy.md").unlink()
    (root / "docs/policy.md").symlink_to(tmp_path / "outside.md")
    (tmp_path / "outside.md").write_text("policy\n")
    with pytest.raises(GemError) as error:
        load_graph(root)
    assert error.value.code == "unsafe_path"


def test_config_symlink_fails_before_sources_are_read(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    records = root / ".gem/records.json"
    elsewhere = tmp_path / "records.json"
    records.replace(elsewhere)
    records.symlink_to(elsewhere)
    (root / "docs/policy.md").chmod(0)
    try:
        with pytest.raises(GemError) as error:
            load_graph(root)
        assert error.value.code == "invalid_records"
    finally:
        (root / "docs/policy.md").chmod(0o600)


def test_wrong_workspace_and_unconfigured_evidence_fail(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    with pytest.raises(GemError) as error:
        load_graph(root, "other")
    assert error.value.code == "workspace_mismatch"
    mutate_json(
        root / ".gem/records.json",
        lambda value: value["edges"][0].update(evidence="docs/nope.md"),
    )
    with pytest.raises(GemError) as error:
        load_graph(root)
    assert error.value.code == "unauthorized_source"


def test_evidence_requires_verified_enrollment(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    mutate_json(
        root / ".gem/records.json",
        lambda value: value["nodes"][1].update(status="draft"),
    )
    with pytest.raises(GemError) as error:
        load_graph(root)
    assert error.value.code == "unverified_evidence"


def test_bool_schema_version_and_large_source_fail(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    mutate_json(
        root / ".gem/workspace.json", lambda value: value.update(schema_version=True)
    )
    with pytest.raises(GemError) as error:
        load_graph(root)
    assert error.value.code == "unsupported_schema"

    root = workspace(tmp_path / "large")
    with (root / "docs/policy.md").open("wb") as handle:
        handle.truncate(4 * 1024 * 1024 + 1)
    with pytest.raises(GemError) as error:
        load_graph(root)
    assert error.value.code == "source_too_large"


def test_duplicate_invalid_endpoint_and_cycle_fail(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    mutate_json(
        root / ".gem/records.json",
        lambda value: value["nodes"].append(dict(value["nodes"][0])),
    )
    with pytest.raises(GemError) as error:
        load_graph(root)
    assert error.value.code == "duplicate_node"

    root = workspace(tmp_path / "endpoint")
    mutate_json(
        root / ".gem/records.json", lambda value: value["edges"][0].update(to="missing")
    )
    with pytest.raises(GemError) as error:
        load_graph(root)
    assert error.value.code == "invalid_edge"

    root = workspace(tmp_path / "cycle")
    mutate_json(
        root / ".gem/records.json",
        lambda value: value["edges"].append(
            {
                "from": "policy.security",
                "to": "artifact.output",
                "relation": "depends_on",
                "evidence": "docs/policy.md",
            }
        ),
    )
    with pytest.raises(GemError) as error:
        load_graph(root)
    assert error.value.code == "dependency_cycle"


def test_cache_rejects_symlink_target_and_wrong_workspace(tmp_path: Path) -> None:
    root = workspace(tmp_path)
    graph = load_graph(root)
    local = root / ".gem/.local"
    local.mkdir()
    outside = tmp_path / "outside-cache"
    outside.write_text("preserve")
    (local / "graph.json").symlink_to(outside)
    with pytest.raises(GemError) as error:
        build_index(root, graph)
    assert error.value.code == "unsafe_cache"
    assert outside.read_text() == "preserve"

    other = workspace(tmp_path / "other")
    mutate_json(
        other / ".gem/workspace.json", lambda value: value.update(workspace_id="other")
    )
    mutate_json(
        other / ".gem/records.json", lambda value: value.update(workspace_id="other")
    )
    with pytest.raises(GemError) as error:
        build_index(other, graph)
    assert error.value.code == "workspace_mismatch"


def test_unknown_impact_source_and_relation_fail(tmp_path: Path) -> None:
    graph = load_graph(workspace(tmp_path))
    with pytest.raises(GemError) as error:
        graph.impact(["docs/unknown.md"])
    assert error.value.code == "unknown_source"
    with pytest.raises(GemError) as error:
        graph.closure(["task.build"], ["invented"])
    assert error.value.code == "invalid_relation"


def test_independent_relationship_evidence_changes_impact(tmp_path):
    root = workspace(tmp_path)
    evidence = "docs/review.md"
    (root / evidence).write_text("The build is bound by the enrolled requirement.\n")
    mutate_json(
        root / ".gem/workspace.json", lambda value: value["sources"].append(evidence)
    )
    mutate_json(
        root / ".gem/records.json",
        lambda value: value["edges"][1].update(
            evidence=evidence,
            evidence_sha256=sha256((root / evidence).read_bytes()).hexdigest(),
        ),
    )
    assert load_graph(root).impact([evidence])["affected"] == [
        "task.build",
        "artifact.output",
    ]
    (root / evidence).unlink()
    assert load_graph(root).impact([evidence])["direct"] == ["task.build"]


def test_missing_parent_is_missing_evidence(tmp_path):
    root = workspace(tmp_path)
    (root / "docs").rename(root / "moved")
    assert set(load_graph(root).freshness.values()) == {"missing"}


def test_identity_checked_before_project_records(tmp_path):
    root = workspace(tmp_path)
    (root / ".gem/records.json").write_text("unreadable")
    with pytest.raises(GemError) as failure:
        load_graph(root, "another-scope")
    assert failure.value.code == "workspace_mismatch"
