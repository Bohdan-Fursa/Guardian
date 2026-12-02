"""Conservative argument binding for direct, undecorated module functions."""

import ast
import inspect
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class InvalidCall:
    name: str
    positional: int
    keywords: tuple[str, ...]
    line: int


def invalid_calls(tree: ast.Module) -> tuple[InvalidCall, ...]:
    # Only module-level expression calls: no lexical scope or control-flow guesses.
    bindings = Counter(
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))
    )
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bindings[node.name] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bindings[alias.asname or alias.name.split(".")[0]] += 1
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            bindings[node.name] += 1
    if any(
        isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names)
        for node in ast.walk(tree)
    ):
        return ()
    signatures = {}
    findings = []
    for stmt in tree.body:
        if (
            isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))
            and bindings[stmt.name] == 1
            and not stmt.decorator_list
        ):
            signatures[stmt.name] = signature(stmt.args)
        if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
            continue
        call = stmt.value
        if not isinstance(call.func, ast.Name) or call.func.id not in signatures:
            continue
        if any(isinstance(arg, ast.Starred) for arg in call.args) or any(
            kw.arg is None for kw in call.keywords
        ):
            continue
        keywords = tuple(sorted(kw.arg for kw in call.keywords if kw.arg is not None))
        try:
            signatures[call.func.id].bind(*([None] * len(call.args)), **dict.fromkeys(keywords))
        except TypeError:
            findings.append(InvalidCall(call.func.id, len(call.args), keywords, call.lineno))
    return tuple(findings)


def signature(args: ast.arguments) -> inspect.Signature:
    p = inspect.Parameter
    positional = args.posonlyargs + args.args
    required = len(positional) - len(args.defaults)
    params = [
        p(
            arg.arg,
            p.POSITIONAL_ONLY if i < len(args.posonlyargs) else p.POSITIONAL_OR_KEYWORD,
            default=p.empty if i < required else None,
        )
        for i, arg in enumerate(positional)
    ]
    if args.vararg:
        params.append(p(args.vararg.arg, p.VAR_POSITIONAL))
    params.extend(
        p(arg.arg, p.KEYWORD_ONLY, default=p.empty if default is None else None)
        for arg, default in zip(args.kwonlyargs, args.kw_defaults)
    )
    if args.kwarg:
        params.append(p(args.kwarg.arg, p.VAR_KEYWORD))
    return inspect.Signature(params)
