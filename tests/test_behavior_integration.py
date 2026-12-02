from guardian.behavior_integration import behavior_findings
from guardian.snapshot import snapshot_sources


def findings(old, new):
    return behavior_findings(snapshot_sources({"a.py": old}), snapshot_sources({"a.py": new}))


def test_changed_body():
    result = findings("def f(x): return x + 1", "def f(x): return x + 2")
    assert result[0].code == "behavior_changed"
    assert result[0].severity == "RISK"
    assert "inputs=" in result[0].message


def test_matched_body():
    result = findings("def f(x): return x", "def f(x):\n    y = x\n    return y")
    assert result[0].code == "behavior_matched"
    assert result[0].severity == "INFO"


def test_unsupported_body():
    result = findings("def f(x): return x", "def f(x): return external(x)")
    assert len(result) == 1
    assert "UNSUPPORTED=1" in result[0].message


def test_budget(monkeypatch):
    monkeypatch.setattr("guardian.behavior_integration.MAX_FUNCTIONS", 1)
    result = findings(
        "def f(): return 1\ndef g(): return 1", "def f(): return 2\ndef g(): return 2"
    )
    assert "budget_skipped=1" in result[-1].message


def test_coverage_partition():
    result = findings(
        "def f(): return 1\nclass C:\n    def g(self): return 1",
        "def f(): return external()\nclass C:\n    def g(self): return 2",
    )
    summary = result[-1].message
    assert "attempted=1" in summary
    assert "UNSUPPORTED=1" in summary
    assert "ineligible=" in summary
    assert "call outside supported subset=1" in summary
