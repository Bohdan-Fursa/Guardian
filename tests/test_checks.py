from guardian.checks import check_duplicates
from guardian.snapshot import snapshot_sources

BODY = "(x + 1) * (x + 2) + (x + 3) * (x + 4)"
A = f"def first(x): return {BODY}\n"
B = f"def second(x): return {BODY}\n"


def check(old, new):
    return check_duplicates(snapshot_sources(old), snapshot_sources(new))


def test_new_clone():
    result = check({"a.py": A}, {"a.py": A, "b.py": B})
    assert len(result) == 1
    assert {e.qualified_name for e in result[0]} == {"first", "second"}


def test_rename_not_clone():
    assert not check({"a.py": A}, {"a.py": B})


def test_existing_clone_not_new():
    sources = {"a.py": A + B}
    assert not check(sources, sources)


def test_small_stubs_ignored():
    assert not check({}, {"a.py": "def a(): pass\ndef b(): pass"})


def test_distinct_bodies():
    assert not check({}, {"a.py": A + B.replace("x + 4", "x + 5")})


def test_unreadable_baseline_excluded():
    assert not check({"a.py": "def broken(:"}, {"a.py": A + B})


def test_clone_growth_from_two_to_three():
    assert len(check({"a.py": A + B}, {"a.py": A + B + B.replace("second", "third")})) == 1
