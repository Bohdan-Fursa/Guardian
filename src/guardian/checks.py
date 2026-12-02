from collections import defaultdict

from guardian.model import Entity, RepositorySnapshot


def check_duplicates(
    before: RepositorySnapshot, after: RepositorySnapshot
) -> tuple[tuple[Entity, ...], ...]:
    """Report increased multiplicity of nontrivial exact normalized AST clones."""
    excluded = {issue.path for issue in (*before.issues, *after.issues)}

    def groups(snapshot: RepositorySnapshot) -> dict[str, list[Entity]]:
        result: dict[str, list[Entity]] = defaultdict(list)
        for entity in snapshot.entities:
            if entity.clone_hash is not None and entity.path not in excluded:
                result[entity.clone_hash].append(entity)
        return result

    old, new = groups(before), groups(after)
    return tuple(
        tuple(entities)
        for key, entities in sorted(new.items())
        if len(entities) > max(1, len(old.get(key, ())))
    )
