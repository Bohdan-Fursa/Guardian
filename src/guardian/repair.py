"""Opt-in restoration of narrowly matched guards from a Git baseline."""

import ast
import difflib
import itertools
import subprocess
from collections import Counter
from pathlib import Path

from guardian.engine import detect
from guardian.policy import load_rules
from guardian.snapshot import (
    repository_root,
    snapshot_revision,
    snapshot_sources,
    snapshot_worktree,
)


def _key(node):
    return ast.dump(node, include_attributes=False)


def _functions(tree):
    groups = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            groups.setdefault((node.name,), []).append(node)
        elif isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    groups.setdefault((node.name, method.name), []).append(method)
    return groups


def _guard(node, parameters):
    if isinstance(node, ast.Assert):
        test = node.test
        if node.msg is not None and not isinstance(node.msg, ast.Constant):
            return False
    elif isinstance(node, ast.If) and not node.orelse and len(node.body) == 1:
        statement = node.body[0]
        if not isinstance(statement, ast.Raise) or statement.cause is not None:
            return False
        exc = statement.exc
        if not (
            isinstance(exc, ast.Call)
            and isinstance(exc.func, ast.Name)
            and exc.func.id in {"ValueError", "TypeError"}
            and not exc.keywords
            and all(isinstance(arg, ast.Constant) for arg in exc.args)
        ):
            return False
        test = node.test
    else:
        return False
    allowed = (
        ast.Name,
        ast.Load,
        ast.Constant,
        ast.Compare,
        ast.cmpop,
        ast.BoolOp,
        ast.boolop,
        ast.UnaryOp,
        ast.Not,
        ast.USub,
        ast.UAdd,
    )
    return all(
        isinstance(part, allowed) and (not isinstance(part, ast.Name) or part.id in parameters)
        for part in ast.walk(test)
    )


def _body(node):
    body = node.body
    if ast.get_docstring(node, clean=False) is not None:
        return body[1:]
    return body


def restore_guards(before: str, after: str) -> str:
    """Restore deleted guards at uniquely matched statement boundaries."""
    old_tree, new_tree = ast.parse(before), ast.parse(after)
    old, new = _functions(old_tree), _functions(new_tree)
    old_lines, new_lines = before.splitlines(keepends=True), after.splitlines(keepends=True)
    edits = []
    for name in old.keys() & new.keys():
        if len(old[name]) != 1 or len(new[name]) != 1:
            continue
        a, b = old[name][0], new[name][0]
        if type(a) is not type(b) or a.decorator_list or b.decorator_list:
            continue
        if _key(a.args) != _key(b.args) or a.col_offset != b.col_offset:
            continue
        if ast.get_docstring(a, clean=False) != ast.get_docstring(b, clean=False):
            continue
        params = {arg.arg for arg in (*a.args.posonlyargs, *a.args.args, *a.args.kwonlyargs)}
        left, right = _body(a), _body(b)
        existing = {_key(part) for part in ast.walk(b)}

        def match_key(stmt):
            if isinstance(stmt, ast.If) and not _guard(
                stmt, {part.id for part in ast.walk(stmt) if isinstance(part, ast.Name)}
            ):
                return ("if", _key(stmt.test))
            return ("exact", _key(stmt))

        def assigned(target):
            if isinstance(target, ast.Name):
                return {target.id}
            if isinstance(target, (ast.Tuple, ast.List)):
                return set().union(*(assigned(item) for item in target.elts))
            return set()

        def align(left, right, known, parent_line, existing=existing):
            # Only deletion-only gaps between unique, ordered anchors.
            if not right:
                return
            lk = [match_key(stmt) for stmt in left]
            rk = [match_key(stmt) for stmt in right]
            i = j = 0
            known = set(known)
            while i < len(left) and j < len(right):
                start = i
                while i < len(left) and lk[i] != rk[j] and _guard(left[i], known):
                    i += 1
                if i == len(left) or lk[i] != rk[j]:
                    return
                old_stmt, new_stmt = left[i], right[j]
                if lk.count(lk[i]) != 1 or rk.count(rk[j]) != 1:
                    return
                if old_stmt.col_offset != new_stmt.col_offset:
                    return
                if i > start:
                    gap = left[start:i]
                    if any(_key(stmt) in existing for stmt in gap):
                        return
                    if new_stmt.lineno <= parent_line or gap[-1].end_lineno >= old_stmt.lineno:
                        return
                    if any(x.end_lineno >= y.lineno for x, y in itertools.pairwise(gap)):
                        return
                    if j and right[j - 1].end_lineno >= new_stmt.lineno:
                        return
                    chunk = old_lines[gap[0].lineno - 1 : gap[-1].end_lineno]
                    if (
                        any("\t" in line for line in chunk)
                        or "\t" in new_lines[new_stmt.lineno - 1]
                    ):
                        return
                    edits.append((new_stmt.lineno - 1, chunk))
                if (
                    isinstance(old_stmt, ast.If)
                    and isinstance(new_stmt, ast.If)
                    and _key(old_stmt.test) == _key(new_stmt.test)
                ):
                    align(old_stmt.body, new_stmt.body, known, new_stmt.lineno)
                    align(old_stmt.orelse, new_stmt.orelse, known, new_stmt.lineno)
                if isinstance(old_stmt, ast.Assign) and _key(old_stmt) == _key(new_stmt):
                    for target in old_stmt.targets:
                        known.update(assigned(target))
                # Do not infer bindings across arbitrary control flow or deletion.
                if isinstance(
                    old_stmt,
                    (
                        ast.Delete,
                        ast.For,
                        ast.While,
                        ast.Try,
                        ast.With,
                        ast.Match,
                        ast.AsyncFor,
                        ast.AsyncWith,
                    ),
                ):
                    return
                if isinstance(old_stmt, ast.If) and not _guard(old_stmt, known):
                    # Branches can rebind or delete locals; no later inference.
                    return
                i += 1
                j += 1

        align(left, right, params, b.lineno)
    for index, chunk in sorted(edits, reverse=True):
        new_lines[index:index] = chunk
    result = "".join(new_lines)
    compile(result, "<repair>", "exec")
    return result


def repair(repo: Path, base: str, apply: bool) -> int:
    root = repository_root(repo)
    before, after = snapshot_revision(root, base), snapshot_worktree(root)
    if before.issues or after.issues:
        raise ValueError("Repair refused: incomplete parse coverage")
    old = {file.path: file.source for file in before.files}
    sources = {file.path: file.source for file in after.files if file.source is not None}
    patches = []
    for path, current in sources.copy().items():
        prior = old.get(path)
        target = root / path
        if prior is None or prior == current or target.is_symlink():
            continue
        if not target.resolve().is_relative_to(root.resolve()) or "\n" in path or "\t" in path:
            continue
        if target.read_bytes() != current.encode("utf-8") or not current.endswith("\n"):
            continue
        updated = restore_guards(prior, current)
        if updated == current:
            continue
        sources[path] = updated
        patches.extend(
            difflib.unified_diff(
                current.splitlines(True),
                updated.splitlines(True),
                fromfile=f"a/{path}",
                tofile=f"b/{path}",
            )
        )
    if not patches:
        print("No supported repair candidates")
        return 0
    rules = load_rules(root)
    original = detect(before, after, rules)
    repaired = detect(before, snapshot_sources(sources), rules)

    # Reject increases in structural finding counts by category.
    def counts(findings):
        return Counter(f.code for f in findings if f.severity != "INFO")

    if counts(repaired) - counts(original):
        raise ValueError("Repair refused: new structural findings")
    patch = "".join(patches)
    print(patch, end="")
    if apply:
        subprocess.run(
            ["git", "-C", str(root), "apply", "--check", "-"],
            input=patch.encode(),
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(root), "apply", "-"],
            input=patch.encode(),
            check=True,
            capture_output=True,
        )
        print("Applied structural repair; semantic equivalence not established")
    else:
        print("Preview only; use --apply to accept the candidate")
    return 0
