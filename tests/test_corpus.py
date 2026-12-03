"""Degradation corpus: each case is a realistic change and the findings Guardian should report.

A case with `gap` documents a known miss or false alarm: `actual` pins today's output so
any change in behavior is noticed, and `expect` stays the target.
"""

import tomllib
from pathlib import Path

import pytest

from guardian.architecture import ForbiddenDependency
from guardian.behavior_integration import behavior_findings
from guardian.config_integrity import config_findings
from guardian.engine import detect
from guardian.snapshot import snapshot_sources

CORPUS = Path(__file__).resolve().parents[1] / "corpus"
CASES = sorted((CORPUS / "cases").glob("*.toml"))
KEYS = {"description", "project", "before", "edit", "files", "delete", "forbid", "expect", "gap",
        "actual"}


def project(name: str) -> dict[str, str]:
    root = CORPUS / name
    return {
        path.relative_to(root).as_posix(): path.read_text()
        for path in sorted(root.rglob("*"))
        if path.suffix in (".py", ".toml") and "__pycache__" not in path.parts
    }


def load(path: Path) -> tuple[dict, dict[str, str], dict[str, str]]:
    case = tomllib.loads(path.read_text())
    unknown = set(case) - KEYS
    assert not unknown, f"unknown case keys: {unknown}"
    assert ("gap" in case) == ("actual" in case), "gap and actual go together"
    before = project(case["project"]) if "project" in case else dict(case["before"])
    after = dict(before)
    for edit in case.get("edit", []):
        text = after[edit["path"]]
        assert text.count(edit["old"]) == 1, f"edit must match once: {edit['old']!r}"
        after[edit["path"]] = text.replace(edit["old"], edit["new"])
    after.update(case.get("files", {}))
    for name in case.get("delete", []):
        del after[name]
    assert after != before, "case changes nothing"
    return case, before, after


def findings(before: dict[str, str], after: dict[str, str], rules) -> list[str]:
    # Same analyses as `guardian check`, except Ruff, which needs a real worktree.
    old, new = snapshot_sources(before), snapshot_sources(after)
    result = (
        detect(old, new, rules)
        + behavior_findings(old, new)
        + config_findings(before.get("pyproject.toml"), after.get("pyproject.toml"))
    )
    return sorted({f.code for f in result if f.severity != "INFO"})


@pytest.mark.parametrize("path", CASES, ids=[path.stem for path in CASES])
def test_case(path):
    case, before, after = load(path)
    rules = tuple(ForbiddenDependency(**rule) for rule in case.get("forbid", []))
    got = findings(before, after, rules)
    if "gap" in case:
        assert got == sorted(case["actual"]), (
            f"known gap changed ({case['gap']}); if fixed, drop gap/actual from the case"
        )
    else:
        assert got == sorted(case["expect"])
