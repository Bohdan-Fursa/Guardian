from collections import defaultdict
from dataclasses import dataclass
from enum import Enum

from guardian.model import Entity, RepositorySnapshot


class ChangeKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    MODIFIED = "modified"
    MOVED = "moved"
    SIGNATURE_CHANGED = "signature_changed"
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True, slots=True)
class EntityChange:
    kind: ChangeKind
    before: tuple[Entity, ...] = ()
    after: tuple[Entity, ...] = ()


@dataclass(frozen=True, slots=True)
class StructuralDiff:
    changes: tuple[EntityChange, ...]
    excluded_paths: tuple[str, ...] = ()


def _index(entities):
    result = defaultdict(list)

    for entity in entities:
        key = (
            entity.path,
            entity.qualified_name,
            entity.kind,
        )
        result[key].append(entity)

    return result


def _move_key(entity: Entity):
    return (
        entity.qualified_name,
        entity.kind,
        entity.structural_hash,
    )


def compare_snapshots(
    before: RepositorySnapshot,
    after: RepositorySnapshot,
) -> StructuralDiff:
    excluded = {issue.path for issue in (*before.issues, *after.issues)}

    old = _index(e for e in before.entities if e.path not in excluded)
    new = _index(e for e in after.entities if e.path not in excluded)

    changes = []
    removed = []
    added = []

    for key in sorted(old.keys() | new.keys()):
        previous = tuple(old.get(key, ()))
        current = tuple(new.get(key, ()))

        if len(previous) > 1 or len(current) > 1:
            if tuple(e.structural_hash for e in previous) != tuple(
                e.structural_hash for e in current
            ):
                changes.append(
                    EntityChange(
                        ChangeKind.AMBIGUOUS,
                        previous,
                        current,
                    )
                )
            continue

        if not previous:
            added.append(current[0])
            continue

        if not current:
            removed.append(previous[0])
            continue

        a, b = previous[0], current[0]

        if a.signature != b.signature or a.is_async != b.is_async:
            changes.append(
                EntityChange(
                    ChangeKind.SIGNATURE_CHANGED,
                    previous,
                    current,
                )
            )
        elif a.structural_hash != b.structural_hash:
            changes.append(
                EntityChange(
                    ChangeKind.MODIFIED,
                    previous,
                    current,
                )
            )

    removed_by_hash = defaultdict(list)
    added_by_hash = defaultdict(list)

    for entity in removed:
        removed_by_hash[_move_key(entity)].append(entity)

    for entity in added:
        added_by_hash[_move_key(entity)].append(entity)

    for key in sorted(removed_by_hash.keys() | added_by_hash.keys()):
        previous = tuple(removed_by_hash.get(key, ()))
        current = tuple(added_by_hash.get(key, ()))

        if previous and current:
            kind = ChangeKind.MOVED if len(previous) == len(current) == 1 else ChangeKind.AMBIGUOUS
            changes.append(EntityChange(kind, previous, current))
        else:
            for entity in previous:
                changes.append(EntityChange(ChangeKind.REMOVED, (entity,)))

            for entity in current:
                changes.append(
                    EntityChange(
                        ChangeKind.ADDED,
                        after=(entity,),
                    )
                )

    return StructuralDiff(
        changes=tuple(changes),
        excluded_paths=tuple(sorted(excluded)),
    )
