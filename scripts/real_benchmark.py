"""Probe structural detectors on actual repository sources without editing them."""

import ast
import json
from pathlib import Path

from guardian.engine import detect
from guardian.policy import CODES, load_policy
from guardian.snapshot import python_files, repository_root, snapshot_sources


def renamed_clone(node, *, local=False):
    """Rename one binding in a flat function; leave external names untouched."""
    clone = ast.parse(ast.unparse(node)).body[0]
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
    body_nodes = [item for stmt in clone.body for item in ast.walk(stmt)]
    if any(isinstance(item, unsupported) for item in body_nodes):
        return None
    args = clone.args.posonlyargs + clone.args.args
    if local:
        parameters = {arg.arg for arg in ast.walk(clone.args) if isinstance(arg, ast.arg)}
        names = [
            item.id
            for item in body_nodes
            if isinstance(item, ast.Name)
            and isinstance(item.ctx, ast.Store)
            and item.id not in parameters
        ]
        if not names:
            return None
        old = names[0]
    else:
        if not args:
            return None
        old = args[0].arg
    new = "_guardian_probe_parameter"
    if new in ast.unparse(clone):
        return None
    if not local:
        args[0].arg = new
    for item in body_nodes:
        if isinstance(item, ast.Name) and item.id == old:
            item.id = new
    clone.name += "_guardian_probe_renamed"
    return ast.unparse(clone)


def candidates(sources):
    for path, source in sorted(sources.items()):
        tree = ast.parse(source)
        yield "formatting", path, False, "\n" + source
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            if path.startswith("tests/") and node.name.startswith("test_"):
                for assertion in ast.walk(node):
                    if isinstance(assertion, ast.Assert):
                        assertion.test = ast.Constant(value=True)
                        yield (
                            "weaken_assertion",
                            f"{path}:{assertion.lineno}",
                            True,
                            ast.unparse(tree),
                        )
                        break
                break
            if (
                path.startswith("src/")
                and not node.decorator_list
                and sum(1 for _ in ast.walk(node)) >= 20
            ):
                clone = ast.parse(ast.unparse(node)).body[0]
                clone.name += "_guardian_probe"
                yield "clone", f"{path}:{node.name}", True, source + "\n\n" + ast.unparse(clone)
                renamed = renamed_clone(node)
                if renamed is not None:
                    yield (
                        "renamed_clone",
                        f"{path}:{node.name}",
                        True,
                        source + "\n\n" + renamed,
                    )
                local = renamed_clone(node, local=True)
                if local is not None:
                    yield "local_clone", f"{path}:{node.name}", True, source + "\n\n" + local
                break


def run(root):
    sources = {
        path: (root / path).read_text(encoding="utf-8")
        for path in python_files(root)
        if (root / path).is_file() and not (root / path).is_symlink()
    }
    before = snapshot_sources(sources)
    if before.issues:
        raise ValueError("Baseline has parse issues")
    rules = load_policy(root).forbid
    rows = []
    for family, target, expected, replacement in candidates(sources):
        path = target.split(":", 1)[0]
        after = snapshot_sources({**sources, path: replacement})
        findings = detect(before, after, rules)
        codes = sorted({f.code for f in findings if CODES[f.code][0] == "degradation"})
        outcome = (
            "unknown"
            if after.issues
            else ("tp" if expected else "fp")
            if codes
            else ("fn" if expected else "tn")
        )
        rows.append({"family": family, "target": target, "signals": codes, "outcome": outcome})
    return rows


if __name__ == "__main__":
    print(json.dumps(run(repository_root(Path.cwd())), indent=2))
