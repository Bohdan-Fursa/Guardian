from guardian.architecture import ForbiddenDependency, complexity_growth, forbidden_edges
from guardian.graph import Edge
from guardian.model import RepositorySnapshot
from guardian.parser import parse_source


def test_forbidden_edges():
    edge = Edge("src/core/model.py", "src/ui/view.py")
    other = Edge("src/ui/view.py", "src/core/model.py")
    rules = (ForbiddenDependency("src/core/*", "src/ui/*"),)
    assert forbidden_edges(frozenset((edge, other)), rules) == (edge,)
    assert not forbidden_edges(frozenset((edge,)), ())


def test_complexity_growth():
    before = RepositorySnapshot((parse_source("def f(x): return x", "a.py"),))
    after = RepositorySnapshot((parse_source("def f(x):\n if x and x > 1: return x", "a.py"),))
    ((old, new),) = complexity_growth(before, after)
    assert (old.complexity, new.complexity) == (1, 3)


def test_nested_complexity_excluded():
    file = parse_source("def f():\n def g(x):\n  if x: return x\n return g", "a.py")
    assert [entity.complexity for entity in file.entities] == [1, 2]
