"""Every corpus case must produce exactly its expected findings, or its pinned known-gap output."""

from pathlib import Path

import pytest

from guardian.corpus import benchmark, cases, detected, load_case

CASES = cases(Path(__file__).resolve().parents[1] / "corpus")


@pytest.mark.parametrize("path", CASES, ids=[path.stem for path in CASES])
def test_case(path):
    case, before, after = load_case(path)
    got = detected(case, before, after)
    if "gap" in case:
        assert got == sorted(case["actual"]), (
            f"known gap changed ({case['gap']}); if fixed, drop gap/actual from the case"
        )
    else:
        assert got == sorted(case["expect"])


def test_benchmark_agrees_with_corpus():
    report = benchmark(CASES[0].parents[1])
    assert report["cases"] == len(CASES)
    assert report["exact_matches"] == report["cases"] - len(report["gaps"])
