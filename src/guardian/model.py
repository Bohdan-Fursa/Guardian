from dataclasses import dataclass
from enum import Enum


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
    trivial_assertion_count: int = 0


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
