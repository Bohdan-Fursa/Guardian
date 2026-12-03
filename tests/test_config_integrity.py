from guardian.config_integrity import config_findings


def codes(a, b):
    return [f.code for f in config_findings(a, b)]


BASE = '[tool.ruff.lint]\nselect=["E","S"]\nignore=[]\n[tool.coverage.report]\nfail_under=90\n'


def test_unchanged_passes():
    assert not codes(BASE, BASE)


def test_weakening_detected():
    for after in (
        BASE.replace("ignore=[]", 'ignore=["S101"]'),
        BASE.replace('["E","S"]', '["E"]'),
        BASE.replace("90", "50"),
        BASE.replace("fail_under=90\n", ""),
    ):
        assert codes(BASE, after) == ["config_weakened"]


def test_strengthening_and_missing_file():
    assert not codes(BASE, BASE.replace("90", "95"))
    assert not codes(None, BASE)
    assert codes(BASE, "[bad") == ["config_unreadable"]
