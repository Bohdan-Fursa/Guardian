from dataclasses import dataclass
from fnmatch import fnmatchcase

from guardian.graph import Edge
from guardian.model import Entity, RepositorySnapshot


@dataclass(frozen=True)
class ForbiddenDependency:
    source: str
    target: str


def forbidden_edges(
    edges: frozenset[Edge], rules: tuple[ForbiddenDependency, ...]
) -> tuple[Edge, ...]:
    return tuple(
        edge
        for edge in sorted(edges)
        if any(
            fnmatchcase(edge.source, rule.source) and fnmatchcase(edge.target, rule.target)
            for rule in rules
        )
    )


def complexity_growth(
    before: RepositorySnapshot, after: RepositorySnapshot
) -> tuple[tuple[Entity, Entity], ...]:
    def index(snapshot: RepositorySnapshot) -> dict[tuple, list[Entity]]:
        result: dict[tuple, list[Entity]] = {}
        for entity in snapshot.entities:
            if entity.complexity is not None:
                key = (entity.path, entity.qualified_name, entity.kind)
                result.setdefault(key, []).append(entity)
        return result

    old, new = index(before), index(after)
    changes = []
    for key in sorted(old.keys() & new.keys()):
        if len(old[key]) != 1 or len(new[key]) != 1:
            continue
        a, b = old[key][0], new[key][0]
        if a.complexity is not None and b.complexity is not None and b.complexity > a.complexity:
            changes.append((a, b))
    return tuple(changes)
