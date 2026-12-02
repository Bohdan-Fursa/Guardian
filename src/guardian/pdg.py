"""Conservative statement dependency sketch, not a semantic equivalence checker."""

import ast
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Operation:
    line: int
    key: str
    reads: frozenset[str]
    writes: frozenset[str]
    controls: tuple[int, ...]


class Operations(list):
    def __init__(self):
        super().__init__()
        self.successors = defaultdict(set)
        self.opaque = []
        self.weak_writes = set()
        self.branch_paths = []


def operations(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Operations:
    result = Operations()
    indices = {}

    def visit(body, controls=(), branch_path=()):
        for stmt in body:
            # Nested scopes and unsupported compound statements are opaque.
            fields = ('body', 'orelse') if isinstance(
                stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)
            ) else ()
            header = ast.Module(
                body=[stmt], type_ignores=[]
            )
            if fields:
                header = type(stmt)(**{
                    field: [] if field in fields else value
                    for field, value in ast.iter_fields(stmt)
                })
            def names_in(node):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                                     ast.Lambda)):
                    return
                if isinstance(node, ast.Name):
                    yield node
                for child in ast.iter_child_nodes(node):
                    yield from names_in(child)

            names = list(names_in(header))
            index = len(result)
            indices[id(stmt)] = index
            result.branch_paths.append(branch_path)
            if not isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                result.weak_writes.add(index)
            result.append(Operation(
                stmt.lineno, ast.dump(header, include_attributes=False),
                frozenset(n.id for n in names if isinstance(n.ctx, ast.Load)),
                frozenset(n.id for n in names if isinstance(n.ctx, ast.Store)),
                controls,
            ))
            for field in fields:
                visit(getattr(stmt, field), (*controls, index), (*branch_path, (index, field)))

    visit(function.body)

    def connect(i, target):
        if target is not None:
            result.successors[i].add(target)

    def block(body, following, loop=None):
        for stmt in reversed(body):
            i = indices[id(stmt)]
            if isinstance(stmt, ast.If):
                connect(i, block(stmt.body, following, loop))
                connect(i, block(stmt.orelse, following, loop))
            elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                connect(i, block(stmt.body, i, (following, i)))
                connect(i, block(stmt.orelse, following, loop))
            elif isinstance(stmt, ast.Break):
                connect(i, loop[0] if loop else None)
            elif isinstance(stmt, ast.Continue):
                connect(i, loop[1] if loop else None)
            elif isinstance(stmt, (ast.Return, ast.Raise)):
                pass
            else:
                if isinstance(stmt, (ast.Try, ast.TryStar, ast.With, ast.AsyncWith,
                                     ast.Match, ast.FunctionDef, ast.AsyncFunctionDef,
                                     ast.ClassDef)):
                    result.opaque.append(stmt.lineno)
                connect(i, following)
            following = i
        return following

    block(function.body, None)
    return result


def dependencies(nodes: Operations) -> set[tuple[int, int, str]]:
    """May-reaching definitions over supported structured control flow."""
    # The operation keys retain AST headers, but not branch membership.
    # Use the CFG captured during extraction instead of guessing from names.
    successors = nodes.successors
    incoming = [set() for _ in nodes]
    reachable = {0} if nodes else set()
    pending = list(reachable)
    while pending:
        i = pending.pop()
        node = nodes[i]
        outgoing = {(name, j) for name, j in incoming[i] if name not in node.writes or i in nodes.weak_writes}
        outgoing.update((name, i) for name in node.writes)
        for j in successors[i]:
            merged = incoming[j] | outgoing
            if j not in reachable or merged != incoming[j]:
                reachable.add(j)
                incoming[j] = merged
                pending.append(j)
    edges = set()
    for i in reachable:
        node = nodes[i]
        edges.update((parent, i, 'control') for parent in node.controls)
        edges.update((j, i, name) for name, j in incoming[i] if name in node.reads)
    return edges


def groups(missing, edges):
    neighbors = defaultdict(set)
    for a, b, _ in edges:
        if a in missing and b in missing:
            neighbors[a].add(b)
            neighbors[b].add(a)
    remaining = set(missing)
    while remaining:
        pending = [min(remaining)]
        component = set()
        while pending:
            i = pending.pop()
            if i in remaining:
                remaining.remove(i)
                component.add(i)
                pending.extend(neighbors[i] & remaining)
        yield sorted(component)


def report(before: Path, after: Path, function: str) -> None:
    def load(path):
        matches = [n for n in ast.parse(path.read_text()).body if isinstance(
            n, (ast.FunctionDef, ast.AsyncFunctionDef)
        ) and n.name == function]
        if len(matches) != 1:
            raise ValueError(f'Expected one top-level function {function} in {path}')
        return operations(matches[0])

    old, new = load(before), load(after)
    old_keys, new_keys = defaultdict(list), defaultdict(list)
    for nodes, keys in ((old, old_keys), (new, new_keys)):
        for i, node in enumerate(nodes):
            keys[node.key].append(i)
    matched = {ids[0]: new_keys[key][0] for key, ids in old_keys.items()
               if len(ids) == len(new_keys.get(key, ())) == 1}
    missing = {i for i, node in enumerate(old) if node.key not in new_keys}
    edges = dependencies(old)
    print(f'{function}: {len(old)} -> {len(new)} operations; '
          f'{len(matched)} unique exact matches; {len(missing)} unmatched old operations')
    print('Unmatched means absent or rewritten, not proven deleted.')
    for component in groups(missing, edges):
        print(f"  Candidate group: {[old[i].line for i in component]}")
    for i in sorted(missing):
        node = old[i]
        links = sorted({f'{old[j].line}:{kind}' for a, j, kind in edges
                        if a == i and j in matched})
        parents = sorted({old[j].line for j in node.controls})
        print(f'  L{node.line}: reads={sorted(node.reads)} writes={sorted(node.writes)} '
              f'controls={parents} -> matched consumers={links}')
    print(f'Opaque statements (old/new): {old.opaque}/{new.opaque}')
    print('Approximate CFG and may-reaching definitions; no alias, exception-flow, '
          'scope or semantic proof. Groups are diagnostic only.')
