from guardian.history import features, history
from guardian.snapshot import snapshot_sources


def test_features():
    result = features(snapshot_sources({"a.py": "def test_x():\n    return 1\n"}))
    assert result["test_functions"] == 1
    assert result["ast_nodes"] > 0
    assert result["complexity_total"] == 1
    assert result["complete"]


def test_incomplete():
    assert not features(snapshot_sources({"a.py": "def"}))["complete"]


def test_history(tmp_path):
    import subprocess

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    for source in ("x = 1", "def f(): pass"):
        (tmp_path / "a.py").write_text(source)
        git("add", "a.py")
        git("commit", "-m", source)
    rows = history(tmp_path, 2)
    assert [row["entities"] for row in rows] == [0, 1]
