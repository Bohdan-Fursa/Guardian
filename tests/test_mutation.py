from guardian.mutation import benchmark


def test_benchmark_controls():
    report = benchmark()
    assert report["counts"] == {"tp": 10, "fp": 0, "tn": 5, "fn": 0, "unknown": 0}
    assert report["recall"] == 1.0
    assert report["precision"] == 1.0
    assert report == benchmark()


def test_generated_benchmark():
    report = benchmark(24, 42)
    assert sum(report["counts"].values()) == 24
    assert len(report["families"]) == 15
    assert report == benchmark(24, 42)
    assert report != benchmark(24, 43)


def test_detector_report_does_not_hide_missing_codes():
    from guardian.mutation import detector_report

    report = detector_report(
        [
            {"expected_codes": ["a"], "signals": ["b"], "outcome": "tp"},
            {"expected_codes": ["a"], "signals": [], "outcome": "unknown"},
        ]
    )
    assert report["a"]["fn"] == 1
    assert report["a"]["unknown"] == 1
    assert report["b"]["fp"] == 1


def test_challenge_report_exposes_refactoring_false_positives():
    report = benchmark()["challenge"]
    rows = {row["name"]: row for row in report["cases"]}
    assert rows["equivalent_branch"]["expected_codes"] == []
    assert rows["equivalent_call"]["expected_codes"] == []
    assert len(rows) == 11
    assert report == benchmark(24, 42)["challenge"]
