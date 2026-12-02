import subprocess

from guardian.snapshot import snapshot_sources, snapshot_worktree


def git(root, *args):
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
    )


def test_snapshot_sources():
    snapshot = snapshot_sources(
        {
            "b.py": "def second(): pass",
            "a.py": "def first(): pass",
            "README.md": "# Project",
        }
    )

    assert [file.path for file in snapshot.files] == ["a.py", "b.py"]
    assert [entity.qualified_name for entity in snapshot.entities] == ["first", "second"]


def test_snapshot_aggregates_imports():
    snapshot = snapshot_sources(
        {
            "a.py": "import os",
            "b.py": "import sys",
        }
    )

    assert len(snapshot.imports) == 2


def test_snapshot_preserves_parse_issues():
    snapshot = snapshot_sources(
        {
            "valid.py": "def run(): pass",
            "broken.py": "def broken(:",
        }
    )

    assert len(snapshot.files) == 2
    assert len(snapshot.entities) == 1
    assert len(snapshot.issues) == 1


def test_empty_repository():
    assert snapshot_sources({}).files == ()


def test_worktree_includes_tracked_and_untracked(tmp_path):
    git(tmp_path, "init")

    (tmp_path / "tracked.py").write_text("def first(): pass")
    git(tmp_path, "add", "tracked.py")

    (tmp_path / "untracked.py").write_text("def second(): pass")

    snapshot = snapshot_worktree(tmp_path)

    assert len(snapshot.files) == 2
    assert len(snapshot.entities) == 2


def test_worktree_respects_gitignore(tmp_path):
    git(tmp_path, "init")

    (tmp_path / ".gitignore").write_text(".venv/\n")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "ignored.py").write_text("def ignored(): pass")
    (tmp_path / "main.py").write_text("def run(): pass")

    snapshot = snapshot_worktree(tmp_path)

    assert [file.path for file in snapshot.files] == ["main.py"]


def test_worktree_deleted_file(tmp_path):
    git(tmp_path, "init")

    target = tmp_path / "deleted.py"
    target.write_text("def run(): pass")
    git(tmp_path, "add", "deleted.py")
    target.unlink()

    assert not snapshot_worktree(tmp_path).files


def test_worktree_source_encoding(tmp_path):
    git(tmp_path, "init")

    (tmp_path / "encoded.py").write_bytes(b"# coding: latin-1\nvalue = 'caf\xe9'\n")

    snapshot = snapshot_worktree(tmp_path)

    assert len(snapshot.files) == 1
    assert not snapshot.issues


def test_worktree_symlink(tmp_path):
    git(tmp_path, "init")

    (tmp_path / "main.py").write_text("def run(): pass")
    (tmp_path / "link.py").symlink_to(tmp_path / "main.py")

    snapshot = snapshot_worktree(tmp_path)

    assert len(snapshot.files) == 2
    assert len(snapshot.entities) == 1
    assert len(snapshot.issues) == 1
