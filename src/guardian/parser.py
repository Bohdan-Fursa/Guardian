import ast
import copy
import hashlib
import io
import tokenize

from guardian.calls import invalid_calls
from guardian.growth import body_metrics, logic_size
from guardian.implementation import profile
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
    normalize_bindings(normalized)
    return structural_hash(normalized)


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


def assertion_counts(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[int, int]:
    pending = list(node.body)
    total = trivial = 0
    while pending:
        item = pending.pop()
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(item, ast.Assert):
            total += 1
            if isinstance(item.test, ast.Constant) and bool(item.test.value):
                trivial += 1
        pending.extend(ast.iter_child_nodes(item))
    return total, trivial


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

        assertions, trivial = assertion_counts(node)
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
                complexity=function_complexity(node),
                implementation=profile(node),
                body_nodes=body_nodes,
                logic_nodes=logic_nodes,
                nesting_depth=nesting_depth,
                assertion_count=assertions,
                trivial_assertion_count=trivial,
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

    return FileSnapshot(
        path=path,
        entities=tuple(collector.entities),
        imports=tuple(collector.imports),
        invalid_calls=invalid_calls(tree),
        ast_nodes=sum(1 for _ in ast.walk(tree)),
        logic_nodes=logic_size(tree),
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
