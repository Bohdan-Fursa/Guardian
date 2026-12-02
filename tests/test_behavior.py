from itertools import product

import pytest

from guardian.behavior import VALUES, compare, execute, function


@pytest.mark.parametrize(
    ("old", "new", "status"),
    [
        ("return x + 1", "return 1 + x", "CHANGED"),
        ("return x + 1", "return x + 2", "CHANGED"),
        ("return x // 2", "return x // 0", "CHANGED"),
        ("return x", 'return open("file")', "UNSUPPORTED"),
        ("return x", "return 2 ** 1000", "UNSUPPORTED"),
        ("return x", "return missing", "UNSUPPORTED"),
        ("return x", "return True", "CHANGED"),
        ("return x", "return (", "UNKNOWN"),
    ],
)
def test_compare(old, new, status):
    assert compare(f"def f(x):\n    {old}", f"def f(x):\n    {new}", "f")["status"] == status


def test_branch_and_assignment():
    old = "def f(x):\n    if x:\n        return 1\n    return 0"
    new = "def f(x):\n    y = 0\n    if x:\n        y = 1\n    return y"
    assert compare(old, new, "f") == {"status": "MATCHED", "checked": 9}


def test_no_module_execution():
    source = "raise RuntimeError()\ndef f(x):\n    return x"
    assert compare(source, source, "f")["status"] == "MATCHED"


@pytest.mark.parametrize(
    "body",
    [
        "return x + y",
        "return x - y",
        "return x * y",
        "return x // y",
        "return x % y",
        "return x and y",
        "return x or y",
        "return not x",
        "return -x",
        "return +x",
        "return x < y < 2",
        "return x == y",
        "return x != y",
        "return x >= y",
        "return x <= y",
        "return x > y",
        "if x:\n        z = y\n    return z",
        "a = b = x\n    return a + b",
        "if x:\n        return y\n    pass",
        "return x and (1 // y)",
        "return x or (1 // y)",
    ],
)
def test_cpython_differential(body):
    # Only fixed, trusted test fixtures are executed by CPython.
    source = f"def f(x, y):\n    {body}\n"
    namespace = {}
    exec(compile(source, "<fixture>", "exec"), namespace)  # noqa: S102
    node = function(source, "f")
    for values in product(VALUES, repeat=2):
        try:
            value = namespace["f"](*values)
            expected = ("return", type(value).__name__, value)
        except (TypeError, ZeroDivisionError, UnboundLocalError) as exc:
            expected = ("exception", type(exc).__name__, str(exc))
        assert execute(node, values) == expected


def test_invalid_module_syntax():
    source = "return 1\ndef f(x):\n    return x"
    assert compare(source, source, "f")["status"] == "UNKNOWN"


def test_exception_messages_differ():
    old = "def f(x):\n    return None + 1"
    new = "def f(x):\n    return None - 1"
    assert compare(old, new, "f")["status"] == "CHANGED"


def test_integer_budget():
    source = f"def f(x):\n    return {2**200} * {2**200}"
    assert compare(source, source, "f")["status"] == "UNKNOWN"


def test_source_budget():
    source = "#" * 65537
    assert compare(source, source, "f")["status"] == "UNKNOWN"


def test_bool_refactor():
    old = "def f(x):\n    if x:\n        return True\n    return False"
    new = "def f(x):\n    return bool(x)"
    assert compare(old, new, "f")["status"] == "MATCHED"


def test_abs_differential():
    node = function("def f(x): return abs(x)", "f")
    for value in VALUES:
        try:
            result = abs(value)
            expected = ("return", type(result).__name__, result)
        except TypeError as exc:
            expected = ("exception", type(exc).__name__, str(exc))
        assert execute(node, (value,)) == expected


def test_shadowed_builtin():
    source = "def f(bool): return bool(1)"
    assert compare(source, source, "f")["status"] == "UNSUPPORTED"


def test_module_builtin_binding():
    source = "bool = None\ndef f(x): return bool(x)"
    assert compare(source, source, "f")["status"] == "UNSUPPORTED"


@pytest.mark.parametrize(
    "body",
    [
        "return x[0]",
        "return x[1:]",
        "return x[::-1]",
        "return x[::0]",
        "return [x, (x,)]",
        "return {x: 1}",
        "return x * 2",
        "assert x, 'required'\n    return x",
    ],
)
def test_container_differential(body):
    from guardian.behavior import CONTAINER_VALUES

    source = f"def f(x):\n    {body}\n"
    namespace = {}
    exec(compile(source, "<fixture>", "exec"), namespace)  # noqa: S102
    node = function(source, "f")
    for value in (*VALUES, *CONTAINER_VALUES):
        try:
            result = namespace["f"](value)
            expected = ("return", type(result).__name__, result)
        except (TypeError, IndexError, KeyError, ValueError, AssertionError) as exc:
            expected = ("exception", type(exc).__name__, str(exc))
        assert execute(node, (value,)) == expected


def test_default_change():
    assert compare("def f(x=1): return x", "def f(x=2): return x", "f")["status"] == "CHANGED"


def test_positional_only():
    source = "def f(x, /): return x"
    assert compare(source, source, "f")["status"] == "MATCHED"


def test_container_type_change():
    assert compare("def f(): return [True]", "def f(): return [1]", "f")["status"] == "CHANGED"


def test_container_budget():
    source = "def f(): return [0] * 1000000000"
    assert compare(source, source, "f")["status"] == "UNKNOWN"


def test_nested_container_budget():
    source = "def f():\n    a = [0] * 50\n    return [a] * 50"
    assert compare(source, source, "f")["status"] == "UNKNOWN"


def test_index_change():
    assert compare("def f(x): return x[0]", "def f(x): return x[1]", "f")["status"] == "CHANGED"
