#!/usr/bin/env python3
"""Run B0/B1/B3/G1 on disposable, identical source bytes."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from graph_engineering_magic.compiler import compile_packet
from graph_engineering_magic.core import load_graph

ROOT = Path(__file__).resolve().parents[1]
DOCS = {
    "policy.md": "# Billing policy\nAnalysis must never mutate provider or ledger records.\n",
    "task.md": "# Reconcile\nImplement settled-payment invoice reconciliation.\n",
    "decision.md": "# Deduplication\nDeduplicate by provider transaction ID before posting.\n",
    "requirement.md": "# Exactness\nCompare monetary values as exact integer cents.\n",
    "gate.md": "# Gate\nRun deterministic duplicate and rounding tests before completion.\n",
    "audit.md": "# Audit fallback\nWebhook signature audit evidence must be retained.\n",
    "marketing.md": "# Campaign\nPrepare launch posts and referral copy.\n",
    "stale.md": "# Old note\nUse floating point amounts. This note is intentionally stale.\n",
}
SPECS = [
    ("policy.billing", "policy", "policy.md", "verified"),
    ("task.reconcile", "task", "task.md", "verified"),
    ("decision.dedupe", "decision", "decision.md", "verified"),
    ("requirement.exact", "requirement", "requirement.md", "verified"),
    ("gate.tests", "gate", "gate.md", "verified"),
    ("requirement.audit", "requirement", "audit.md", "verified"),
    ("document.marketing", "document", "marketing.md", "verified"),
    ("fact.stale", "fact", "stale.md", "draft"),
]
TASKS = {
    "billing": {
        "objective": "Implement exact settled-payment invoice reconciliation with duplicate tests",
        "seeds": ["task.reconcile"],
        "paths": [],
        "required": {
            "policy.billing",
            "task.reconcile",
            "decision.dedupe",
            "requirement.exact",
            "gate.tests",
        },
        "reads": ["policy.md", "task.md", "decision.md", "requirement.md", "gate.md"],
    },
    "single": {
        "objective": "Read policy",
        "seeds": [],
        "paths": [".icm/context/fixture/policy.md"],
        "required": {"policy.billing"},
        "reads": ["policy.md"],
    },
    "missing-edge": {
        "objective": "Find webhook signature audit evidence",
        "seeds": [],
        "paths": [],
        "required": {"policy.billing", "requirement.audit"},
        "reads": ["policy.md", "audit.md"],
    },
}
ICM_PROFILES = {"billing": "change", "single": "understand", "missing-edge": "review"}
FORBIDDEN = {"document.marketing", "fact.stale"}


def tokens(text: str) -> int:
    return math.ceil(len(text.encode()) / 4)


def timed(fn):
    start = time.perf_counter_ns()
    value = fn()
    return value, (time.perf_counter_ns() - start) / 1_000_000


def icm(args: list[str], check: bool = True):
    env = {**os.environ, "PYTHONPATH": str(ROOT.parent)}
    return subprocess.run(
        [sys.executable, "-m", "icm", *args],
        capture_output=True,
        text=True,
        check=check,
        env=env,
    )


def setup(root: Path):
    root.mkdir(exist_ok=True)
    start = time.perf_counter_ns()
    result = icm(["init", str(root)], False)
    error = (result.stderr or result.stdout).strip() if result.returncode else None
    source = root / ".icm/context/fixture"
    source.mkdir(parents=True, exist_ok=True)
    for name, body in DOCS.items():
        (source / name).write_text(body)
    if error is None:
        routes_path = root / ".icm/routes.json"
        routes = json.loads(routes_path.read_text())
        for name, task in TASKS.items():
            original_reads = routes["profiles"][ICM_PROFILES[name]]["reads"]
            routes["profiles"][ICM_PROFILES[name]] = {
                "description": "Explicit synthetic benchmark route.",
                "exclusions": ["marketing and stale notes"],
                "keywords": [],
                "manifest_signals": [],
                "path_globs": [],
                "quality_questions": ["Were expected sources loaded?"],
                "reads": [
                    *original_reads,
                    *[f"context/fixture/{item}" for item in task["reads"]],
                ],
                "validation": ["python3 -m icm check <project>"],
            }
        routes_path.write_text(json.dumps(routes, indent=2) + "\n")
        refreshed = icm(["refresh", str(root)], False)
        checked = icm(["check", str(root)], False)
        if refreshed.returncode or checked.returncode:
            failed = refreshed if refreshed.returncode else checked
            error = (failed.stderr or failed.stdout).strip()
    setup_ms = (time.perf_counter_ns() - start) / 1_000_000 if error is None else None
    nodes = []
    for node_id, kind, name, status in SPECS:
        path = f".icm/context/fixture/{name}"
        nodes.append(
            {
                "id": node_id,
                "kind": kind,
                "title": node_id,
                "path": path,
                "sha256": hashlib.sha256((root / path).read_bytes()).hexdigest(),
                "status": status,
                "tags": ["billing"] if node_id not in FORBIDDEN else [],
            }
        )
    edges = [
        {
            "from": "task.reconcile",
            "to": "decision.dedupe",
            "relation": "depends_on",
            "evidence": ".icm/context/fixture/task.md",
        },
        {
            "from": "decision.dedupe",
            "to": "requirement.exact",
            "relation": "depends_on",
            "evidence": ".icm/context/fixture/decision.md",
        },
        {
            "from": "task.reconcile",
            "to": "gate.tests",
            "relation": "requires",
            "evidence": ".icm/context/fixture/task.md",
        },
    ]
    (root / ".gem").mkdir()
    (root / ".gem/workspace.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "workspace_id": "billing-benchmark",
                "sources": [f".icm/context/fixture/{name}" for name in DOCS],
                "mandatory": ["policy.billing"],
            },
            indent=2,
        )
        + "\n"
    )
    (root / ".gem/records.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "workspace_id": "billing-benchmark",
                "nodes": nodes,
                "edges": edges,
            },
            indent=2,
        )
        + "\n"
    )
    if error is None:
        refreshed = icm(["refresh", str(root)], False)
        checked = icm(["check", str(root)], False)
        if refreshed.returncode or checked.returncode:
            failed = refreshed if refreshed.returncode else checked
            error = (failed.stderr or failed.stdout).strip()
            setup_ms = None
        else:
            setup_ms = (time.perf_counter_ns() - start) / 1_000_000
    return setup_ms, error


def ids_for(paths: list[str]) -> set[str]:
    mapping = {f".icm/context/fixture/{name}": node_id for node_id, _, name, _ in SPECS}
    return {mapping[path] for path in paths if path in mapping}


def correct(task, ids, status="ready"):
    return task["required"] <= ids and not FORBIDDEN & ids and status == "ready"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repetitions", type=int, default=5)
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("--repetitions must be positive")
    with tempfile.TemporaryDirectory(prefix="gem-benchmark-") as raw:
        root = Path(raw)
        setup_ms, icm_error = setup(root)
        runs = []
        for task_name, task in TASKS.items():
            request = {
                "workspace_id": "billing-benchmark",
                "objective": task["objective"],
                "seed_nodes": task["seeds"],
                "requested_paths": task["paths"],
                "domains": [] if task_name == "single" else ["billing"],
                "budget": 4000,
            }
            for _ in range(args.repetitions):

                def b0(task=task):
                    terms = {
                        word.casefold()
                        for word in task["objective"].split()
                        if len(word) > 3
                    }
                    chosen = [
                        path
                        for path in sorted((root / ".icm/context/fixture").glob("*.md"))
                        if terms & set(path.read_text().casefold().split())
                    ]
                    return [str(path.relative_to(root)) for path in chosen], "\n".join(
                        path.read_text() for path in chosen
                    )

                (paths, body), elapsed = timed(b0)
                selected = ids_for(paths)
                runs.append(
                    {
                        "task": task_name,
                        "variant": "B0",
                        "milliseconds": elapsed,
                        "tokens": tokens(body),
                        "correct": correct(task, selected),
                        "selected_ids": sorted(selected),
                    }
                )
                if icm_error is None:

                    def b1(task=task, task_name=task_name):
                        icm(["check", str(root)])
                        route = icm(
                            [
                                "route",
                                str(root),
                                "--task",
                                task["objective"],
                                "--profile",
                                ICM_PROFILES[task_name],
                            ]
                        )
                        paths = json.loads(route.stdout)["read_order"]
                        return paths, "\n".join(
                            (root / path).read_text() for path in paths
                        )

                    (paths, body), elapsed = timed(b1)
                    selected = ids_for(paths)
                    runs.append(
                        {
                            "task": task_name,
                            "variant": "B1",
                            "milliseconds": elapsed,
                            "tokens": tokens(body),
                            "correct": correct(task, selected),
                            "selected_ids": sorted(selected),
                        }
                    )
                for variant, mode in (("B3", "direct"), ("G1", "graph")):

                    def cold(request=request, mode=mode):
                        graph = load_graph(root, expected_id="billing-benchmark")
                        return graph, compile_packet(graph, {**request, "mode": mode})

                    (graph, value), cold_ms = timed(cold)
                    value, warm_ms = timed(
                        lambda graph=graph, request=request, mode=mode: compile_packet(
                            graph, {**request, "mode": mode}
                        )
                    )
                    selected = set(value["manifest"]["selected_ids"])
                    runs.append(
                        {
                            "task": task_name,
                            "variant": variant,
                            "milliseconds": warm_ms,
                            "cold_milliseconds": cold_ms,
                            "tokens": value["manifest"]["estimated_tokens"],
                            "correct": correct(task, selected, value["status"]),
                            "status": value["status"],
                            "selected_ids": sorted(selected),
                        }
                    )
    summary = {}
    for variant in ("B0", "B1", "B3", "G1"):
        rows = [row for row in runs if row["variant"] == variant]
        if not rows:
            summary[variant] = {"available": False, "reason": icm_error}
            continue
        times = [row["milliseconds"] for row in rows]
        summary[variant] = {
            "available": True,
            "n": len(rows),
            "tasks": 3,
            "tokens_median": statistics.median(row["tokens"] for row in rows),
            "milliseconds_p50": statistics.median(times),
            "milliseconds_p95": sorted(times)[math.ceil(0.95 * len(times)) - 1],
            "cold_milliseconds_p50": statistics.median(
                row["cold_milliseconds"] for row in rows
            )
            if variant in {"B3", "G1"}
            else None,
            "correct_runs": sum(row["correct"] for row in rows),
        }
    task_results = {
        task_name: {
            variant: {
                "correct_runs": sum(
                    row["correct"]
                    for row in runs
                    if row["task"] == task_name and row["variant"] == variant
                ),
                "runs": sum(
                    1
                    for row in runs
                    if row["task"] == task_name and row["variant"] == variant
                ),
            }
            for variant in ("B0", "B1", "B3", "G1")
        }
        for task_name in TASKS
    }
    limits = [
        "Synthetic fixture; no production generalization.",
        "ICM setup is separate; B1 time includes check, route, and exact read_order reads.",
        "B0 is deterministic search, not an agent/model run.",
        "No model, provider pricing, CPU, or memory cost is included.",
        "Tokens use ceil(UTF-8 bytes / 4), not a provider tokenizer.",
    ]
    payload = {
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "repetitions_per_task": args.repetitions,
            "tasks": list(TASKS),
        },
        "icm_setup_milliseconds": setup_ms,
        "summary": summary,
        "task_results": task_results,
        "runs": runs,
        "limits": limits,
    }
    (ROOT / "benchmarks/results.json").write_text(json.dumps(payload, indent=2) + "\n")
    lines = [
        "# GEM compiler benchmark",
        "",
        "Disposable synthetic billing fixture; no real project data. Tasks: graph closure, one requested file, missing-edge lexical fallback.",
        "",
        f"Installed ICM setup: {setup_ms:.3f} ms."
        if setup_ms is not None
        else f"Installed ICM unavailable: `{icm_error}`.",
        "",
        "| Variant | Tasks × reps | Median tokens | warm p50 ms | p95 ms | cold p50 ms | Correct |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for variant, row in summary.items():
        if not row["available"]:
            lines.append(f"| {variant} | unavailable | — | — | — | — | — |")
        else:
            cold = (
                "—"
                if row["cold_milliseconds_p50"] is None
                else f"{row['cold_milliseconds_p50']:.3f}"
            )
            lines.append(
                f"| {variant} | 3 × {args.repetitions} | {row['tokens_median']:.0f} | {row['milliseconds_p50']:.3f} | {row['milliseconds_p95']:.3f} | {cold} | {row['correct_runs']}/{row['n']} |"
            )
    lines += [
        "",
        "## Interpretation",
        "",
        "Correctness requires every labeled required ID, no marketing/stale IDs, and GEM `ready`. B3 is intentionally non-ready for seeded billing because direct mode omits known hard requirements. G1 closes them. Missing-edge evidence is recovered lexically with an explicit coverage warning.",
        "",
        "## Per-task correctness",
        "",
        "| Task | B0 | B1 | B3 | G1 |",
        "| --- | ---: | ---: | ---: | ---: |",
        *[
            "| "
            + task_name
            + " | "
            + " | ".join(
                f"{task_results[task_name][variant]['correct_runs']}/{task_results[task_name][variant]['runs']}"
                for variant in ("B0", "B1", "B3", "G1")
            )
            + " |"
            for task_name in TASKS
        ],
        "",
        "## Limits",
        "",
        *[f"- {item}" for item in limits],
    ]
    (ROOT / "benchmarks/REPORT.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
