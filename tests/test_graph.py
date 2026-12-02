from guardian.graph import Edge, dependency_edges, new_cycle_edges
from guardian.snapshot import snapshot_sources


def graph(sources):
    return dependency_edges(snapshot_sources(sources))


def test_absolute_and_relative_imports():
    edges = graph(
        {
            "src/pkg/__init__.py": "",
            "src/pkg/a.py": "from . import b",
            "src/pkg/b.py": "import pkg.a\nimport os",
        }
    )
    assert edges == {Edge("src/pkg/a.py", "src/pkg/b.py"), Edge("src/pkg/b.py", "src/pkg/a.py")}


def test_new_cycle():
    before = graph({"a.py": "import b", "b.py": ""})
    after = graph({"a.py": "import b", "b.py": "import a"})
    assert new_cycle_edges(before, after) == (("b.py", "a.py", "b.py"),)
    assert not new_cycle_edges(after, after)
    assert not new_cycle_edges(after, before)


def test_no_cycle():
    assert not new_cycle_edges(frozenset(), graph({"a.py": "import b", "b.py": ""}))


def test_from_symbol():
    assert graph({"a.py": "from b import run", "b.py": "def run(): pass"}) == {Edge("a.py", "b.py")}
