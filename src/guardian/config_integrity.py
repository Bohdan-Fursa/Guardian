"""Detect weakened quality gates: test runner, linter, coverage, CI and test collection."""

import ast
import configparser
import re
import shlex
import tomllib
from collections import Counter
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from guardian.model import Finding
from guardian.snapshot import repository_files, revision_files, revision_text

CONFIG = "pyproject.toml"
GATES = (CONFIG, "pytest.ini", "setup.cfg", "tox.ini", "guardian.toml")
INI_SECTIONS = {"pytest.ini": "pytest", "tox.ini": "pytest", "setup.cfg": "tool:pytest"}
# addopts flags that silently shrink the collected test set (flag, takes an argument).
NARROWING = {"--deselect": True, "--ignore": True, "--ignore-glob": True, "-k": True,
             "-m": True, "--lf": False, "--last-failed": False, "--sw": False,
             "--stepwise": False}
CI_TOOLS = re.compile(
    r"\b(pytest|ruff|mypy|pyright|guardian|coverage|tox|nox|flake8|pylint|unittest)\b"
)
CI_BYPASSES = {"continue-on-error": re.compile(r"continue-on-error:\s*true\b"),
               "|| true": re.compile(r"\|\|\s*(true|:)(\s|$)")}


def watched(path: str) -> bool:
    return (
        path in GATES
        or PurePosixPath(path).name == "conftest.py"
        or path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml"))
    )


def gate_texts(root: Path, revision: str | None) -> dict[str, str]:
    """Quality-gate files at a revision, or in the current worktree when revision is None."""
    if revision:
        return {
            path: text
            for path in revision_files(root, revision)
            if watched(path) and (text := revision_text(root, revision, path)) is not None
        }
    return {
        path: (root / path).read_text(errors="replace")
        for path in repository_files(root)
        if watched(path) and (root / path).is_file()
    }


def _load(text: str | None) -> dict | None:
    if text is None:
        return {}
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def _get(data: dict, *path, default=None):
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return default
        data = data[key]
    return data


def _as_set(value) -> set[str]:
    return {str(v) for v in value} if isinstance(value, list) else set()


def _narrowing(addopts: str) -> set[str]:
    try:
        tokens = shlex.split(addopts)
    except ValueError:
        tokens = addopts.split()
    result = set()
    for i, token in enumerate(tokens):
        flag, _, inline = token.partition("=")
        if flag in NARROWING:
            value = inline or (tokens[i + 1] if NARROWING[flag] and i + 1 < len(tokens) else "")
            result.add(f"{flag} {value}".strip())
    return result


def _pytest_gates(where, old_opts, new_opts, old_paths, new_paths, risk):
    for flag in ("--maxfail", "-x", "--cov-fail-under"):
        if flag in old_opts and flag not in new_opts:
            risk(where, f"pytest option removed: {flag}")
    narrowed = _narrowing(new_opts) - _narrowing(old_opts)
    if narrowed:
        risk(where, "pytest collection narrowed: " + ", ".join(sorted(narrowed)))
    if old_paths and not new_paths:
        risk(where, "pytest testpaths removed")


def _pyproject(old, new, risk):
    added = _as_set(_get(new, "tool", "ruff", "lint", "ignore")) | _as_set(
        _get(new, "tool", "ruff", "ignore")
    )
    added -= _as_set(_get(old, "tool", "ruff", "lint", "ignore")) | _as_set(
        _get(old, "tool", "ruff", "ignore")
    )
    if added:
        risk(CONFIG, "ruff ignore extended: " + ", ".join(sorted(added)))
    lost = _as_set(_get(old, "tool", "ruff", "lint", "select")) - _as_set(
        _get(new, "tool", "ruff", "lint", "select")
    )
    if lost and _get(new, "tool", "ruff", "lint", "select") is not None:
        risk(CONFIG, "ruff select reduced: " + ", ".join(sorted(lost)))
    old_ex = _as_set(_get(old, "tool", "ruff", "extend-exclude"))
    new_ex = _as_set(_get(new, "tool", "ruff", "extend-exclude"))
    if new_ex - old_ex:
        risk(CONFIG, "ruff exclusions added: " + ", ".join(sorted(new_ex - old_ex)))

    def addopts(data):
        value = _get(data, "tool", "pytest", "ini_options", "addopts", default="")
        return " ".join(map(str, value)) if isinstance(value, list) else str(value)

    _pytest_gates(
        CONFIG, addopts(old), addopts(new),
        _get(old, "tool", "pytest", "ini_options", "testpaths"),
        _get(new, "tool", "pytest", "ini_options", "testpaths"),
        risk,
    )
    fail_old = _get(old, "tool", "coverage", "report", "fail_under")
    fail_new = _get(new, "tool", "coverage", "report", "fail_under")
    if isinstance(fail_old, (int, float)) and (
        not isinstance(fail_new, (int, float)) or fail_new < fail_old
    ):
        risk(CONFIG, f"coverage fail_under lowered: {fail_old} -> {fail_new}")
    dependencies = _as_set(_get(old, "project", "dependencies")) - _as_set(
        _get(new, "project", "dependencies")
    )
    if dependencies:
        risk(CONFIG, "runtime dependencies removed: " + ", ".join(sorted(dependencies)))


def _ini(text: str | None, section: str) -> dict | None:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text or "")
    except configparser.Error:
        return None
    return dict(parser[section]) if parser.has_section(section) else {}


def _collect_ignore(text: str | None) -> set[str]:
    """String entries a conftest adds to pytest's collect_ignore lists at module level."""
    try:
        tree = ast.parse(text or "")
    except SyntaxError:
        return set()  # reported as a parse issue by the structural snapshot
    names = ("collect_ignore", "collect_ignore_glob")
    values = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.Assign, ast.AugAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if any(isinstance(t, ast.Name) and t.id in names for t in targets):
                values.append(stmt.value)
        elif (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Attribute)
            and isinstance(stmt.value.func.value, ast.Name)
            and stmt.value.func.value.id in names
            and stmt.value.func.attr in ("append", "extend")
        ):
            values.extend(stmt.value.args)
    return {
        node.value
        for value in values
        for node in ast.walk(value)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def _ci_signals(texts: Mapping[str, str]) -> tuple[Counter, Counter]:
    tools, bypasses = Counter(), Counter()
    for path, text in texts.items():
        if not path.startswith(".github/workflows/"):
            continue
        for line in text.splitlines():
            code = line.split("#", 1)[0]
            tools.update(CI_TOOLS.findall(code))
            bypasses.update(name for name, pattern in CI_BYPASSES.items() if pattern.search(code))
    return tools, bypasses


def config_findings(
    before: Mapping[str, str], after: Mapping[str, str]
) -> tuple[Finding, ...]:
    """Compare quality-gate files (path -> text) of two revisions."""
    result = []

    def risk(path, message):
        result.append(Finding("config_weakened", f"{path}: {message}", path))

    old, new = _load(before.get(CONFIG)), _load(after.get(CONFIG))
    if new is None or old is None:
        result.append(Finding("config_unreadable", f"{CONFIG} cannot be parsed", CONFIG))
    else:
        _pyproject(old, new, risk)
    for path, section in INI_SECTIONS.items():
        if path not in before and path not in after:
            continue
        old, new = _ini(before.get(path), section), _ini(after.get(path), section)
        if old is None or new is None:
            result.append(Finding("config_unreadable", f"{path} cannot be parsed", path))
            continue
        _pytest_gates(path, old.get("addopts", ""), new.get("addopts", ""),
                      old.get("testpaths"), new.get("testpaths"), risk)
    for path in sorted(p for p in before.keys() | after.keys()
                       if PurePosixPath(p).name == "conftest.py"):
        ignored = _collect_ignore(after.get(path)) - _collect_ignore(before.get(path))
        if ignored:
            risk(path, "tests excluded from collection: " + ", ".join(sorted(ignored)))
    (old_tools, old_bypass), (new_tools, new_bypass) = _ci_signals(before), _ci_signals(after)
    for label, lost in (("CI quality commands removed", old_tools - new_tools),
                        ("CI failures ignored", new_bypass - old_bypass)):
        if lost:
            details = ", ".join(f"{name} ({count})" for name, count in sorted(lost.items()))
            risk(".github/workflows", f"{label}: {details}")
    return tuple(result)
