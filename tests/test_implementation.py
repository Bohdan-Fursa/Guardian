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


@pytest.mark.parametrize('exit_statement', ['break', 'continue', 'return None'])
def test_new_exit_bypasses_existing_loop_operations(exit_statement):
    old = 'async def f(items):\n    for item in items:\n        await work(item)\n'
    new = old.replace(
        '        await', f'        if blocked(item):\n            {exit_statement}\n        await'
    )
    assert 'control_bypass' in codes(old, new)


def test_existing_operation_becomes_conditional():
    old = 'async def f(x):\n    await work(x)\n'
    new = 'async def f(x):\n    if x:\n        await work(x)\n'
    assert 'control_restricted' in codes(old, new)


def test_new_terminal_return_does_not_bypass():
    old = 'def f():\n    work()\n'
    assert 'control_bypass' not in codes(old, old + '    return 1\n')
