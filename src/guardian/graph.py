from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

from guardian.model import RepositorySnapshot


@dataclass(frozen=True, order=True)
class Edge:
    source: str
    target: str


def dependency_edges(snapshot: RepositorySnapshot) -> frozenset[Edge]:
    modules: dict[str, list[str]] = defaultdict(list)
    names = {}
    for file in snapshot.files:
        parts = list(PurePosixPath(file.path).with_suffix("").parts)
        if parts[0] == "src":
            parts.pop(0)
        if parts[-1] == "__init__":
            parts.pop()
        name = ".".join(parts)
        names[file.path] = name
        modules[name].append(file.path)

    edges = set()
    for file in snapshot.files:
        name = names[file.path]
        package = name if file.path.endswith("/__init__.py") else name.rpartition(".")[0]
        for item in file.imports:
            module = item.module
            if item.level:
                parts = package.split(".") if package else []
                if item.level > len(parts):
                    continue
                prefix = parts[: len(parts) - item.level + 1]
                module = ".".join(prefix + ([module] if module else []))
            candidates = [module]
            if item.name and item.name != "*":
                candidates.insert(0, f"{module}.{item.name}")
            for candidate in candidates:
                paths = modules.get(candidate, [])
                if len(paths) == 1:
                    if paths[0] != file.path:
                        edges.add(Edge(file.path, paths[0]))
                    break
    return frozenset(edges)


def cycle_witness(edge: Edge, edges: frozenset[Edge]) -> tuple[str, ...]:
    adjacency = defaultdict(list)
    for link in sorted(edges):
        adjacency[link.source].append(link.target)
    parents = {edge.target: None}
    queue = [edge.target]
    for node in queue:
        if node == edge.source:
            path = []
            while node is not None:
                path.append(node)
                node = parents[node]
            return (edge.source, *reversed(path))
        for target in adjacency[node]:
            if target not in parents:
                parents[target] = node
                queue.append(target)
    return ()


def new_cycle_edges(before: frozenset[Edge], after: frozenset[Edge]):
    return tuple(path for edge in sorted(after - before) if (path := cycle_witness(edge, after)))
