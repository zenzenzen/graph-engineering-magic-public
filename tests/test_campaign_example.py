"""Exercise the documented campaign using the CLI from a disposable workspace."""

import os
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "campaign"


def test_campaign_example_review_and_handoff(tmp_path):
    workspace = tmp_path / "campaign"
    shutil.copytree(
        EXAMPLE / "workspace", workspace, ignore=shutil.ignore_patterns(".local")
    )
    command_dir = tmp_path / "bin"
    command_dir.mkdir()
    cli = command_dir / "graph-engineering-magic"
    cli.write_text(
        '#!/bin/sh\nexec "$GEM_TEST_PYTHON" -m graph_engineering_magic "$@"\n'
    )
    cli.chmod(0o700)
    env = {
        **os.environ,
        "PATH": f"{command_dir}{os.pathsep}{os.environ['PATH']}",
        "GEM_TEST_PYTHON": sys.executable,
        "PYTHONPATH": str(ROOT / "src"),
    }
    prefix = [cli, "--workspace", workspace, "--workspace-id", "campaign-demo"]

    def run(*args, code=0):
        result = subprocess.run(
            args, cwd=tmp_path, env=env, capture_output=True, text=True
        )
        assert result.returncode == code, (result.stdout, result.stderr)
        return result.stdout

    review = (
        sys.executable,
        EXAMPLE / "record_review.py",
        "--workspace",
        workspace,
        "--reviewer",
        "Morgan Lee",
        "--decision",
        "approve",
        "--reason",
        "Matches the reviewed brand claims.",
    )
    compile_route = ("context", "compile", "--route", "campaign-review", "--markdown")
    initial = run(*prefix, *compile_route)
    assert "Readiness: ready" in initial and "Decision: Pending" in initial
    assert "A 500 mL stainless steel bottle" in initial
    assert run(*prefix, *compile_route) == initial

    run(*review)
    approved = run(*prefix, *compile_route)
    assert "Decision: Approved" in approved and "Reviewer: Morgan Lee" in approved
    assert "Draft SHA-256:" in approved
    request = workspace / ".gem" / "requests" / "campaign-review.json"
    save = ("handoff", "save", "--request", request, "--next-step", "Check the draft.")
    resume = ("handoff", "resume", "--key", "release-review")
    run(*prefix, *save, "--key", "release-review")
    assert "Check the draft." in run(*prefix, *resume)

    revision = "A revised headline for the spring launch."
    (workspace / "deliverables/headline.md").write_text(revision)
    blocked = run(*prefix, *compile_route, code=2)
    assert "mandatory_stale" in blocked and "deliverables/headline.md" in blocked
    assert revision not in blocked
    assert "mandatory_stale" in run(*prefix, *resume, code=2)
    run(*review, code=2)
    run(*review, "--review-draft-update")
    assert revision in run(*prefix, *compile_route)
    assert "graph_changed" in run(*prefix, *resume, code=2)
    run(*prefix, *save, "--key", "release-review-v2")
    assert "Check the draft." in run(
        *prefix, "handoff", "resume", "--key", "release-review-v2"
    )

    (workspace / "brand/claims.md").write_text("Unreviewed brand guidance.")
    run(*review, "--review-draft-update", code=2)
