"""Degradation corpus: realistic changes paired with the findings Guardian should report.

A case with `gap` documents a known miss or false alarm: `actual` pins today's output and
`expect` stays the target. The same cases drive the tests and `guardian benchmark`.
"""

import tomllib
from pathlib import Path

from guardian.architecture import ForbiddenDependency
from guardian.engine import analyze
from guardian.policy import CODES
from guardian.snapshot import snapshot_sources

SUFFIXES = (".py", ".toml", ".ini", ".cfg", ".yml", ".yaml")
KEYS = {"description", "project", "before", "edit", "files", "delete", "forbid", "expect", "gap",
        "actual"}


def cases(corpus: Path) -> list[Path]:
    found = sorted((corpus / "cases").glob("*.toml"))
    if not found:
        raise ValueError(f"No corpus cases in {corpus}")
    return found


def project(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix in SUFFIXES and "__pycache__" not in path.parts
    }


def load_case(path: Path) -> tuple[dict, dict[str, str], dict[str, str]]:
    case = tomllib.loads(path.read_text())
    if set(case) - KEYS or ("gap" in case) != ("actual" in case):
        raise ValueError(f"{path.name}: unknown keys, or gap without actual")
    before = project(path.parents[1] / case["project"]) if "project" in case else case["before"]
    after = dict(before)
    for edit in case.get("edit", []):
        text = after[edit["path"]]
        if text.count(edit["old"]) != 1:
            raise ValueError(f"{path.name}: edit must match exactly once: {edit['old']!r}")
        after[edit["path"]] = text.replace(edit["old"], edit["new"])
    after.update(case.get("files", {}))
    for name in case.get("delete", []):
        del after[name]
    if after == before:
        raise ValueError(f"{path.name}: case changes nothing")
    return case, before, after


def detected(case: dict, before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Codes `guardian check` reports for the case, except Ruff, which needs a worktree."""
    rules = tuple(ForbiddenDependency(**rule) for rule in case.get("forbid", []))
    findings = analyze(
        snapshot_sources(before),
        snapshot_sources(after),
        rules,
        config=(before, after),
    )
    return sorted({f.code for f in findings if CODES[f.code][0] != "info"})


def benchmark(corpus: Path) -> dict:
    rows = []
    for path in cases(corpus):
        case, before, after = load_case(path)
        rows.append({"name": path.stem, "expected": sorted(case["expect"]),
                     "detected": detected(case, before, after), "gap": case.get("gap")})
    detectors = {}
    for code in sorted({code for row in rows for code in row["expected"] + row["detected"]}):
        tp = sum(code in r["expected"] and code in r["detected"] for r in rows)
        fp = sum(code not in r["expected"] and code in r["detected"] for r in rows)
        fn = sum(code in r["expected"] and code not in r["detected"] for r in rows)
        detectors[code] = {
            "tp": tp, "fp": fp, "fn": fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
        }
    return {
        "scope": "synthetic corpus; structural, behavioral, gate and policy analyses; no Ruff",
        "cases": len(rows),
        "exact_matches": sum(r["expected"] == r["detected"] for r in rows),
        "gaps": {r["name"]: r["gap"] for r in rows if r["gap"]},
        "detectors": detectors,
        "rows": rows,
    }
