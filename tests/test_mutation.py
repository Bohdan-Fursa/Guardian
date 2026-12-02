from guardian.mutation import benchmark


def test_benchmark_controls():
    report = benchmark()
    assert report["counts"] == {"tp": 5, "fp": 0, "tn": 3, "fn": 0, "unknown": 0}
    assert report["recall"] == 1.0
    assert report["precision"] == 1.0
    assert report == benchmark()


def test_generated_benchmark():
    report = benchmark(24, 42)
    assert sum(report["counts"].values()) == 24
    assert len(report["families"]) == 8
    assert report == benchmark(24, 42)
    assert report != benchmark(24, 43)
