"""Bounded interpreter for a small, explicit subset of Python."""

import ast
import operator
from itertools import product


class Unsupported(Exception):
    pass


class BudgetExceeded(Exception):
    pass


BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _range(*args):
    if any(type(a) not in (int, bool) for a in args):
        raise TypeError("range arguments must be integers")
    if len(range(*args)) > MAX_ITEMS:
        raise BudgetExceeded()
    return list(range(*args))


# name -> (callable, permitted positional argument counts)
BUILTINS = {
    "bool": (bool, (1,)),
    "abs": (abs, (1,)),
    "len": (len, (1,)),
    "min": (min, (2,)),
    "max": (max, (2,)),
    "range": (_range, (1, 2)),
}
EXCEPTIONS = {
    cls.__name__: cls
    for cls in (
        Exception,
        ArithmeticError,
        LookupError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        ZeroDivisionError,
        AssertionError,
        RuntimeError,
        OverflowError,
    )
}
VALUES = (None, False, True, -10, -1, 0, 1, 2, 10)
MAX_BOUNDARIES = 9


def boundaries(*functions):
    """Integers on both sides of each integer a function compares against, e.g. limits."""
    found = []
    for function in functions:
        for node in ast.walk(function):
            if not isinstance(node, ast.Compare):
                continue
            for operand in (node.left, *node.comparators):
                sign = 1
                if isinstance(operand, ast.UnaryOp) and isinstance(operand.op, ast.USub):
                    operand, sign = operand.operand, -1
                if isinstance(operand, ast.Constant) and type(operand.value) is int:
                    value = sign * operand.value
                    found += [v for v in (value - 1, value, value + 1)
                              if v not in VALUES and v not in found]
    return tuple(found[:MAX_BOUNDARIES])


MAX_ITEMS = 128
CONTAINER_VALUES = ("", "abc", [], [0, 1], (), (0, 1), {}, {0: 1})


def bounded(value):
    if type(value) in (str, list, tuple, dict):
        pending = [value]
        visited = 0
        while pending:
            item = pending.pop()
            visited += 1
            if visited > MAX_ITEMS:
                raise BudgetExceeded()
            if type(item) in (str, list, tuple, dict) and len(item) > MAX_ITEMS:
                raise BudgetExceeded()
            if type(item) in (list, tuple):
                pending.extend(item)
            elif type(item) is dict:
                pending.extend(item.keys())
                pending.extend(item.values())
            elif type(item) is not str:
                bounded(item)
        return value
    if type(value) not in (int, bool, type(None)):
        raise Unsupported()
    if type(value) is int and value.bit_length() > 256:
        raise BudgetExceeded()
    return value


def _handler_classes(type_node, strict=False):
    """Exception classes named by an except clause; None means a bare ``except``."""
    if type_node is None:
        return (BaseException,) if not strict else ()
    names = type_node.elts if isinstance(type_node, ast.Tuple) else [type_node]
    classes = []
    for item in names:
        if not isinstance(item, ast.Name) or item.id not in EXCEPTIONS:
            return ()
        classes.append(EXCEPTIONS[item.id])
    return tuple(classes)


def container_owner(tree, node):
    for item in tree.body:
        if isinstance(item, ast.ClassDef) and node in item.body:
            return item
    return None


def function(source, name):
    if len(source) > 65536:
        raise BudgetExceeded()
    tree = ast.parse(source)
    # Validate Python syntax and scope rules without executing the code.
    compile(tree, "<guardian>", "exec")
    container = tree.body
    owner, _, leaf = name.rpartition(".")
    if owner:
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner]
        if len(classes) != 1 or classes[0].bases or classes[0].keywords or classes[0].decorator_list:
            raise Unsupported("unsupported class")
        container = classes[0].body
        name = leaf
    matches = [n for n in container if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(matches) != 1:
        raise Unsupported()
    node = matches[0]
    args = node.args
    if (
        node.decorator_list
        or args.kwonlyargs
        or args.vararg
        or args.kwarg
        or len(args.posonlyargs) + len(args.args) > 3
    ):
        raise Unsupported("unsupported signature")
    if any(not isinstance(default, ast.Constant) for default in args.defaults):
        raise Unsupported("nonliteral default")
    # Reject all unsupported syntax, including unreachable branches.
    allowed = (
        ast.FunctionDef,
        ast.arguments,
        ast.arg,
        ast.Return,
        ast.If,
        ast.Assign,
        ast.Name,
        ast.Load,
        ast.Store,
        ast.Constant,
        ast.BinOp,
        ast.UnaryOp,
        ast.Not,
        ast.USub,
        ast.UAdd,
        ast.Compare,
        ast.BoolOp,
        ast.And,
        ast.Or,
        ast.Pass,
        ast.Assert,
        ast.AugAssign,
        ast.For,
        ast.While,
        ast.Break,
        ast.Continue,
        ast.Raise,
        ast.Try,
        ast.ExceptHandler,
        ast.List,
        ast.Tuple,
        ast.Dict,
        ast.Subscript,
        ast.Slice,
        ast.Call,
        *BINARY,
        *COMPARE,
    )
    nodes = list(ast.walk(node))
    if len(nodes) > 256:
        raise BudgetExceeded()
    raised = {id(n.exc) for n in nodes if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call)}
    for item in nodes:
        if not isinstance(item, allowed) or (
            isinstance(item, ast.FunctionDef) and item is not node
        ):
            raise Unsupported(f"syntax: {type(item).__name__}")
        if isinstance(item, ast.Call) and id(item) in raised:
            if (
                not isinstance(item.func, ast.Name)
                or item.func.id not in EXCEPTIONS
                or len(item.args) > 1
                or item.keywords
                or not all(isinstance(a, ast.Constant) for a in item.args)
            ):
                raise Unsupported("raise outside supported subset")
        elif isinstance(item, ast.Call) and (
            not isinstance(item.func, ast.Name)
            or item.func.id not in BUILTINS
            or len(item.args) not in BUILTINS[item.func.id][1]
            or item.keywords
        ):
            raise Unsupported("call outside supported subset")
        if isinstance(item, ast.Raise) and (
            item.cause is not None
            or item.exc is None
            or not (
                isinstance(item.exc, ast.Call)
                or (isinstance(item.exc, ast.Name) and item.exc.id in EXCEPTIONS)
            )
        ):
            raise Unsupported("raise outside supported subset")
        if isinstance(item, ast.Constant):
            bounded(item.value)
        if isinstance(item, ast.Assign) and not all(isinstance(t, ast.Name) for t in item.targets):
            raise Unsupported()
        if isinstance(item, (ast.For, ast.While)) and item.orelse:
            raise Unsupported("loop else clause")
        if isinstance(item, ast.For) and not isinstance(item.target, ast.Name):
            raise Unsupported("loop target")
        if isinstance(item, ast.AugAssign) and not isinstance(item.target, ast.Name):
            raise Unsupported("augmented target")
        if isinstance(item, ast.Try):
            if item.orelse or item.finalbody or not item.handlers:
                raise Unsupported("try clauses")
            for handler in item.handlers:
                if handler.name is not None or not _handler_classes(handler.type, strict=True):
                    raise Unsupported("except clause")
    if any(isinstance(item, ast.Call) for item in nodes) and any(
        item is not node and item is not container_owner(tree, node) for item in tree.body
    ):
        raise Unsupported("builtin binding not established in isolated source")
    return node


def execute(node, values):
    args = node.args.posonlyargs + node.args.args
    env = dict(zip((a.arg for a in args), (bounded(value) for value in values)))
    for arg, default in zip(args[len(args) - len(node.args.defaults) :], node.args.defaults):
        if arg.arg not in env:
            env[arg.arg] = default.value
    local_names = {
        n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    }
    steps = 0

    def tick():
        nonlocal steps
        steps += 1
        if steps > 256:
            raise BudgetExceeded()

    def expr(n):
        tick()
        if isinstance(n, ast.Constant):
            return bounded(n.value)
        if isinstance(n, ast.Name):
            if n.id not in env:
                if n.id in local_names:
                    raise UnboundLocalError(
                        f"cannot access local variable '{n.id}' where it is not associated with a value"
                    )
                raise Unsupported("external name")
            return env[n.id]
        if isinstance(n, ast.Call):
            name = n.func.id
            if name in env or name in local_names:
                raise Unsupported("shadowed builtin")
            return bounded(BUILTINS[name][0](*(expr(arg) for arg in n.args)))
        if isinstance(n, (ast.List, ast.Tuple)):
            items = [expr(item) for item in n.elts]
            return bounded(items if isinstance(n, ast.List) else tuple(items))
        if isinstance(n, ast.Dict):
            result = {}
            for key, value in zip(n.keys, n.values):
                if key is None:
                    raise Unsupported("dictionary unpacking")
                k = expr(key)
                result[k] = expr(value)
            return bounded(result)
        if isinstance(n, ast.Subscript):
            return bounded(expr(n.value)[expr(n.slice)])
        if isinstance(n, ast.Slice):
            return slice(
                *(expr(part) if part is not None else None for part in (n.lower, n.upper, n.step))
            )
        if isinstance(n, ast.BinOp):
            left, right = expr(n.left), expr(n.right)
            if isinstance(n.op, ast.Mult):
                for sequence, count in ((left, right), (right, left)):
                    if (
                        type(sequence) in (str, list, tuple)
                        and type(count) in (int, bool)
                        and len(sequence) * max(0, count) > MAX_ITEMS
                    ):
                        raise BudgetExceeded()
            return bounded(BINARY[type(n.op)](left, right))
        if isinstance(n, ast.UnaryOp):
            return bounded(
                {ast.Not: operator.not_, ast.USub: operator.neg, ast.UAdd: operator.pos}[
                    type(n.op)
                ](expr(n.operand))
            )
        if isinstance(n, ast.Compare):
            left = expr(n.left)
            for op, right_node in zip(n.ops, n.comparators):
                right = expr(right_node)
                if not COMPARE[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(n, ast.BoolOp):
            for child in n.values:
                value = expr(child)
                if bool(value) == isinstance(n.op, ast.Or):
                    break
            return value
        raise Unsupported()

    def block(body):
        for n in body:
            tick()
            if isinstance(n, ast.Return):
                return "return", expr(n.value) if n.value else None
            if isinstance(n, ast.Assign):
                value = expr(n.value)
                for target in n.targets:
                    env[target.id] = value
            elif isinstance(n, ast.AugAssign):
                if n.target.id not in env:
                    raise UnboundLocalError(
                        f"cannot access local variable '{n.target.id}' "
                        "where it is not associated with a value"
                    )
                right = expr(n.value)
                env[n.target.id] = bounded(BINARY[type(n.op)](env[n.target.id], right))
            elif isinstance(n, ast.Assert):
                if not expr(n.test):
                    if n.msg is None:
                        raise AssertionError()
                    raise AssertionError(expr(n.msg))
            elif isinstance(n, ast.If):
                flag, value = block(n.body if expr(n.test) else n.orelse)
                if flag:
                    return flag, value
            elif isinstance(n, ast.While):
                while expr(n.test):
                    tick()
                    flag, value = block(n.body)
                    if flag == "return":
                        return flag, value
                    if flag == "break":
                        break
            elif isinstance(n, ast.For):
                iterable = expr(n.iter)
                if type(iterable) is dict:
                    iterable = list(iterable)
                if type(iterable) not in (list, tuple, str):
                    raise TypeError("object is not iterable")
                for item in list(iterable):
                    tick()
                    env[n.target.id] = item
                    flag, value = block(n.body)
                    if flag == "return":
                        return flag, value
                    if flag == "break":
                        break
            elif isinstance(n, ast.Break):
                return "break", None
            elif isinstance(n, ast.Continue):
                return "continue", None
            elif isinstance(n, ast.Raise):
                exc = n.exc
                if isinstance(exc, ast.Name):
                    raise EXCEPTIONS[exc.id]()
                raise EXCEPTIONS[exc.func.id](*(arg.value for arg in exc.args))
            elif isinstance(n, ast.Try):
                try:
                    flag, value = block(n.body)
                except (Unsupported, BudgetExceeded):
                    raise
                except Exception as exc:
                    for handler in n.handlers:
                        if isinstance(exc, _handler_classes(handler.type) or ()):
                            flag, value = block(handler.body)
                            break
                    else:
                        raise
                if flag:
                    return flag, value
            elif not isinstance(n, ast.Pass):
                raise Unsupported()
        return None, None

    try:
        value = block(node.body)[1]
        return ("return", type(value).__name__, value)
    except (Unsupported, BudgetExceeded, RecursionError):
        raise
    except Exception as exc:  # noqa: BLE001 - interpreter reports guest exceptions as outcomes
        return ("exception", type(exc).__name__, str(exc))


def outcome_key(value):
    if type(value) is tuple and value[:1] == ("exception",) and value[1] == "TypeError":
        # TypeError wording depends on the exact operator used; compare the type only.
        value = ("exception", "TypeError", "")
    if type(value) in (tuple, list):
        return type(value).__name__, tuple(outcome_key(item) for item in value)
    if type(value) is dict:
        return "dict", tuple((outcome_key(k), outcome_key(v)) for k, v in value.items())
    return type(value).__name__, value


def compare(before, after, name):
    """Compare isolated function bodies; never import or execute target modules."""
    checked = 0
    try:
        old, new = function(before, name), function(after, name)

        def signature(node):
            return (
                [a.arg for a in node.args.posonlyargs],
                [a.arg for a in node.args.args],
                len(node.args.defaults),
            )

        if signature(old) != signature(new):
            raise Unsupported("different signature")
        arity = len(old.args.posonlyargs) + len(old.args.args)
        minimum = arity - len(old.args.defaults)
        domain = VALUES + boundaries(old, new)
        probes = [
            values
            for count in range(minimum, arity + 1)
            for values in product(domain, repeat=count)
        ]
        if any(
            isinstance(n, (ast.List, ast.Tuple, ast.Dict, ast.Subscript, ast.For, ast.Call))
            or isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            for node in (old, new)
            for n in ast.walk(node)
        ):
            for count in range(max(1, minimum), arity + 1):
                for index in range(count):
                    for value in CONTAINER_VALUES:
                        probes.append(tuple(value if i == index else 0 for i in range(count)))
        for values in probes:
            a, b = execute(old, values), execute(new, values)
            checked += 1
            if outcome_key(a) != outcome_key(b):
                return {
                    "status": "CHANGED",
                    "checked": checked,
                    "inputs": values,
                    "before": a,
                    "after": b,
                }
        return {"status": "MATCHED", "checked": checked}
    except Unsupported as exc:
        return {
            "status": "UNSUPPORTED",
            "checked": checked,
            "reason": str(exc) or "unsupported function or value",
        }
    except (BudgetExceeded, SyntaxError, RecursionError, ValueError):
        return {"status": "UNKNOWN", "checked": checked}
