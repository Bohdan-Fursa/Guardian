"""Conservative AST evidence of implementation loss."""

import ast
from collections import Counter

from guardian.control_flow import changes as flow_changes
from guardian.control_flow import profile as flow_profile
from guardian.model import ImplementationProfile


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


def profile(node):
    pending = list(_body(node.body))
    calls = Counter()
    guards = branches = suppressed = 0
    while pending:
        item = pending.pop()
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(item, ast.Call):
            calls[ast.unparse(item.func)] += 1
        if isinstance(item, (ast.Assert, ast.Raise)):
            guards += 1
        if isinstance(item, (ast.If, ast.IfExp, ast.Match, ast.For, ast.AsyncFor, ast.While)):
            branches += 1
        if isinstance(item, ast.ExceptHandler) and _stub(item.body):
            suppressed += 1
        pending.extend(ast.iter_child_nodes(item))
    return ImplementationProfile(
        _stub(node.body), guards, branches, suppressed, tuple(sorted(calls.items())), flow_profile(node)
    )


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
    for key in sorted(old.keys() & new.keys()):
        if len(old[key]) != 1 or len(new[key]) != 1:
            continue
        prior, current = old[key][0], new[key][0]
        if prior.structural_hash == current.structural_hash:
            continue
        a, b = prior.implementation, current.implementation
        location = f"{current.path}:{current.line}::{current.qualified_name}"
        if not a.stub and b.stub:
            yield "implementation_stub", "RISK", f"implementation replaced by stub: {location}"
            continue
        for code, lost, label in (
            ("validation_removed", a.guards - b.guards, "assert/raise statements decreased"),
            ("branch_removed", a.branches - b.branches, "control-flow constructs decreased"),
            (
                "exception_suppressed",
                b.suppressed - a.suppressed,
                "empty exception handlers increased",
            ),
        ):
            if lost > 0:
                yield code, "RISK", f"{label} ({lost}): {location}"
        bypasses, restricted = flow_changes(a.flow, b.flow)
        if bypasses:
            yield "control_bypass", "RISK", f"new exit may bypass existing operations ({bypasses}): {location}"
        if restricted:
            yield "control_restricted", "RISK", f"existing operations under changed controls ({restricted}): {location}"
        removed = Counter(dict(a.calls)) - Counter(dict(b.calls))
        if removed:
            details = ", ".join(f"{name} ({count})" for name, count in sorted(removed.items()))
            yield "call_removed", "RISK", f"call expressions decreased: {location}: {details}"
