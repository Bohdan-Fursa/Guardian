from guardian.engine import detect
from guardian.snapshot import snapshot_sources


def codes(old, new):
    return {f.code for f in detect(snapshot_sources(old), snapshot_sources(new))}


def test_function_growth():
    old = {"a.py": "def f(x):\n    return x\n"}
    new = {"a.py": "def f(x):\n" + "    x += 1\n" * 40 + "    return x\n"}
    assert "function_growth" in codes(old, new)
    assert not codes(old, {"a.py": "\n" * 100 + old["a.py"]})


def test_complexity_and_nesting():
    old = {"a.py": "def f(x):\n    return x\n"}
    body = "".join("    " * i + "if x:\n" for i in range(1, 10))
    new = {"a.py": "def f(x):\n" + body + "    " * 10 + "return x\n"}
    assert {"complexity_growth", "nesting_growth"} <= codes(old, new)


def test_module_growth():
    assert "module_growth" in codes({"a.py": "x = 0"}, {"a.py": "x = 1\n" * 200})


def test_dependency_growth():
    old = {f"m{i}.py": "x = 1" for i in range(6)}
    old["a.py"] = "x = 1"
    new = {**old, "a.py": "\n".join(f"import m{i}" for i in range(6))}
    assert "dependency_growth" in codes(old, new)


def test_new_function_and_module():
    assert not codes({}, {"a.py": "def f(x):\n" + "    x += 1\n" * 200 + "    return x"})


def test_nested_function_scope():
    old = {"a.py": "def f():\n    def g():\n        return 1\n    return g()"}
    new = {
        "a.py": "def f():\n    def g():\n"
        + "        x = 1\n" * 40
        + "        return 1\n    return g()"
    }
    findings = detect(snapshot_sources(old), snapshot_sources(new))
    growth = [f for f in findings if f.code == "function_growth"]
    assert len(growth) == 1 and "::f.g:" in growth[0].message


def test_literal_table_growth():
    old = {"a.py": "def f():\n    return [(1, 'a')]\n"}
    new = {"a.py": "def f():\n    return [" + "(1, 'a')," * 400 + "]\n"}
    assert not codes(old, new)


def test_module_literal_table_growth():
    assert not codes({"a.py": "DATA = [1]"}, {"a.py": "DATA = [" + "1," * 1000 + "]"})


def test_dynamic_table_growth():
    old = {"a.py": "def f(x):\n    return [process(x)]\n"}
    new = {"a.py": "def f(x):\n    return [" + "process(x)," * 100 + "]\n"}
    assert "function_growth" in codes(old, new)


def test_raw_size_retained():
    from guardian.parser import parse_source

    snapshot = parse_source("def f():\n    return [1, 2, 3]\n", "a.py")
    entity = snapshot.entities[0]
    assert entity.body_nodes > entity.logic_nodes
    assert snapshot.ast_nodes > snapshot.logic_nodes
