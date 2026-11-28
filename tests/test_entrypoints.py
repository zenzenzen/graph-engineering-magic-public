"""Exercise the same commands a new host session uses on synthetic clients."""

import hashlib
import json
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def invoke(root, identity, *args):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "graph_engineering_magic",
            "--workspace",
            str(root),
            "--workspace-id",
            identity,
            *args,
        ],
        cwd=root.parent,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        check=False,
    )


def provision(root, identity):
    root.mkdir()
    (root / ".gem").mkdir()
    policy = root / "WORKSPACE.md"
    policy.write_text(
        f"Scope {identity}. Confirm active tenant before opening a connector.\n"
    )
    (root / ".gem/workspace.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "workspace_id": identity,
                "sources": [policy.name],
                "mandatory": ["policy.tenant"],
            }
        )
    )
    (root / ".gem/records.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "workspace_id": identity,
                "nodes": [
                    {
                        "id": "policy.tenant",
                        "kind": "policy",
                        "title": "Account scope",
                        "status": "verified",
                        "path": policy.name,
                        "sha256": hashlib.sha256(policy.read_bytes()).hexdigest(),
                    }
                ],
                "edges": [],
            }
        )
    )


def test_fresh_session_in_two_onboarding_workspaces(tmp_path):
    a, b = tmp_path / "client-one", tmp_path / "client-two"
    provision(a, "tenant-a.example")
    provision(b, "tenant-b.example")
    for root, identity in [(a, "tenant-a.example"), (b, "tenant-b.example")]:
        request = tmp_path / "request.json"
        request.write_text(
            json.dumps({"workspace_id": identity, "objective": "Check active tenant"})
        )
        args = ("context", "compile", "--request", str(request))
        first = invoke(root, identity, *args)
        assert first.returncode == 0, first.stdout
        packet = json.loads(first.stdout)
        assert f"Scope {identity}" in packet["packet"]
        assert packet["status"] == "ready"
        assert packet["manifest"]["selected_ids"] == ["policy.tenant"]
        # Each invocation is a separate interpreter without session memory.
        assert invoke(root, identity, *args).stdout == first.stdout
        wrong_root = b if root == a else a
        denied = invoke(wrong_root, identity, *args)
        assert denied.returncode != 0
        assert json.loads(denied.stdout)["code"] == "workspace_mismatch"
        assert "Confirm active tenant" not in denied.stdout


def test_index_is_disposable_and_changed_rule_blocks_cli(tmp_path):
    project = tmp_path / "client"
    provision(project, "demo")
    assert invoke(project, "demo", "graph", "build").returncode == 0
    cache = project / ".gem/.local/graph.json"
    cache.write_text("corrupt disposable cache")
    assert invoke(project, "demo", "validate").returncode == 0
    (project / "WORKSPACE.md").write_text("Different rule\n")
    changed = invoke(project, "demo", "context", "compile", "--task", "tenant")
    assert changed.returncode != 0
    assert json.loads(changed.stdout)["status"] == "blocked"
    assert invoke(project, "demo", "validate").returncode != 0
    assert (
        invoke(
            project, "demo", "graph", "impact", "--changed", "WORKSPACE.md"
        ).returncode
        == 0
    )


def test_named_context_route_is_rooted_in_the_workspace(tmp_path):
    project = tmp_path / "project"
    provision(project, "project")
    routes = project / ".gem" / "requests"
    routes.mkdir()
    saved = routes / "review.json"
    saved.write_text(
        json.dumps(
            {
                "workspace_id": "project",
                "objective": "Review the workspace policy",
                "requested_paths": ["WORKSPACE.md"],
            }
        ),
        encoding="utf-8",
    )

    named = invoke(project, "project", "context", "compile", "--route", "review")
    explicit = invoke(project, "project", "context", "compile", "--request", str(saved))
    assert named.returncode == explicit.returncode == 0
    assert json.loads(named.stdout) == json.loads(explicit.stdout)

    saved.write_text(
        json.dumps({"workspace_id": "project", "requested_paths": ["missing.md"]}),
        encoding="utf-8",
    )
    scoped = invoke(
        project, "project", "context", "explain", "--route", "review", "--path", "WORKSPACE.md"
    )
    assert scoped.returncode == 2
    error = json.loads(scoped.stdout)
    assert error["code"] == "requested_path_not_enrolled"
    assert "missing.md" in error["message"]

    blocked = invoke(project, "other", "context", "compile", "--route", "review")
    assert blocked.returncode == 2
    assert json.loads(blocked.stdout)["code"] == "workspace_mismatch"


def test_passes_detect_staleness_and_keep_two_source_changes(tmp_path):
    project = tmp_path / "project"
    provision(project, "project")
    source = project / "WORKSPACE.md"
    records = project / ".gem/records.json"
    history = project / ".gem/.local/source-changes.json"
    reviewed = records.read_bytes()
    digests = [hashlib.sha256(source.read_bytes()).hexdigest()]
    for number in range(1, 4):
        content = f"Edited policy {number}\n"
        source.write_text(content, encoding="utf-8")
        digests.append(hashlib.sha256(content.encode()).hexdigest())
        changed = invoke(project, "project", "context", "explain", "--task", "Policy")
        assert changed.returncode == 2
        result = json.loads(changed.stdout)
        assert result["status"] == "blocked"
        assert "policy.tenant" in json.dumps(result["manifest"]["blockers"])

    expected_changes = [
        {"sources": {"WORKSPACE.md": {"before": older, "after": newer}}}
        for older, newer in zip(digests[1:3], digests[2:4], strict=True)
    ]
    state = history.read_bytes()
    assert json.loads(state)["changes"] == expected_changes
    assert invoke(project, "project", "validate").returncode == 2
    assert history.read_bytes() == state
    assert records.read_bytes() == reviewed
    assert source.read_text(encoding="utf-8") == "Edited policy 3\n"


def test_rollback_discards_generated_source_history(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    assert invoke(project, "project", "init", "--apply").returncode == 0
    assert invoke(project, "project", "validate").returncode == 2
    assert (project / ".gem/.local/source-changes.json").is_file()

    rollback = invoke(project, "project", "migrate", "rollback", "--apply")
    assert rollback.returncode == 0, rollback.stdout
    assert not (project / ".gem").exists()


def test_source_history_leaves_a_symlink_target_untouched(tmp_path):
    project = tmp_path / "project"
    provision(project, "project")
    cache = project / ".gem/.local"
    cache.mkdir()
    other = tmp_path / "user-data.json"
    other.write_text('{"keep": true}', encoding="utf-8")
    cache_file = cache / "source-changes.json"
    cache_file.symlink_to(other)

    result = invoke(project, "project", "validate")
    assert result.returncode == 0
    assert "Could not update source change history" in result.stderr
    assert cache_file.is_symlink()
    assert other.read_text(encoding="utf-8") == '{"keep": true}'


def test_context_route_rejects_traversal_and_symlink(tmp_path):
    project = tmp_path / "project"
    provision(project, "project")
    gem = project / ".gem"
    routes = gem / "requests"
    routes.mkdir()
    (gem / "review.json").write_text('{"objective": "Outside"}', encoding="utf-8")

    traversal = invoke(project, "project", "context", "compile", "--route", "../review")
    assert traversal.returncode == 2
    assert json.loads(traversal.stdout)["code"] == "invalid_route"

    routes.rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "review.json").write_text('{"objective": "Outside"}', encoding="utf-8")
    routes.symlink_to(outside, target_is_directory=True)

    blocked = invoke(project, "project", "context", "compile", "--route", "review")
    assert blocked.returncode == 2
    assert json.loads(blocked.stdout)["code"] == "invalid_route"


def test_context_path_flag_is_an_exact_source_selector(tmp_path):
    project = tmp_path / "project"
    provision(project, "project")
    result = invoke(
        project,
        "project",
        "context",
        "explain",
        "--task",
        "Review",
        "--path",
        "WORKSPACE.md",
    )
    assert result.returncode == 0
    manifest = json.loads(result.stdout)["manifest"]
    assert "requested_path" in manifest["selected"][0]["reasons"]


def test_install_and_undo_restore_existing_host_skill(tmp_path):
    skills = tmp_path / "host" / "skills"
    old = skills / "icm"
    old.mkdir(parents=True)
    (old / "SKILL.md").write_bytes(b"original\n")
    script = [
        sys.executable,
        str(ROOT / "scripts/install_skill.py"),
        "--skills-dir",
        str(skills),
    ]
    subprocess.run([*script, "--replace-icm"], check=True)
    assert (old / "SKILL.md").is_file() and not (skills / "gem").exists()
    for _ in range(2):
        subprocess.run([*script, "--replace-icm", "--apply"], check=True)
    assert (skills / "gem/SKILL.md").is_file()
    assert old.is_symlink() and old.resolve() == ROOT / "skills/icm"
    subprocess.run([*script, "--undo", "--apply"], check=True)
    assert not (skills / "gem").exists()
    assert not old.is_symlink()
    assert (old / "SKILL.md").read_bytes() == b"original\n"


def test_install_links_icm_alias_on_fresh_host_and_keeps_foreign_entry(tmp_path):
    skills = tmp_path / "host" / "skills"
    script = [
        sys.executable,
        str(ROOT / "scripts/install_skill.py"),
        "--skills-dir",
        str(skills),
    ]
    for _ in range(2):
        subprocess.run([*script, "--apply"], check=True)
    assert (skills / "gem").resolve() == ROOT / "skills/gem"
    assert (skills / "icm").resolve() == ROOT / "skills/icm"
    subprocess.run([*script, "--undo", "--apply"], check=True)
    assert not os.path.lexists(skills / "gem")
    assert not os.path.lexists(skills / "icm")

    (skills / "icm").mkdir()
    subprocess.run([*script, "--apply"], check=True)
    assert not (skills / "icm").is_symlink()
    assert (skills / "gem").resolve() == ROOT / "skills/gem"


def test_install_does_not_remove_a_concurrently_created_gem_link(tmp_path, monkeypatch):
    install = runpy.run_path(str(ROOT / "scripts/install_skill.py"))["install"]
    skills = tmp_path / "skills"
    target = skills / "gem"
    winner = tmp_path / "another-gem"
    winner.mkdir()
    original_symlink = Path.symlink_to

    def create_competing_link(path, source, target_is_directory=False):
        if path == target:
            original_symlink(path, winner, target_is_directory=True)
        return original_symlink(path, source, target_is_directory)

    monkeypatch.setattr(Path, "symlink_to", create_competing_link)
    with pytest.raises(FileExistsError):
        install(skills, apply=True, replace_icm=False, undo=False)
    assert target.resolve() == winner


@pytest.mark.parametrize("undo_directly", [False, True])
def test_recover_host_links_after_moving_checkout(tmp_path, undo_directly):
    checkout = tmp_path / "gem-original"
    installer = checkout / "scripts/install_skill.py"
    installer.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "scripts/install_skill.py", installer)
    for name in ("gem", "icm"):
        source = checkout / "skills" / name
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text(f"{name}\n")

    skills = tmp_path / "host" / "skills"
    target = skills / "gem"
    old = skills / "icm"
    old.mkdir(parents=True)
    (old / "SKILL.md").write_text("original ICM\n")
    backup = skills.parent / "gem-backups" / "icm"
    subprocess.run(
        [sys.executable, installer, "--skills-dir", skills, "--replace-icm", "--apply"],
        check=True,
    )
    moved = checkout.rename(tmp_path / "gem-moved")
    script = [
        sys.executable,
        moved / "scripts/install_skill.py",
        "--skills-dir",
        skills,
    ]
    refused = subprocess.run([*script, "--apply"], capture_output=True, text=True)
    assert refused.returncode == 2 and "Occupied GEM entry" in refused.stderr
    recovery = [*script, "--relocated-from", checkout]
    subprocess.run(recovery, check=True)
    assert target.readlink() == checkout / "skills/gem"
    assert old.readlink() == checkout / "skills/icm"
    assert (backup / "SKILL.md").read_text() == "original ICM\n"

    if undo_directly:
        subprocess.run([*recovery, "--undo", "--apply"], check=True)
    else:
        for _ in range(2):
            subprocess.run([*recovery, "--apply"], check=True)
        assert target.readlink() == moved / "skills/gem"
        assert old.readlink() == moved / "skills/icm"
        assert (backup / "SKILL.md").read_text() == "original ICM\n"
        subprocess.run([*script, "--undo", "--apply"], check=True)

    assert not os.path.lexists(target)
    assert not old.is_symlink()
    assert (old / "SKILL.md").read_text() == "original ICM\n"
    assert not backup.exists()


def test_recovery_does_not_replace_foreign_dangling_or_live_links(tmp_path):
    skills = tmp_path / "host" / "skills"
    skills.mkdir(parents=True)
    target = skills / "gem"
    foreign_checkout = tmp_path / "other-checkout"
    foreign_skill = foreign_checkout / "skills/gem"
    target.symlink_to(foreign_skill, target_is_directory=True)
    script = [sys.executable, ROOT / "scripts/install_skill.py", "--skills-dir", skills]

    def check_refusal(relocated_from):
        result = subprocess.run(
            [*script, "--relocated-from", relocated_from, "--apply"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2 and "Occupied GEM entry" in result.stderr
        assert target.readlink() == foreign_skill

    check_refusal(tmp_path / "different-checkout")
    foreign_skill.mkdir(parents=True)
    (foreign_skill / "SKILL.md").write_text("foreign skill\n")
    check_refusal(foreign_checkout)
    assert (foreign_skill / "SKILL.md").read_text() == "foreign skill\n"

    old_checkout = tmp_path / "old-checkout"
    alias = skills / "icm"
    alias.symlink_to(foreign_skill, target_is_directory=True)
    target.unlink()
    target.symlink_to(old_checkout / "skills/gem", target_is_directory=True)
    subprocess.run([*script, "--relocated-from", old_checkout, "--apply"], check=True)
    assert target.resolve() == ROOT / "skills/gem"
    assert alias.readlink() == foreign_skill


def test_recovery_rolls_back_links_if_alias_relink_fails(tmp_path, monkeypatch):
    install = runpy.run_path(str(ROOT / "scripts/install_skill.py"))["install"]
    skills = tmp_path / "host" / "skills"
    skills.mkdir(parents=True)
    previous = tmp_path / "moved-checkout"
    target = skills / "gem"
    alias = skills / "icm"
    target.symlink_to(previous / "skills/gem", target_is_directory=True)
    alias.symlink_to(previous / "skills/icm", target_is_directory=True)
    original = Path.symlink_to

    def refuse_alias(path, source, target_is_directory=False):
        if path == alias and source == ROOT / "skills/icm":
            raise OSError("could not relink ICM")
        return original(path, source, target_is_directory)

    monkeypatch.setattr(Path, "symlink_to", refuse_alias)
    with pytest.raises(OSError, match="could not relink ICM"):
        install(
            skills,
            apply=True,
            replace_icm=False,
            undo=False,
            relocated_from=previous,
        )
    assert target.readlink() == previous / "skills/gem"
    assert alias.readlink() == previous / "skills/icm"


def test_handoff_cli_preserves_note_between_processes(tmp_path):
    project = tmp_path / "first"
    provision(project, "fictional-client")
    request = tmp_path / "request.json"
    request.write_text(
        json.dumps({"workspace_id": "fictional-client", "objective": "Check tenant"})
    )
    args = (
        "handoff",
        "save",
        "--key",
        "next-review",
        "--request",
        str(request),
        "--next-step",
        "Read the remaining fixture.",
    )
    assert invoke(project, "fictional-client", *args).returncode == 0
    resume = ("handoff", "resume", "--key", "next-review")
    result = invoke(project, "fictional-client", *resume)
    assert (
        result.returncode == 0
        and json.loads(result.stdout)["next_step"] == "Read the remaining fixture."
    )
    cache = project / ".gem/.local"
    receipt = cache / "handoffs/next-review.json"
    original_receipt = receipt.read_bytes()
    source = project / "WORKSPACE.md"
    edited_hashes = []
    for revision in range(1, 4):
        content = f"Changed binding {revision}.\n".encode()
        source.write_bytes(content)
        edited_hashes.append(hashlib.sha256(content).hexdigest())
        blocked = invoke(project, "fictional-client", *resume)
        response = json.loads(blocked.stdout)
        assert blocked.returncode == 2
        assert response["status"] == "blocked" and "next_step" not in response
        compilation = next(
            item for item in response["changes"] if item["code"] == "compile_blocked"
        )
        assert {"code": "mandatory_stale", "node": "policy.tenant"} in (
            compilation["blockers"]
        )

    history = cache / "source-changes.json"
    latest = history.read_bytes()
    assert json.loads(latest)["changes"] == [
        {"sources": {"WORKSPACE.md": {"before": before, "after": after}}}
        for before, after in zip(edited_hashes[:-1], edited_hashes[1:], strict=True)
    ]
    assert invoke(project, "fictional-client", *resume).returncode == 2
    assert history.read_bytes() == latest
    assert receipt.read_bytes() == original_receipt
