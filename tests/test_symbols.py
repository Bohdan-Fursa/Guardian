from guardian.snapshot import snapshot_sources
from guardian.symbols import removed_symbol_references, symbol_references


def test_relative_alias():
    snapshot = snapshot_sources(
        {
            "src/pkg/a.py": "from .b import run as execute",
            "src/pkg/b.py": "def run(): pass",
        }
    )
    (ref,) = symbol_references(snapshot)
    assert (ref.module, ref.name, ref.target) == ("pkg.b", "run", "src/pkg/b.py")


def test_removed_imported_symbol():
    sources = {"a.py": "from b import run", "b.py": "def run(): pass"}
    before = snapshot_sources(sources)
    after = snapshot_sources({**sources, "b.py": "def other(): pass"})
    assert len(removed_symbol_references(before, after)) == 1


def test_import_removed_too():
    before = snapshot_sources({"a.py": "from b import run", "b.py": "def run(): pass"})
    assert not removed_symbol_references(before, snapshot_sources({"a.py": ""}))


def test_unreadable_target():
    before = snapshot_sources({"a.py": "from b import run", "b.py": "def run(): pass"})
    after = snapshot_sources({"a.py": "from b import run", "b.py": "def"})
    assert not removed_symbol_references(before, after)


def test_external_import_ignored():
    snapshot = snapshot_sources({"a.py": "from external import run"})
    assert not symbol_references(snapshot)
