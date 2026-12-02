from guardian.diff import ChangeKind, compare_snapshots
from guardian.snapshot import snapshot_sources


def compare(before, after):
    return compare_snapshots(
        snapshot_sources(before),
        snapshot_sources(after),
    )


def test_unchanged():
    source = {"main.py": "def run(): return 1"}
    assert not compare(source, source).changes


def test_added():
    result = compare(
        {},
        {"main.py": "def run(): pass"},
    )

    assert len(result.changes) == 1
    assert result.changes[0].kind == ChangeKind.ADDED
    assert result.changes[0].after[0].qualified_name == "run"


def test_removed():
    result = compare(
        {"main.py": "def run(): pass"},
        {},
    )

    assert len(result.changes) == 1
    assert result.changes[0].kind == ChangeKind.REMOVED


def test_modified():
    result = compare(
        {"main.py": "def run(): return 1"},
        {"main.py": "def run(): return 2"},
    )

    assert len(result.changes) == 1
    assert result.changes[0].kind == ChangeKind.MODIFIED


def test_signature_changed():
    result = compare(
        {"main.py": "def run(a): pass"},
        {"main.py": "def run(a, b): pass"},
    )

    assert result.changes[0].kind == ChangeKind.SIGNATURE_CHANGED


def test_async_changed():
    result = compare(
        {"main.py": "def run(): pass"},
        {"main.py": "async def run(): pass"},
    )

    assert result.changes[0].kind == ChangeKind.SIGNATURE_CHANGED


def test_formatting_ignored():
    result = compare(
        {"main.py": "def run(): return 1"},
        {"main.py": "# Comment\n\ndef run():\n    return 1\n"},
    )

    assert not result.changes


def test_moved():
    result = compare(
        {"old.py": "def run(): return 1"},
        {"new.py": "def run(): return 1"},
    )

    assert len(result.changes) == 1
    change = result.changes[0]

    assert change.kind == ChangeKind.MOVED
    assert change.before[0].path == "old.py"
    assert change.after[0].path == "new.py"


def test_ambiguous_move():
    result = compare(
        {"old.py": "def run(): pass"},
        {
            "new1.py": "def run(): pass",
            "new2.py": "def run(): pass",
        },
    )

    assert len(result.changes) == 1
    assert result.changes[0].kind == ChangeKind.AMBIGUOUS


def test_duplicate_definitions():
    result = compare(
        {"main.py": "def run(): pass"},
        {"main.py": ("def run(): pass\ndef run(): return 1\n")},
    )

    assert result.changes[0].kind == ChangeKind.AMBIGUOUS


def test_parse_error_does_not_imply_removal():
    result = compare(
        {"main.py": "def run(): pass"},
        {"main.py": "def broken(:"},
    )

    assert not result.changes
    assert result.excluded_paths == ("main.py",)


def test_same_name_different_files():
    result = compare(
        {
            "a.py": "def run(): return 1",
            "b.py": "def run(): return 2",
        },
        {
            "a.py": "def run(): return 3",
            "b.py": "def run(): return 2",
        },
    )

    assert len(result.changes) == 1
    assert result.changes[0].before[0].path == "a.py"


def test_duplicate_definitions_formatting_ignored():
    source = "def run(): pass\ndef run(): return 1\n"
    assert not compare({"a.py": source}, {"a.py": "\n\n" + source}).changes
