"""Opt-in restoration of narrowly matched guards from a Git baseline."""

import ast
import difflib
import itertools
import subprocess
from collections import Counter
from pathlib import Path

from guardian.block_repair import candidate as block_candidate
from guardian.engine import detect
from guardian.policy import POLICY, parse_policy
from guardian.repair_verify import verify
from guardian.snapshot import (
    repository_root,
    revision_text,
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


def restore_assignments(before: str, after: str) -> str:
    """Restore a deleted pure assignment required by an unchanged next statement.

    Restrict inference to straight-line function prefixes and names never
    bound elsewhere in the new function. No calls or attribute access.
    """
    old = _functions(ast.parse(before))
    new = _functions(ast.parse(after))
    lines = after.splitlines(keepends=True)
    original = before.splitlines(keepends=True)
    edits = []
    for name in sorted(old.keys() & new.keys()):
        if len(old[name]) != 1 or len(new[name]) != 1:
            continue
        a, b = old[name][0], new[name][0]
        if type(a) is not type(b) or a.decorator_list or b.decorator_list:
            continue
        if _key(a.args) != _key(b.args) or a.col_offset != b.col_offset:
            continue
        if ast.get_docstring(a, clean=False) != ast.get_docstring(b, clean=False):
            continue
        # Exclude scopes with dynamic binding, closures or explicit scope changes.
        if any(isinstance(n, (ast.Global, ast.Nonlocal, ast.NamedExpr, ast.Lambda,
                              ast.Import, ast.ImportFrom, ast.FunctionDef,
                              ast.AsyncFunctionDef, ast.ClassDef))
               for n in ast.walk(b) if n is not b):
            continue
        known = {arg.arg for arg in (*b.args.posonlyargs, *b.args.args, *b.args.kwonlyargs)}
        bound = known | {n.id for n in ast.walk(b) if isinstance(n, ast.Name)
                         and isinstance(n.ctx, (ast.Store, ast.Del))}
        bound |= {n.name for n in ast.walk(b) if isinstance(n, ast.ExceptHandler) and n.name}
        bound |= {n.name for n in ast.walk(b) if isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name}
        bound |= {n.rest for n in ast.walk(b) if isinstance(n, ast.MatchMapping) and n.rest}
        if b.args.vararg:
            bound.add(b.args.vararg.arg)
        if b.args.kwarg:
            bound.add(b.args.kwarg.arg)
        left, right = _body(a), _body(b)
        i = j = 0
        while i < len(left) and j < len(right):
            x, y = left[i], right[j]
            if _key(x) == _key(y):
                if isinstance(x, ast.Assign) and all(isinstance(t, ast.Name) for t in x.targets):
                    known.update(t.id for t in x.targets)
                elif not _guard(x, known):
                    break
                i += 1
                j += 1
                continue
            if not isinstance(x, ast.Assign) or len(x.targets) != 1:
                break
            target = x.targets[0]
            if not isinstance(target, ast.Name) or target.id in bound:
                break
            allowed = (ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.operator,
                       ast.UnaryOp, ast.unaryop)
            if not all(isinstance(n, allowed) and
                       (not isinstance(n, ast.Name) or n.id in known)
                       for n in ast.walk(x.value)):
                break
            if i + 1 >= len(left) or _key(left[i + 1]) != _key(y):
                break
            # Only direct RHS/return reads, not deferred or conditional reads.
            expr = y.value if isinstance(y, (ast.Assign, ast.Return)) else None
            if expr is None or not all(isinstance(n, allowed) for n in ast.walk(expr)):
                break
            if not any(isinstance(n, ast.Name) and n.id == target.id for n in ast.walk(expr)):
                break
            if sum(_key(t) == _key(y) for t in left) != 1 or sum(_key(t) == _key(y) for t in right) != 1:
                break
            if x.col_offset != y.col_offset or y.lineno <= b.lineno:
                break
            if x.end_lineno >= left[i + 1].lineno or (j and right[j - 1].end_lineno >= y.lineno):
                break
            chunk = original[x.lineno - 1:x.end_lineno]
            if any("\t" in line for line in chunk) or "\t" in lines[y.lineno - 1]:
                break
            edits.append((y.lineno - 1, chunk))
            known.add(target.id)
            bound.add(target.id)
            i += 1
    for index, chunk in sorted(edits, reverse=True):
        lines[index:index] = chunk
    result = "".join(lines)
    compile(result, "<repair>", "exec")
    return result


def _block_candidates(prior: str, current: str):
    old = _functions(ast.parse(prior))
    new = _functions(ast.parse(current))
    for name in sorted(old.keys() & new.keys()):
        if len(name) != 1 or len(old[name]) != 1 or len(new[name]) != 1:
            continue
        if _key(old[name][0]) == _key(new[name][0]):
            continue
        try:
            updated = block_candidate(prior, current, name[0])
        except (ValueError, SyntaxError, IndexError):
            continue
        if updated != current:
            yield name[0], updated


def repair(repo: Path, base: str, apply: bool, *, auto: bool = False,
           verifier: str | None = None, timeout: int = 60) -> int:
    if verifier and not auto:
        raise ValueError("--verify requires --auto")
    root = repository_root(repo)
    before, after = snapshot_revision(root, base), snapshot_worktree(root)
    if before.issues or after.issues:
        raise ValueError("Repair refused: incomplete parse coverage")
    old = {file.path: file.source for file in before.files}
    sources = {file.path: file.source for file in after.files if file.source is not None}
    initial = dict(sources)
    patches = []
    eligible = {}
    for path, current in sorted(sources.items()):
        prior = old.get(path)
        target = root / path
        if prior is None or prior == current or target.is_symlink():
            continue
        if not target.resolve().is_relative_to(root.resolve()) or "\n" in path or "\t" in path:
            continue
        if target.read_bytes() != current.encode("utf-8") or not current.endswith("\n"):
            continue
        updated = restore_assignments(prior, restore_guards(prior, current))
        eligible[path] = prior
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
    rules = parse_policy(revision_text(root, base, POLICY)).forbid
    original = detect(before, after, rules)
    repaired = detect(before, snapshot_sources(sources), rules)

    # Reject increases in structural finding counts by category.
    def counts(findings):
        return Counter(f.code for f in findings)

    if counts(repaired) - counts(original):
        raise ValueError("Repair refused: new structural findings")
    block_count = 0
    if verifier:
        status = verify(root, initial, verifier, timeout)
        if status != 1:
            print("Verification refused: original must fail with exit code 1")
            return 0
        if patches and verify(root, sources, verifier, timeout) != 0:
            print("Local repair not verified; considering block candidates")
            sources = dict(initial)
            patches = []
            repaired = original
        accepted = []
    if auto:
        for path, prior in eligible.items():
            current = sources[path]
            for name, updated in _block_candidates(prior, current):
                trial = dict(sources)
                trial[path] = updated
                findings = detect(before, snapshot_sources(trial), rules)
                if counts(findings) - counts(repaired):
                    continue
                if not counts(repaired) - counts(findings):
                    continue
                if verifier:
                    accepted.append((path, name, updated))
                block_count += 1
                print(f"Manual review required: {path}::{name} (block transplant)")
                print("".join(difflib.unified_diff(
                    current.splitlines(True), updated.splitlines(True),
                    fromfile=f"a/{path}", tofile=f"b/{path}",
                )), end="")
        if verifier and accepted:
            # Combine only independent file candidates; ambiguous alternatives stay manual.
            frequencies = Counter(path for path, _, _ in accepted)
            trial = dict(sources)
            for path, _, updated in accepted:
                if frequencies[path] == 1:
                    trial[path] = updated
            findings = detect(before, snapshot_sources(trial), rules)
            if (trial != sources and not counts(findings) - counts(original)
                    and verify(root, trial, verifier, timeout) == 0):
                sources = trial
                patches = [line for path, current in sorted(initial.items())
                           if sources[path] != current
                           for line in difflib.unified_diff(
                               current.splitlines(True), sources[path].splitlines(True),
                               fromfile=f"a/{path}", tofile=f"b/{path}")]
                print("Combined repair passed explicit regression check")
        if block_count and not verifier:
            print("Block candidates are alternatives against the local-repair result; not applied.")
    if verifier and patches and verify(root, sources, verifier, timeout) != 0:
        print("Repair refused: final regression check failed")
        return 0
    if not patches:
        if not block_count:
            print("No supported repair candidates")
        return 0
    patch = "".join(patches)
    if auto:
        print("Local repair candidates:")
    print(patch, end="")
    if apply:
        if snapshot_worktree(root) != after:
            raise ValueError("Repair refused: worktree changed during verification")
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
