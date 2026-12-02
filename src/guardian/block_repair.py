"""Preview a baseline control-region transplant; never apply automatically."""

import ast
import difflib
from pathlib import Path

from guardian.pdg import dependencies, groups, operations


def key(node):
    return ast.dump(node, include_attributes=False)


def candidate(before: str, after: str, function: str) -> str:
    old_tree, new_tree = ast.parse(before), ast.parse(after)

    def find(tree):
        matches = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.name == function]
        if len(matches) != 1:
            raise ValueError('Expected one top-level function')
        return matches[0]

    a, b = find(old_tree), find(new_tree)
    if type(a) is not type(b) or key(a.args) != key(b.args) or a.decorator_list or b.decorator_list:
        raise ValueError('Unsupported function boundary')
    old, new = operations(a), operations(b)
    keys = {n.key for n in new}
    missing = {i for i, n in enumerate(old) if n.key not in keys}
    components = list(groups(missing, dependencies(old)))
    # Restrict to a changed suffix bounded by a shared prefix and terminal return.
    if not isinstance(a.body[-1], ast.Return) or key(a.body[-1]) != key(b.body[-1]):
        raise ValueError('No shared terminal return')
    boundaries = [(i, j) for i, x in enumerate(a.body[:-2])
                  for j, y in enumerate(b.body[:-2]) if key(x) == key(y)
                  and sum(key(t) == key(x) for t in a.body) == 1
                  and sum(key(t) == key(y) for t in b.body) == 1]
    if not boundaries:
        raise ValueError('No supported region boundary')
    # A shared initialization inside the changed region is not a safe anchor.
    dependent = [old[k].line for c in components if len(c) > 1 for k in c]
    if not dependent:
        raise ValueError("No dependent unmatched group")
    first_missing = min(dependent)
    eligible = [(x, y) for x, y in boundaries if a.body[x].end_lineno < first_missing]
    if not eligible:
        raise ValueError("No boundary before dependent changes")
    i, j = max(eligible)
    start = j + 1
    left, right = a.body[i+1:-1], b.body[start:-1]
    lo, hi = left[0].lineno, left[-1].end_lineno
    if not any(isinstance(n, (ast.For, ast.While, ast.AsyncFor)) for n in left):
        raise ValueError('No baseline loop region')
    if not any(len(c) > 1 and all(lo <= old[i].line <= hi for i in c) for c in components):
        raise ValueError('No dependent unmatched group inside region')
    if any(isinstance(n, (ast.Global, ast.Nonlocal, ast.Try, ast.TryStar, ast.With,
                          ast.AsyncWith, ast.Match, ast.FunctionDef, ast.AsyncFunctionDef,
                          ast.ClassDef)) for stmt in left for n in ast.walk(stmt)):
        raise ValueError('Opaque baseline region')
    if left[0].col_offset != right[0].col_offset or right[0].lineno <= b.body[start-1].end_lineno:
        raise ValueError('Unsafe source boundary')
    lines = after.splitlines(keepends=True)
    lines[right[0].lineno-1:right[-1].end_lineno] = before.splitlines(keepends=True)[lo-1:hi]
    result = ''.join(lines)
    # Restore simple baseline imports needed by the transplanted region. Refuse
    # conflicting bindings; leave newly introduced imports untouched.
    reads = {n.id for stmt in left for n in ast.walk(stmt) if isinstance(n, ast.Name)
             and isinstance(n.ctx, ast.Load)}
    current_names = {n.id for n in ast.walk(new_tree) if isinstance(n, ast.Name)
                     and isinstance(n.ctx, ast.Store)}
    imports = {alias.asname or alias.name.split('.')[0]: key(stmt)
               for stmt in new_tree.body if isinstance(stmt, (ast.Import, ast.ImportFrom))
               for alias in stmt.names}
    additions = []
    for stmt in old_tree.body:
        if not isinstance(stmt, ast.Import) or len(stmt.names) != 1:
            continue
        alias = stmt.names[0]
        name = alias.asname or alias.name.split('.')[0]
        if name not in reads:
            continue
        if name in imports:
            if imports[name] != key(stmt):
                raise ValueError('Conflicting import')
        elif name in current_names:
            raise ValueError('Conflicting name binding')
        else:
            additions.append(ast.unparse(stmt) + '\n')
    if additions:
        # Insert after module docstring and future imports, before normal imports.
        pos = 0
        for i, stmt in enumerate(new_tree.body):
            if (i == 0 and isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)) or (
                        isinstance(stmt, ast.ImportFrom) and stmt.module == '__future__'):
                pos = stmt.end_lineno
            else:
                break
        lines = result.splitlines(keepends=True)
        lines[pos:pos] = additions
        result = ''.join(lines)
    compile(result, '<block-candidate>', 'exec')
    return result


def preview(before: Path, after: Path, function: str) -> None:
    original = after.read_text()
    updated = candidate(before.read_text(), original, function)
    print('Preview only: baseline region transplant; semantic equivalence not established.')
    print(''.join(difflib.unified_diff(original.splitlines(True), updated.splitlines(True),
                                      fromfile=str(after), tofile=str(after))), end='')
