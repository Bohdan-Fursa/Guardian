"""Thresholded structural growth signals, not semantic verdicts."""

import ast
from collections import Counter, defaultdict

from guardian.graph import dependency_edges
from guardian.model import Finding

CONTAINERS = (ast.List, ast.Tuple, ast.Dict, ast.Set)


def data_nodes(node):
    """Count literal container scaffolding, never discount executable expressions."""
    if not isinstance(node, CONTAINERS) or isinstance(getattr(node, "ctx", None), ast.Store):
        return 0
    return 1 + sum(
        isinstance(child, (ast.Constant, ast.Load)) for child in ast.iter_child_nodes(node)
    )


def logic_size(node):
    return sum(1 - data_nodes(item) for item in ast.walk(node))


def body_metrics(node):
    pending = [(item, 0) for item in node.body]
    if ast.get_docstring(node, clean=False) is not None:
        pending = pending[1:]
    size = depth = data = 0
    controls = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.Try,
        ast.TryStar,
        ast.With,
        ast.AsyncWith,
        ast.Match,
    )
    while pending:
        item, level = pending.pop()
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        size += 1
        data += data_nodes(item)
        level += isinstance(item, controls)
        depth = max(depth, level)
        pending.extend((child, level) for child in ast.iter_child_nodes(item))
    return size, depth, size - data


def growth_findings(before, after, excluded, old_edges=None, new_edges=None):
    def index(snapshot):
        groups = defaultdict(list)
        for entity in snapshot.entities:
            if entity.path not in excluded and entity.body_nodes is not None:
                groups[entity.path, entity.qualified_name, entity.kind].append(entity)
        return groups

    old, new = index(before), index(after)
    for key in sorted(old.keys() & new.keys()):
        if len(old[key]) != 1 or len(new[key]) != 1:
            continue
        a, b = old[key][0], new[key][0]
        for code, x, y, minimum, delta in (
            ("function_growth", a.logic_nodes, b.logic_nodes, 120, 60),
            ("complexity_growth", a.complexity, b.complexity, 10, 5),
            ("nesting_growth", a.nesting_depth, b.nesting_depth, 4, 2),
        ):
            if x is not None and y is not None and y >= minimum and y - x >= delta and y >= 1.5 * x:
                yield Finding(code, f"{code}: {b.path}::{b.qualified_name}: {x} -> {y}", b.path,
                              b.qualified_name)

    old_files = {f.path: f for f in before.files if f.path not in excluded}
    new_files = {f.path: f for f in after.files if f.path not in excluded}
    # Count only resolved internal outgoing dependencies; skip when parsing is incomplete.
    old_counts = Counter(
        e.source for e in (dependency_edges(before) if old_edges is None else old_edges)
    )
    new_counts = Counter(
        e.source for e in (dependency_edges(after) if new_edges is None else new_edges)
    )
    for path in sorted(old_files.keys() & new_files.keys()):
        x, y = old_files[path].logic_nodes, new_files[path].logic_nodes
        if y >= 600 and y - x >= 300 and y >= 1.5 * x:
            yield Finding("module_growth", f"module logic nodes: {path}: {x} -> {y}", path)
        x, y = old_counts[path], new_counts[path]
        if not excluded and y >= 6 and y - x >= 4 and y >= 1.5 * x:
            yield Finding(
                "dependency_growth", f"internal outgoing dependencies: {path}: {x} -> {y}", path
            )
