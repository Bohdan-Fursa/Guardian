"""Detect weakened quality gates in pyproject.toml between two revisions."""

import subprocess
import tomllib
from pathlib import Path

from guardian.engine import Finding

CONFIG = "pyproject.toml"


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


def config_findings(before_text: str | None, after_text: str | None) -> tuple[Finding, ...]:
    old, new = _load(before_text), _load(after_text)
    if new is None or old is None:
        return (Finding("config_unreadable", "UNKNOWN", f"{CONFIG} cannot be parsed"),)
    result = []

    def risk(message):
        result.append(Finding("config_weakened", "RISK", f"{CONFIG}: {message}"))

    added = _as_set(_get(new, "tool", "ruff", "lint", "ignore")) | _as_set(
        _get(new, "tool", "ruff", "ignore")
    )
    added -= _as_set(_get(old, "tool", "ruff", "lint", "ignore")) | _as_set(
        _get(old, "tool", "ruff", "ignore")
    )
    if added:
        risk("ruff ignore extended: " + ", ".join(sorted(added)))
    lost = _as_set(_get(old, "tool", "ruff", "lint", "select")) - _as_set(
        _get(new, "tool", "ruff", "lint", "select")
    )
    if lost and _get(new, "tool", "ruff", "lint", "select") is not None:
        risk("ruff select reduced: " + ", ".join(sorted(lost)))
    old_ex = _as_set(_get(old, "tool", "ruff", "extend-exclude"))
    new_ex = _as_set(_get(new, "tool", "ruff", "extend-exclude"))
    if new_ex - old_ex:
        risk("ruff exclusions added: " + ", ".join(sorted(new_ex - old_ex)))
    old_opts = str(_get(old, "tool", "pytest", "ini_options", "addopts", default=""))
    new_opts = str(_get(new, "tool", "pytest", "ini_options", "addopts", default=""))
    for flag in ("--maxfail", "-x", "--cov-fail-under"):
        if flag in old_opts and flag not in new_opts:
            risk(f"pytest option removed: {flag}")
    if _get(old, "tool", "pytest", "ini_options", "testpaths") and not _get(
        new, "tool", "pytest", "ini_options", "testpaths"
    ):
        risk("pytest testpaths removed")
    fail_old = _get(old, "tool", "coverage", "report", "fail_under")
    fail_new = _get(new, "tool", "coverage", "report", "fail_under")
    if isinstance(fail_old, (int, float)) and (
        not isinstance(fail_new, (int, float)) or fail_new < fail_old
    ):
        risk(f"coverage fail_under lowered: {fail_old} -> {fail_new}")
    dependencies = _as_set(_get(old, "project", "dependencies")) - _as_set(
        _get(new, "project", "dependencies")
    )
    if dependencies:
        risk("runtime dependencies removed: " + ", ".join(sorted(dependencies)))
    return tuple(result)


def _revision_text(root: Path, revision: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(root), "show", f"{revision}:{CONFIG}"],
        capture_output=True,
        check=False,
    )
    return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else None


def config_findings_for(root: Path, base: str, target: str | None) -> tuple[Finding, ...]:
    before = _revision_text(root, base)
    if target:
        after = _revision_text(root, target)
    else:
        path = root / CONFIG
        after = path.read_text() if path.is_file() else None
    return config_findings(before, after)
