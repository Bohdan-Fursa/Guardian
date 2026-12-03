from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

from guardian.model import RepositorySnapshot


@dataclass(frozen=True, order=True)
class SymbolReference:
    source: str
    scope: str
    module: str
    name: str
    target: str


def symbol_index(snapshot: RepositorySnapshot) -> dict[tuple[str, str], str]:
    modules = defaultdict(list)
    for file in snapshot.files:
        parts = list(PurePosixPath(file.path).with_suffix("").parts)
        if parts[0] == "src":
            parts.pop(0)
        if parts and parts[-1] == "__init__":
            parts.pop()
        modules[".".join(parts)].append(file)
    index = {}
    for module, files in modules.items():
        if len(files) != 1 or files[0].issues:
            continue
        file = files[0]
        counts = Counter(entity.qualified_name for entity in file.entities)
        for name, count in counts.items():
            if count == 1 and "." not in name:
                index[module, name] = file.path
    return index


def named_imports(snapshot: RepositorySnapshot):
    """(file, import, absolute module) for named imports of parseable files."""
    for file in snapshot.files:
        if file.issues:
            continue
        parts = list(PurePosixPath(file.path).with_suffix("").parts)
        if parts[0] == "src":
            parts.pop(0)
        package = parts[:-1]
        for item in file.imports:
            if not item.name or item.name == "*":
                continue
            module = item.module
            if item.level:
                if item.level > len(package):
                    continue
                prefix = package[: len(package) - item.level + 1]
                module = ".".join(prefix + ([module] if module else []))
            yield file, item, module


def import_requests(snapshot: RepositorySnapshot) -> set[tuple[str, str, str, str]]:
    return {(file.path, item.scope, module, item.name) for file, item, module in named_imports(snapshot)}


def imported_names(snapshot: RepositorySnapshot) -> dict[tuple[str, str], tuple[str, str]]:
    """(file, local name) -> (defining file, name) for module-level imports of repository symbols."""
    index = symbol_index(snapshot)
    return {
        (file.path, item.alias or item.name): (index[module, item.name], item.name)
        for file, item, module in named_imports(snapshot)
        if not item.scope and (module, item.name) in index
    }


def symbol_references(snapshot: RepositorySnapshot) -> frozenset[SymbolReference]:
    index = symbol_index(snapshot)
    return frozenset(
        SymbolReference(source, scope, module, name, index[module, name])
        for source, scope, module, name in import_requests(snapshot)
        if (module, name) in index
    )


def removed_symbol_references(
    before: RepositorySnapshot, after: RepositorySnapshot
) -> tuple[SymbolReference, ...]:
    requests = import_requests(after)
    index = symbol_index(after)
    unreadable = {issue.path for issue in after.issues}
    return tuple(
        sorted(
            ref
            for ref in symbol_references(before)
            if (ref.source, ref.scope, ref.module, ref.name) in requests
            and (ref.module, ref.name) not in index
            and ref.target not in unreadable
        )
    )
