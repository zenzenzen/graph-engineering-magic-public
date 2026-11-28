from dataclasses import dataclass

import pytest

from graph_engineering_magic.compiler import compile_packet
from graph_engineering_magic.core import GemError


@dataclass
class FakeGraph:
    workspace_id: str = "billing-fixture"
    revision: str = "graph-r1"
    policy_revision: str = "policy-r1"
    nodes: dict | None = None
    edges: list | None = None
    mandatory: list | None = None
    texts: dict | None = None
    hashes: dict | None = None
    freshness: dict | None = None

    def __post_init__(self):
        self.nodes = self.nodes or {
            "policy.safety": {
                "id": "policy.safety",
                "kind": "policy",
                "title": "Safety",
                "path": "policy.md",
                "sha256": "p",
                "status": "verified",
            },
            "task.reconcile": {
                "id": "task.reconcile",
                "kind": "task",
                "title": "Reconcile invoices",
                "path": "task.md",
                "sha256": "t",
                "status": "verified",
                "tags": ["billing"],
            },
            "decision.dedupe": {
                "id": "decision.dedupe",
                "kind": "decision",
                "title": "Deduplicate",
                "path": "decision.md",
                "sha256": "d",
                "status": "verified",
                "tags": ["billing"],
            },
            "requirement.exact": {
                "id": "requirement.exact",
                "kind": "requirement",
                "title": "Exact cents",
                "path": "requirement.md",
                "sha256": "r",
                "status": "verified",
            },
            "document.marketing": {
                "id": "document.marketing",
                "kind": "document",
                "title": "Marketing",
                "path": "marketing.md",
                "sha256": "m",
                "status": "verified",
            },
        }
        self.edges = self.edges or [
            {
                "from": "task.reconcile",
                "to": "decision.dedupe",
                "relation": "depends_on",
                "evidence": "task.md",
            },
            {
                "from": "decision.dedupe",
                "to": "requirement.exact",
                "relation": "depends_on",
                "evidence": "decision.md",
            },
        ]
        self.mandatory = self.mandatory or ["policy.safety"]
        self.texts = self.texts or {
            "policy.md": "Never mutate billing records during analysis.",
            "task.md": "Reconcile settled invoices.",
            "decision.md": "Deduplicate by provider transaction ID.",
            "requirement.md": "Amounts must match exact integer cents.",
            "marketing.md": "Plan a social media launch.",
        }
        self.hashes = self.hashes or {
            path: node["sha256"]
            for node in self.nodes.values()
            for path in [node["path"]]
        }
        self.freshness = self.freshness or {
            node_id: "current" for node_id in self.nodes
        }


def request(**updates):
    value = {
        "workspace_id": "billing-fixture",
        "objective": "reconcile billing",
        "seed_nodes": ["task.reconcile"],
        "budget": 4_000,
        "mode": "graph",
    }
    value.update(updates)
    return value


def test_graph_closes_hard_dependencies_and_excludes_irrelevant_document():
    result = compile_packet(FakeGraph(), request())
    assert result["status"] == "ready"
    assert result["manifest"]["selected_ids"] == [
        "decision.dedupe",
        "policy.safety",
        "requirement.exact",
        "task.reconcile",
    ]
    assert "document.marketing" not in result["manifest"]["selected_ids"]
    assert result["manifest"]["selected"][0]["expansion_paths"]


def test_direct_mode_is_lexical_and_reports_gap():
    result = compile_packet(FakeGraph(), request(mode="direct", seed_nodes=[]))
    assert result["status"] == "ready"
    assert "requirement.exact" not in result["manifest"]["selected_ids"]
    assert result["manifest"]["coverage_warnings"]


def test_direct_seed_with_known_requirements_is_non_ready():
    result = compile_packet(FakeGraph(), request(mode="direct"))
    assert result["status"] == "blocked"
    assert "direct_mode_known_requirements_omitted" in {
        item["code"] for item in result["manifest"]["blockers"]
    }


@pytest.mark.parametrize(
    "freshness,code", [("stale", "mandatory_stale"), ("missing", "mandatory_missing")]
)
def test_stale_or_missing_mandatory_evidence_blocks(freshness, code):
    graph = FakeGraph()
    graph.freshness["requirement.exact"] = freshness
    result = compile_packet(graph, request())
    assert result["status"] == "blocked"
    assert code in {item["code"] for item in result["manifest"]["blockers"]}
    packet = result["packet"]
    assert packet.index("## Unresolved blockers") < packet.index("### decision.dedupe")
    assert '"path": "requirement.md"' in packet
    assert graph.texts["requirement.md"] not in packet
    selection = next(
        item for item in result["selected"] if item["id"] == "requirement.exact"
    )
    assert selection["freshness"] == freshness
    assert selection["rendered"] is False
    assert selection["estimated_tokens"] == 0


@pytest.mark.parametrize("status", ["draft", "retired", "superseded"])
def test_unreviewed_required_evidence_body_is_withheld(status):
    graph = FakeGraph()
    graph.nodes["requirement.exact"]["status"] = status
    result = compile_packet(graph, request())
    assert result["status"] == "blocked"
    assert "mandatory_unverified" in result["packet"]
    assert '"path": "requirement.md"' in result["packet"]
    assert graph.texts["requirement.md"] not in result["packet"]


def test_withheld_stale_evidence_does_not_consume_source_budget():
    graph = FakeGraph()
    graph.freshness["decision.dedupe"] = "stale"
    graph.texts["decision.md"] = "Unreviewed change. " * 2_000
    result = compile_packet(graph, request(budget=400))
    assert result["status"] == "blocked"
    assert [item["code"] for item in result["manifest"]["blockers"]] == [
        "mandatory_stale"
    ]
    assert "Unreviewed change." not in result["packet"]
    assert graph.texts["requirement.md"] in result["packet"]
    assert (
        result["manifest"]["estimated_tokens"]
        == (len(result["packet"].encode("utf-8")) + 3) // 4
    )


def test_conflicting_selected_nodes_block():
    graph = FakeGraph()
    graph.edges.append(
        {
            "from": "policy.safety",
            "to": "task.reconcile",
            "relation": "conflicts_with",
            "evidence": "policy.md",
        }
    )
    result = compile_packet(graph, request())
    assert result["status"] == "blocked"
    assert "mandatory_conflict" in {
        item["code"] for item in result["manifest"]["blockers"]
    }


def test_mandatory_budget_overflow_never_silently_drops_rule():
    result = compile_packet(FakeGraph(), request(budget=1))
    assert result["status"] == "blocked"
    assert "mandatory_budget_overflow" in {
        item["code"] for item in result["manifest"]["blockers"]
    }


def test_workspace_mismatch_rejected_before_selection():
    with pytest.raises(GemError) as exc:
        compile_packet(FakeGraph(), request(workspace_id="other"))
    assert exc.value.code == "workspace_mismatch"


def test_identical_input_is_reproducible():
    graph = FakeGraph()
    first = compile_packet(graph, request())
    second = compile_packet(graph, request())
    assert first == second


def test_duplicate_source_keeps_logical_ids_but_renders_body_once():
    graph = FakeGraph()
    graph.nodes["requirement.shared"] = {
        "id": "requirement.shared",
        "kind": "requirement",
        "title": "Shared task source",
        "path": "task.md",
        "sha256": "t",
        "status": "verified",
    }
    graph.freshness["requirement.shared"] = "current"
    graph.edges.append(
        {
            "from": "task.reconcile",
            "to": "requirement.shared",
            "relation": "requires",
            "evidence": "task.md",
        }
    )
    result = compile_packet(graph, request())
    selected = {item["id"]: item for item in result["selected"]}
    assert {"task.reconcile", "requirement.shared"} <= selected.keys()
    rendered = [
        item
        for item in selected.values()
        if item["path"] == "task.md" and item["rendered"]
    ]
    assert len(rendered) == 1
    duplicate = next(
        item
        for item in selected.values()
        if item["path"] == "task.md" and not item["rendered"]
    )
    assert duplicate["rendered_with"] == rendered[0]["id"]
    assert result["packet"].count("Reconcile settled invoices.") == 1


def test_task_id_is_an_independent_seed():
    result = compile_packet(
        FakeGraph(), request(seed_nodes=[], task_id="task.reconcile")
    )
    assert "task.reconcile" in result["manifest"]["selected_ids"]
    assert "requirement.exact" in result["manifest"]["selected_ids"]


def test_unknown_task_id_fails_closed():
    with pytest.raises(GemError) as exc:
        compile_packet(FakeGraph(), request(seed_nodes=[], task_id="task.unknown"))
    assert exc.value.code == "unknown_task"


def test_direct_mode_still_closes_unconditional_policy_dependencies():
    graph = FakeGraph()
    graph.edges.append(
        {
            "from": "policy.safety",
            "to": "requirement.exact",
            "relation": "requires",
            "evidence": "policy.md",
        }
    )
    result = compile_packet(graph, request(mode="direct", seed_nodes=[]))
    assert "requirement.exact" in result["manifest"]["selected_ids"]


def test_optional_stale_or_draft_evidence_is_not_selected():
    graph = FakeGraph()
    graph.nodes["document.marketing"]["status"] = "draft"
    graph.freshness["document.marketing"] = "stale"
    result = compile_packet(
        graph, request(objective="social media marketing", seed_nodes=[])
    )
    assert "document.marketing" not in result["manifest"]["selected_ids"]


def test_optional_conflicting_with_mandatory_is_omitted():
    graph = FakeGraph()
    graph.edges.append(
        {
            "from": "document.marketing",
            "to": "policy.safety",
            "relation": "conflicts_with",
            "evidence": "marketing.md",
        }
    )
    result = compile_packet(graph, request(objective="marketing", seed_nodes=[]))
    omitted = {
        item["id"]: item.get("omitted_reason") for item in result["manifest"]["omitted"]
    }
    assert omitted["document.marketing"] == "conflicts_with_authoritative_selection"


def test_optional_conflict_with_selected_optional_is_omitted():
    graph = FakeGraph()
    graph.nodes["document.alpha"] = {
        "id": "document.alpha",
        "kind": "document",
        "title": "Marketing alpha",
        "path": "alpha.md",
        "sha256": "a",
        "status": "verified",
    }
    graph.texts["alpha.md"] = "marketing"
    graph.hashes["alpha.md"] = "a"
    graph.freshness["document.alpha"] = "current"
    graph.edges.append(
        {
            "from": "document.alpha",
            "to": "document.marketing",
            "relation": "conflicts_with",
            "evidence": "alpha.md",
        }
    )
    result = compile_packet(graph, request(objective="marketing", seed_nodes=[]))
    selected = set(result["manifest"]["selected_ids"])
    assert len({"document.alpha", "document.marketing"} & selected) == 1
    omitted = {
        item["id"]: item.get("omitted_reason") for item in result["manifest"]["omitted"]
    }
    assert "conflicts_with_authoritative_selection" in omitted.values()


def test_stale_mandatory_edge_evidence_blocks():
    graph = FakeGraph()
    graph.edges[0]["evidence_freshness"] = "stale"
    result = compile_packet(graph, request())
    assert result["status"] == "blocked"
    assert "mandatory_edge_evidence_stale" in {
        item["code"] for item in result["manifest"]["blockers"]
    }


def test_requested_path_is_mandatory_and_must_be_enrolled():
    result = compile_packet(
        FakeGraph(), request(seed_nodes=[], requested_paths=["requirement.md"])
    )
    selected = {item["id"]: item for item in result["selected"]}
    assert selected["requirement.exact"]["mandatory"] is True
    assert "requested_path" in selected["requirement.exact"]["reasons"]
    with pytest.raises(GemError) as exc:
        compile_packet(FakeGraph(), request(requested_paths=["secret.md"]))
    assert exc.value.code == "requested_path_not_enrolled"


def test_mode_type_is_validated():
    with pytest.raises(GemError) as exc:
        compile_packet(FakeGraph(), request(mode=[]))
    assert exc.value.code == "invalid_request"


def test_generic_policy_alone_does_not_make_unresolved_task_ready():
    result = compile_packet(
        FakeGraph(), request(objective="quantum zebras", seed_nodes=[], domains=[])
    )
    assert result["status"] == "blocked"
    assert "policy.safety" in result["manifest"]["selected_ids"]
    assert "unresolved_task_no_relevant_evidence" in {
        item["code"] for item in result["manifest"]["blockers"]
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("seed_nodes", "task.reconcile"),
        ("domains", "billing"),
        ("requested_paths", {}),
        ("task_id", 3),
    ],
)
def test_untrusted_request_fields_are_typed(field, value):
    with pytest.raises(GemError) as exc:
        compile_packet(FakeGraph(), request(**{field: value}))
    assert exc.value.code == "invalid_request"
