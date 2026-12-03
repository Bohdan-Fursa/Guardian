"""Conservative AST evidence of implementation loss."""

import ast
from collections import Counter
from hashlib import sha256

from guardian.control_flow import changes as flow_changes
from guardian.control_flow import profile as flow_profile
from guardian.model import Finding, ImplementationProfile
from guardian.symbols import imported_names


def _body(statements):
    if statements and isinstance(statements[0], ast.Expr):
        value = statements[0].value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return statements[1:]
    return statements


def _stub(statements):
    body = _body(statements)
    return not body or all(
        isinstance(stmt, ast.Pass)
        or isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and stmt.value.value is Ellipsis
        or isinstance(stmt, ast.Return)
        and (
            stmt.value is None or isinstance(stmt.value, ast.Constant) and stmt.value.value is None
        )
        for stmt in body
    )


def constant_truth(test):
    """True or False when an expression's truth is fixed by literals alone, otherwise None."""
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        value = constant_truth(test.operand)
        return None if value is None else not value
    if isinstance(test, ast.BoolOp):
        values = [constant_truth(value) for value in test.values]
        decisive, neutral = (False, True) if isinstance(test.op, ast.And) else (True, False)
        if decisive in values:
            return decisive
        return neutral if all(value is neutral for value in values) else None
    return None


def _digest(node):
    return sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()[:16]


def profile(node):
    calls = Counter()
    guards, branches = [], []
    suppressed = 0

    def visit(item, live):
        nonlocal suppressed
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(item, (ast.If, ast.IfExp, ast.Match, ast.For, ast.AsyncFor, ast.While)):
            branches.append(_digest(item))
        if isinstance(item, ast.ExceptHandler) and _stub(item.body):
            suppressed += 1
        # Code that can never run guards nothing and calls nothing.
        if live and isinstance(item, ast.Raise) or (
            live and isinstance(item, ast.Assert) and constant_truth(item.test) is not True
        ):
            guards.append(_digest(item))
        if isinstance(item, (ast.If, ast.While)):
            truth = constant_truth(item.test)
            visit(item.test, live)
            for child in item.body:
                visit(child, live and truth is not False)
            for child in item.orelse:
                visit(child, live and truth is not True)
            return
        if live and isinstance(item, ast.Call):
            calls[ast.unparse(item.func)] += 1
        for child in ast.iter_child_nodes(item):
            # A raised exception's constructor is part of the guard, not a separate operation.
            if isinstance(item, ast.Raise) and child is item.exc and isinstance(child, ast.Call):
                for part in (*child.args, *child.keywords):
                    visit(part, live)
                continue
            visit(child, live)

    for statement in _body(node.body):
        visit(statement, True)
    return ImplementationProfile(
        _stub(node.body), tuple(sorted(guards)), tuple(sorted(branches)), suppressed,
        tuple(sorted(calls.items())), flow_profile(node),
    )


def _callees(snapshot):
    """Resolve call names to implementation profiles of directly called repository functions."""
    profiles = Counter((e.path, e.qualified_name) for e in snapshot.entities)
    by_key = {(e.path, e.qualified_name): e.implementation for e in snapshot.entities
              if e.implementation is not None and profiles[e.path, e.qualified_name] == 1}
    imported = imported_names(snapshot)

    def resolve(entity, call):
        name = call.replace("()", "")  # Service().run -> Service.run
        head, _, rest = name.partition(".")
        if head in ("self", "cls") and "." in entity.qualified_name:
            target = (entity.path, f"{entity.qualified_name.rpartition('.')[0]}.{rest}")
        elif (entity.path, head) in imported:
            path, symbol = imported[entity.path, head]
            target = (path, f"{symbol}.{rest}" if rest else symbol)
        else:
            target = (entity.path, name)
        if target == (entity.path, entity.qualified_name):
            return None
        return by_key.get(target)

    def callees(entity):
        return [found for call, _ in entity.implementation.calls
                if (found := resolve(entity, call)) is not None]

    return callees


def _lost(before, after, callees, field):
    """Drop in count of guards or branches, minus those relocated verbatim into a callee.

    Loss is measured by count because any edit inside a construct changes its digest.
    """
    old, new = Counter(getattr(before, field)), Counter(getattr(after, field))
    relocated = (old - new) & Counter(d for c in callees for d in getattr(c, field))
    return old.total() - new.total() - relocated.total()


def regressions(before, after, excluded, protected_tests):
    def index(snapshot):
        groups = {}
        for entity in snapshot.entities:
            if (
                entity.path not in excluded
                and entity.implementation is not None
                and (entity.path, entity.qualified_name) not in protected_tests
            ):
                groups.setdefault((entity.path, entity.qualified_name, entity.kind), []).append(
                    entity
                )
        return groups

    old, new = index(before), index(after)
    callees = _callees(after)
    for key in sorted(old.keys() & new.keys()):
        if len(old[key]) != 1 or len(new[key]) != 1:
            continue
        prior, current = old[key][0], new[key][0]
        if prior.structural_hash == current.structural_hash:
            continue
        a, b = prior.implementation, current.implementation
        location = f"{current.path}:{current.line}::{current.qualified_name}"
        where = (current.path, current.qualified_name)
        if not a.stub and b.stub:
            yield Finding("implementation_stub", f"implementation replaced by stub: {location}", *where)
            continue
        moved = callees(current)
        for code, lost, label in (
            ("validation_removed", _lost(a, b, moved, "guards"), "assert/raise statements decreased"),
            ("branch_removed", _lost(a, b, moved, "branches"), "control-flow constructs decreased"),
            (
                "exception_suppressed",
                b.suppressed - a.suppressed,
                "empty exception handlers increased",
            ),
        ):
            if lost > 0:
                yield Finding(code, f"{label} ({lost}): {location}", *where)
        bypasses, restricted = flow_changes(a.flow, b.flow)
        if bypasses:
            yield Finding("control_bypass", f"new exit may bypass existing operations ({bypasses}): {location}", *where)
        if restricted:
            yield Finding("control_restricted", f"existing operations under changed controls ({restricted}): {location}", *where)
        removed = Counter(dict(a.calls)) - Counter(dict(b.calls))
        for callee in moved:
            removed -= Counter(dict(callee.calls))
        if removed:
            details = ", ".join(f"{name} ({count})" for name, count in sorted(removed.items()))
            yield Finding("call_removed", f"call expressions decreased: {location}: {details}", *where)
