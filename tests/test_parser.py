from guardian.model import EntityKind
from guardian.parser import parse_source


def test_function_signature():
    snapshot = parse_source(
        "def add(a: int, b: int = 1) -> int:\n    return a + b\n",
        "example.py",
    )
    entity = snapshot.entities[0]

    assert entity.qualified_name == "add"
    assert entity.kind == EntityKind.FUNCTION
    assert entity.signature == "(a: int, b: int=1) -> int"
    assert entity.line == 1
    assert entity.end_line == 2


def test_class_and_method():
    snapshot = parse_source(
        "class Service(Base):\n    def run(self):\n        pass\n",
        "service.py",
    )
    cls, method = snapshot.entities

    assert cls.kind == EntityKind.CLASS
    assert cls.bases == ("Base",)
    assert method.kind == EntityKind.METHOD
    assert method.qualified_name == "Service.run"


def test_nested_function():
    snapshot = parse_source(
        "def outer():\n    def inner():\n        pass\n",
        "nested.py",
    )

    assert snapshot.entities[1].qualified_name == "outer.inner"
    assert snapshot.entities[1].kind == EntityKind.FUNCTION


def test_async_function():
    snapshot = parse_source(
        "async def fetch():\n    pass\n",
        "async_example.py",
    )

    assert snapshot.entities[0].is_async


def test_imports():
    snapshot = parse_source(
        "import os\nimport numpy as np\nfrom .core import run\n",
        "imports.py",
    )

    assert len(snapshot.imports) == 3
    assert snapshot.imports[0].module == "os"
    assert snapshot.imports[1].alias == "np"
    assert snapshot.imports[2].module == "core"
    assert snapshot.imports[2].name == "run"
    assert snapshot.imports[2].level == 1


def test_local_import_scope():
    snapshot = parse_source(
        "def run():\n    import os\n",
        "local.py",
    )

    assert snapshot.imports[0].scope == "run"


def test_hash_ignores_formatting():
    before = parse_source(
        "def add(a,b):\n    return a+b\n",
        "example.py",
    )
    after = parse_source(
        "# Comment\n\ndef add(a, b):\n    return a + b\n",
        "example.py",
    )

    assert before.entities[0].structural_hash == after.entities[0].structural_hash


def test_hash_detects_body_change():
    before = parse_source(
        "def run():\n    return 1\n",
        "example.py",
    )
    after = parse_source(
        "def run():\n    return 2\n",
        "example.py",
    )

    assert before.entities[0].structural_hash != after.entities[0].structural_hash


def test_syntax_error():
    snapshot = parse_source("def broken(:", "broken.py")

    assert len(snapshot.issues) == 1
    assert snapshot.issues[0].path == "broken.py"
    assert snapshot.issues[0].line == 1
    assert not snapshot.entities


def test_empty_source():
    snapshot = parse_source("", "empty.py")

    assert not snapshot.entities
    assert not snapshot.imports
    assert not snapshot.issues
