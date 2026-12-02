import subprocess

import pytest

from guardian.cli import main
from guardian.diff import ChangeKind, compare_snapshots
from guardian.snapshot import snapshot_revision, snapshot_worktree


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
    ).stdout


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init")
    git(tmp_path, "config", "user.name", "Guardian Test")
    git(tmp_path, "config", "user.email", "test@example.com")

    (tmp_path / "main.py").write_text("def run(): return 1\n")

    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Initial")

    return tmp_path


def test_revision_is_independent_of_worktree(repo):
    before = snapshot_revision(repo)

    (repo / "main.py").write_text("def run(): return 2\n")

    assert snapshot_revision(repo) == before
    assert snapshot_worktree(repo) != before


def test_real_git_diff(repo):
    (repo / "main.py").write_text("def run(): return 2\n")

    result = compare_snapshots(
        snapshot_revision(repo),
        snapshot_worktree(repo),
    )

    assert len(result.changes) == 1
    assert result.changes[0].kind == ChangeKind.MODIFIED


def test_revision_encoding(repo):
    (repo / "encoded.py").write_bytes(b"# coding: latin-1\nvalue = 'caf\xe9'\n")

    git(repo, "add", ".")
    git(repo, "commit", "-m", "Encoded source")

    snapshot = snapshot_revision(repo)

    assert len(snapshot.files) == 2
    assert not snapshot.issues


def test_revision_symlink(repo):
    (repo / "link.py").symlink_to("main.py")

    git(repo, "add", ".")
    git(repo, "commit", "-m", "Symlink")

    snapshot = snapshot_revision(repo)

    assert len(snapshot.entities) == 1
    assert len(snapshot.issues) == 1


def test_compare_commits(repo):
    (repo / "main.py").write_text("def run(): return 3\n")

    git(repo, "add", ".")
    git(repo, "commit", "-m", "Modify")

    result = compare_snapshots(
        snapshot_revision(repo, "HEAD~1"),
        snapshot_revision(repo, "HEAD"),
    )

    assert result.changes[0].kind == ChangeKind.MODIFIED


def test_invalid_revision(repo):
    with pytest.raises(subprocess.CalledProcessError):
        snapshot_revision(repo, "nonexistent")


def test_cli_snapshot(repo, capsys):
    assert main(["--repo", str(repo), "snapshot"]) == 0

    output = capsys.readouterr().out

    assert "Structural Snapshot" in output


def test_cli_diff(repo, capsys):
    (repo / "main.py").write_text("def run(): return 2\n")

    assert main(["--repo", str(repo), "diff"]) == 0

    output = capsys.readouterr().out

    assert "MODIFIED" in output
    assert "UNKNOWN" in output


def test_cli_invalid_revision(repo, capsys):
    result = main(
        [
            "--repo",
            str(repo),
            "diff",
            "--base",
            "nonexistent",
        ]
    )

    assert result == 2
    assert capsys.readouterr().err


def test_cli_check(repo, capsys):
    body = "(x + 1) * (x + 2) + (x + 3) * (x + 4)"
    (repo / "main.py").write_text(f"def a(x): return {body}\ndef b(x): return {body}\n")
    assert main(["--repo", str(repo), "check"]) == 0
    assert "Verdict: RISK" in capsys.readouterr().out


def test_audit_existing_clone(repo, capsys, monkeypatch):
    monkeypatch.setattr("guardian.cli.lint_worktree", lambda *args: ([], None))
    body = "(x + 1) * (x + 2) + (x + 3) * (x + 4)"
    (repo / "main.py").write_text(f"def a(x): return {body}\ndef b(x): return {body}\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Existing clone")
    assert main(["--repo", str(repo), "check"]) == 0
    assert "Verdict: PASS" in capsys.readouterr().out
    assert main(["--repo", str(repo), "audit"]) == 0
    assert "Verdict: RISK" in capsys.readouterr().out


def test_audit_missing_ruff(repo, capsys, monkeypatch):
    monkeypatch.setattr("guardian.cli.lint_worktree", lambda *args: ([], "Ruff unavailable"))
    assert main(["--repo", str(repo), "audit"]) == 0
    assert "Verdict: UNKNOWN" in capsys.readouterr().out


def test_audit_lint_diagnostic(repo, capsys, monkeypatch):
    monkeypatch.setattr(
        "guardian.cli.lint_worktree", lambda *args: (["main.py:1: F821 name"], None)
    )
    assert main(["--repo", str(repo), "audit"]) == 0
    assert "Verdict: RISK" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("diagnostics", "unavailable", "expected"),
    [
        ([], None, 0),
        (["main.py:1: F821 name"], None, 1),
        ([], "missing", 2),
        (["main.py:1: F821 name"], "missing", 2),
    ],
)
@pytest.mark.parametrize("command", ["check", "audit"])
def test_strict_exit(repo, monkeypatch, diagnostics, unavailable, expected, command):
    monkeypatch.setattr("guardian.cli.lint_worktree", lambda *args: (diagnostics, unavailable))
    assert main(["--repo", str(repo), command, "--strict"]) == expected


def test_forbidden_dependency_blocks(repo, capsys, monkeypatch):
    monkeypatch.setattr("guardian.cli.lint_worktree", lambda *args: ([], None))
    (repo / "main.py").write_text("import helper\n")
    (repo / "helper.py").write_text("value = 1\n")
    assert main(["--repo", str(repo), "check", "--strict", "--forbid", "main.py", "helper.py"]) == 1
    assert "Verdict: BLOCK" in capsys.readouterr().out


def test_default_dashboard(repo, capsys, monkeypatch):
    monkeypatch.setattr("guardian.cli.lint_worktree", lambda *args: ([], None))
    assert main(["--repo", str(repo)]) == 0
    output = capsys.readouterr().out
    assert "HEAD -> worktree" in output
    assert "Duplicate growth" in output
    assert "Verdict: PASS" in output
    assert "\033[" not in output
    monkeypatch.setattr("guardian.cli.lint_worktree", lambda *args: ([], "missing"))
    assert main(["--repo", str(repo)]) == 2
    assert "Verdict: UNKNOWN" in capsys.readouterr().out


def test_behavior_check(repo, capsys, monkeypatch):
    monkeypatch.setattr("guardian.cli.lint_worktree", lambda *args: ([], None))
    (repo / "main.py").write_text("def run(): return 2\n")
    assert main(["--repo", str(repo), "check", "--strict"]) == 1
    output = capsys.readouterr().out
    assert "isolated body differs: main.py::run" in output
    assert "Verdict: RISK" in output
