from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePosixPath


def is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


@dataclass(frozen=True, slots=True)
class Finding:
    """What an analysis observed; whether it is acceptable is decided by policy."""

    code: str
    message: str
    path: str | None = None
    entity: str | None = None


@dataclass(frozen=True, order=True)
class InvalidCall:
    name: str
    positional: int
    keywords: tuple[str, ...]
    line: int


class EntityKind(str, Enum):
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"


@dataclass(frozen=True, slots=True)
class ImplementationProfile:
    stub: bool
    guards: tuple[str, ...]  # digests of reachable assert/raise statements
    branches: tuple[str, ...]  # digests of branching constructs
    suppressed: int
    calls: tuple[tuple[str, int], ...]
    flow: tuple = ((), ())


@dataclass(frozen=True, slots=True)
class Entity:
    path: str
    qualified_name: str
    kind: EntityKind
    line: int
    end_line: int
    signature: str
    structural_hash: str
    bases: tuple[str, ...] = ()
    is_async: bool = False
    clone_hash: str | None = None
    complexity: int | None = None
    assertion_count: int = 0
    trivial_assertion_count: int = 0  # assertions that can never fail
    strong_assertion_count: int = 0  # assertions pinning an exact value or exception
    implementation: ImplementationProfile | None = None
    body_nodes: int | None = None
    nesting_depth: int | None = None
    logic_nodes: int | None = None
    disabled: bool = False
    clone_tokens: tuple[str, ...] | None = field(default=None, repr=False)
    forwards: str | None = None  # callee when the function only passes its parameters on


@dataclass(frozen=True, slots=True)
class Import:
    module: str
    name: str | None
    alias: str | None
    level: int
    line: int
    scope: str


@dataclass(frozen=True, slots=True)
class ParseIssue:
    path: str
    message: str
    line: int | None


@dataclass(frozen=True, slots=True)
class FileSnapshot:
    path: str
    entities: tuple[Entity, ...] = ()
    imports: tuple[Import, ...] = ()
    issues: tuple[ParseIssue, ...] = ()
    invalid_calls: tuple[InvalidCall, ...] = ()
    ast_nodes: int = 0
    logic_nodes: int = 0
    # Names the module uses (loads, attributes, imported symbols, identifier strings, decorated
    # definitions), and for each top-level definition the module names it refers to.
    references: frozenset[str] = field(default=frozenset(), repr=False)
    links: tuple[tuple[str, frozenset[str]], ...] = field(default=(), repr=False)
    source: str | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class RepositorySnapshot:
    files: tuple[FileSnapshot, ...]

    @property
    def entities(self) -> tuple[Entity, ...]:
        return tuple(entity for file in self.files for entity in file.entities)

    @property
    def imports(self) -> tuple[Import, ...]:
        return tuple(item for file in self.files for item in file.imports)

    @property
    def issues(self) -> tuple[ParseIssue, ...]:
        return tuple(issue for file in self.files for issue in file.issues)
