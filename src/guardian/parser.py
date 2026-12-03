import ast
import copy
import hashlib
import io
import tokenize

from guardian.calls import invalid_calls
from guardian.growth import body_metrics, logic_size
from guardian.implementation import constant_truth, profile
from guardian.model import (
    Entity,
    EntityKind,
    FileSnapshot,
    Import,
    ParseIssue,
)


def structural_hash(node: ast.AST) -> str:
    structure = ast.dump(node, include_attributes=False)
    return hashlib.sha256(structure.encode("utf-8")).hexdigest()


def clone_hash(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    # Ignore tiny functions, including wrappers and stubs.
    if sum(1 for stmt in node.body for _ in ast.walk(stmt)) < 20:
        return None
    normalized = copy.deepcopy(node)
    normalized.name = "_"
    # Annotations do not change behavior; a copy that drops them is still a copy.
    normalized.returns = None
    for item in ast.walk(normalized):
        if isinstance(item, ast.arg):
            item.annotation = None
    normalize_bindings(normalized)
    return structural_hash(normalized)


def _parameters(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = node.args
    return [a.arg for a in (*args.posonlyargs, *args.args, args.vararg, *args.kwonlyargs, args.kwarg)
            if a is not None]


def _body(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.stmt]:
    return node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body


def clone_tokens(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...] | None:
    """Pre-order body structure with the names it uses from outside and attribute names; local
    names, literal values and annotations are abstracted, so an edited copy stays comparable."""
    if sum(1 for stmt in node.body for _ in ast.walk(stmt)) < 20:
        return None
    local = set(_parameters(node)) | {
        item.id for stmt in node.body for item in ast.walk(stmt)
        if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store)
    }
    tokens = []
    pending = list(reversed(_body(node)))
    while pending:
        item = pending.pop()
        if isinstance(item, ast.expr_context):
            continue
        if isinstance(item, ast.Name):
            tokens.append("@" if item.id in local else "$" + item.id)
        elif isinstance(item, ast.Attribute):
            tokens.append("." + item.attr)
        else:
            tokens.append(type(item).__name__)
        pending.extend(reversed([
            child for name, value in ast.iter_fields(item)
            if name not in ("annotation", "returns", "type_comment")
            for child in (value if isinstance(value, list) else [value])
            if isinstance(child, ast.AST)
        ]))
    return tuple(tokens)


def forwards(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """The callee, when the whole body passes exactly the function's parameters to it."""
    body = _body(node)
    if node.decorator_list or len(body) != 1 or not isinstance(body[0], (ast.Return, ast.Expr)):
        return None
    call = body[0].value
    if not isinstance(call, ast.Call):
        return None
    params = _parameters(node)
    if params[:1] in (["self"], ["cls"]):
        params = params[1:]
    passed = []
    for arg in call.args:
        value = arg.value if isinstance(arg, ast.Starred) else arg
        passed.append(value.id if isinstance(value, ast.Name) else None)
    for keyword in call.keywords:
        value = keyword.value
        name = value.id if isinstance(value, ast.Name) else None
        passed.append(name if keyword.arg in (None, name) else None)
    callee = _dotted(call)
    root = callee.split(".")[0]
    if not callee or root in (*params, "self", "cls") or None in passed or sorted(passed) != sorted(params):
        return None
    return callee


def module_references(tree: ast.Module):
    """(names used by the module, top-level definition -> module names it refers to)."""
    used, links = set(), []
    for statement in tree.body:
        defined = set()
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(statement.name)
            if statement.decorator_list:  # registered by its decorator
                used.add(statement.name)
        elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            defined.update(t.id for t in targets if isinstance(t, ast.Name))
        names = set()
        for item in ast.walk(statement):
            if isinstance(item, ast.Name) and not isinstance(item.ctx, ast.Store):
                names.add(item.id)
            elif isinstance(item, ast.Attribute):
                used.add(item.attr)
            elif isinstance(item, ast.alias):
                used.add(item.name.split(".")[-1])
            elif isinstance(item, ast.Constant) and str(item.value).isidentifier():
                used.add(item.value)
        used |= names - defined  # a definition referring to itself does not use it
        links.extend((name, frozenset(names - {name})) for name in sorted(defined))
    return frozenset(used), tuple(links)


def normalize_bindings(node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
    # Only normalize flat bodies; other scopes retain exact clone matching.
    unsupported = (
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.ClassDef,
        ast.Lambda,
        ast.ListComp,
        ast.SetComp,
        ast.DictComp,
        ast.GeneratorExp,
        ast.Global,
        ast.Nonlocal,
        ast.Import,
        ast.ImportFrom,
        ast.Match,
        ast.ExceptHandler,
    )
    body = [item for stmt in node.body for item in ast.walk(stmt)]
    if node.decorator_list or any(isinstance(item, unsupported) for item in body):
        return
    args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
    names = {arg.arg: f"@parameter:{i}" for i, arg in enumerate(args)}
    for arg in args:
        arg.arg = names[arg.arg]
    for item in body:
        if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store) and item.id not in names:
            names[item.id] = f"@local:{len(names)}"
    for item in body:
        if isinstance(item, ast.Name) and item.id in names:
            item.id = names[item.id]


class _Complexity(ast.NodeVisitor):
    def __init__(self) -> None:
        self.score = 1

    def generic_visit(self, node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(
            node, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)
        ):
            self.score += 1
        elif isinstance(node, ast.BoolOp):
            self.score += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            self.score += 1 + len(node.ifs)
        elif isinstance(node, ast.Match):
            self.score += len(node.cases)
        super().generic_visit(node)


def function_complexity(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    visitor = _Complexity()
    for statement in node.body:
        visitor.visit(statement)
    return visitor.score


STRONG_ASSERT_METHODS = {"assertIs", "assertIsNone", "assertIn", "assertRaises",
                         "assertRaisesRegex", "assertWarns", "assertWarnsRegex", "assertLogs",
                         "assertRegex"}
SWALLOWED_BY = {"AssertionError", "Exception", "BaseException"}


def _strength(test: ast.expr) -> int:
    """0: can never fail; 1: bounds the value; 2: pins the value (equality or identity)."""
    if constant_truth(test) is True:
        return 0
    if isinstance(test, ast.BoolOp):
        parts = [_strength(value) for value in test.values]
        return max(parts) if isinstance(test.op, ast.And) else min(parts)
    if isinstance(test, ast.Compare) and all(isinstance(op, (ast.Eq, ast.Is)) for op in test.ops):
        return 2
    return 1


def _call_strength(call: ast.Call) -> int | None:
    name = _dotted(call)
    if name in ("pytest.raises", "pytest.warns"):
        return 2
    owner, _, method = name.rpartition(".")
    if owner in ("self", "cls") and method.startswith("assert"):
        exact = "Equal" in method and "Not" not in method or method in STRONG_ASSERT_METHODS
        return 2 if exact else 1
    return None


def _swallows(handler: ast.ExceptHandler) -> bool:
    """A handler that catches assertion failures and does not re-raise them."""
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    catches = handler.type is None or any(
        isinstance(t, ast.Name) and t.id in SWALLOWED_BY for t in types
    )
    return catches and not any(isinstance(n, ast.Raise) for s in handler.body for n in ast.walk(s))


def assertion_counts(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[int, int, int]:
    """Assertions in a test body: (total, vacuous, strong).

    Counts assert statements, unittest assertion methods and pytest.raises/warns. An assertion
    is vacuous when it can never fail, including one whose failure is caught and discarded.
    """
    strengths = []

    def visit(item, swallowed):
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(item, (ast.Try, ast.TryStar)):
            catches = any(_swallows(handler) for handler in item.handlers)
            for child in item.body:
                visit(child, swallowed or catches)
            for child in (*item.handlers, *item.orelse, *item.finalbody):
                visit(child, swallowed)
            return
        strength = (
            _strength(item.test) if isinstance(item, ast.Assert)
            else _call_strength(item) if isinstance(item, ast.Call)
            else None
        )
        if strength is not None:
            strengths.append(0 if swallowed else strength)
        for child in ast.iter_child_nodes(item):
            visit(child, swallowed)

    for statement in node.body:
        visit(statement, False)
    return len(strengths), strengths.count(0), strengths.count(2)


DISABLING_MARKS = {"skip", "skipif", "xfail", "skipUnless", "expectedFailure"}


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    return ast.unparse(node) if isinstance(node, (ast.Name, ast.Attribute)) else ""


def is_disabled(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True when a test is switched off by a marker or an unconditional skip call."""
    if any(_dotted(d).split(".")[-1] in DISABLING_MARKS for d in node.decorator_list):
        return True
    for stmt in node.body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue  # docstring
        if isinstance(stmt, ast.Return):
            return True
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            return _dotted(stmt.value) in ("pytest.skip", "skip", "self.skipTest")
        return False
    return False


class _Collector(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.entities: list[Entity] = []
        self.imports: list[Import] = []
        self.scope: list[tuple[str, EntityKind]] = []

    def qualified_name(self, name: str) -> str:
        return ".".join([part for part, _ in self.scope] + [name])

    def current_scope(self) -> str:
        return ".".join(part for part, _ in self.scope)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        kind = EntityKind.CLASS
        self.entities.append(
            Entity(
                path=self.path,
                qualified_name=self.qualified_name(node.name),
                kind=kind,
                line=node.lineno,
                end_line=node.end_lineno or node.lineno,
                signature="",
                structural_hash=structural_hash(node),
                bases=tuple(ast.unparse(base) for base in node.bases),
            )
        )
        self.scope.append((node.name, kind))
        self.generic_visit(node)
        self.scope.pop()

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        kind = (
            EntityKind.METHOD
            if self.scope and self.scope[-1][1] == EntityKind.CLASS
            else EntityKind.FUNCTION
        )

        signature = f"({ast.unparse(node.args)})"
        if node.returns is not None:
            signature += f" -> {ast.unparse(node.returns)}"

        assertions, trivial, strong = assertion_counts(node)
        body_nodes, nesting_depth, logic_nodes = body_metrics(node)
        self.entities.append(
            Entity(
                path=self.path,
                qualified_name=self.qualified_name(node.name),
                kind=kind,
                line=node.lineno,
                end_line=node.end_lineno or node.lineno,
                signature=signature,
                structural_hash=structural_hash(node),
                is_async=isinstance(node, ast.AsyncFunctionDef),
                clone_hash=clone_hash(node),
                clone_tokens=clone_tokens(node),
                forwards=forwards(node),
                complexity=function_complexity(node),
                implementation=profile(node),
                body_nodes=body_nodes,
                logic_nodes=logic_nodes,
                nesting_depth=nesting_depth,
                assertion_count=assertions,
                trivial_assertion_count=trivial,
                strong_assertion_count=strong,
                disabled=is_disabled(node),
            )
        )
        self.scope.append((node.name, kind))
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_Import(self, node: ast.Import) -> None:
        for item in node.names:
            self.imports.append(
                Import(
                    module=item.name,
                    name=None,
                    alias=item.asname,
                    level=0,
                    line=node.lineno,
                    scope=self.current_scope(),
                )
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for item in node.names:
            self.imports.append(
                Import(
                    module=node.module or "",
                    name=item.name,
                    alias=item.asname,
                    level=node.level,
                    line=node.lineno,
                    scope=self.current_scope(),
                )
            )


def parse_source(source: str, path: str) -> FileSnapshot:
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        return FileSnapshot(
            path=path,
            issues=(
                ParseIssue(
                    path=path,
                    message=exc.msg,
                    line=exc.lineno,
                ),
            ),
        )

    collector = _Collector(path)
    collector.visit(tree)
    references, links = module_references(tree)

    return FileSnapshot(
        path=path,
        entities=tuple(collector.entities),
        imports=tuple(collector.imports),
        invalid_calls=invalid_calls(tree),
        ast_nodes=sum(1 for _ in ast.walk(tree)),
        logic_nodes=logic_size(tree),
        references=references,
        links=links,
        source=source if len(source) <= 65536 else None,
    )


def parse_source_bytes(
    source: bytes,
    path: str,
) -> FileSnapshot:
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(source).readline)
        decoded = source.decode(encoding)
    except (SyntaxError, UnicodeError, LookupError) as exc:
        return FileSnapshot(
            path=path,
            issues=(ParseIssue(path, str(exc), None),),
        )

    return parse_source(decoded, path)
