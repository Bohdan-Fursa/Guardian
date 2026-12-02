import pytest

from guardian.engine import detect
from guardian.snapshot import snapshot_sources


def codes(old, new):
    return {
        f.code for f in detect(snapshot_sources({"a.py": old}), snapshot_sources({"a.py": new}))
    }


@pytest.mark.parametrize("body", ["pass", "...", "return None", "return", '"doc"'])
def test_stub(body):
    assert codes("def f():\n    return work()", "def f():\n    " + body) == {"implementation_stub"}


def test_loss():
    old = "def f(x):\n    if not x:\n        raise ValueError()\n    return work(x)"
    assert codes(old, "def f(x):\n    return x") == {
        "validation_removed",
        "branch_removed",
        "call_removed",
    }
    assert not codes(old, old.replace("x", "y"))


def test_handler():
    old = "def f():\n    try:\n        work()\n    except ValueError:\n        raise"
    assert "exception_suppressed" in codes(old, old.replace("raise", "pass"))


def test_nested_scope():
    old = "def f():\n    def g():\n        return work()\n    return g()"
    assert codes(old, old.replace("work()", "None")) == {"implementation_stub"}


def test_duplicate_identity():
    assert not codes("def f():\n    return work()\ndef f():\n    return 1", "def f():\n    pass")


def test_parse_error():
    assert codes("def f():\n    return work()", "def f(") == {"parse_issue"}
