"""Safety guarantees of the bounded interpreter: analyzed code is never executed."""

from guardian.behavior import compare


def test_side_effects_are_never_executed(tmp_path):
    marker = tmp_path / "executed"
    source = (
        f"import pathlib\npathlib.Path({str(marker)!r}).write_text('x')\n\n"
        f"def f(x):\n    pathlib.Path({str(marker)!r}).write_text('x')\n    return x\n"
    )
    result = compare(source, source.replace("return x", "return -x"), "f")
    assert result["status"] == "UNSUPPORTED"
    assert not marker.exists()


def test_nonterminating_code_is_bounded():
    before = "def f(x):\n    return x\n"
    after = "def f(x):\n    while True:\n        pass\n    return x\n"
    assert compare(before, after, "f")["status"] == "UNKNOWN"
