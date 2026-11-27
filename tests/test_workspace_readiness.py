import json

from graph_engineering_magic.cli import main


def test_new_migration_requires_source_review(tmp_path, capsys):
    (tmp_path / "README.md").write_text("Service operating procedures.")
    workspace = ["--workspace", str(tmp_path), "--workspace-id", "sample"]
    assert main([*workspace, "init", "--apply"]) == 0
    capsys.readouterr()
    assert main([*workspace, "validate"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["reviewed_records"] == 0
    assert result["diagnostic"]
