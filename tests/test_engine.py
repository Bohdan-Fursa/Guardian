from guardian.engine import detect
from guardian.snapshot import snapshot_sources


def test_removed_test_definition():
    before = snapshot_sources({"tests/test_a.py": "def test_a():\n    assert True\n"})
    after = snapshot_sources({"tests/test_a.py": ""})
    assert [f.code for f in detect(before, after)] == ["removed_test"]
    assert not detect(before, before)


def test_unparseable_test_is_unknown():
    before = snapshot_sources({"test_a.py": "def test_a():\n    assert True\n"})
    after = snapshot_sources({"test_a.py": "def test_a(\n"})
    assert [f.code for f in detect(before, after)] == ["parse_issue"]


def test_non_test_module_not_protected():
    before = snapshot_sources({"app.py": "def test_connection():\n    pass\n"})
    assert not detect(before, snapshot_sources({}))


def test_assertion_integrity():
    before = snapshot_sources({"test_a.py": "def test_a():\n    assert value == 1\n"})
    for body in ("assert True", "pass", "assert 1"):
        after = snapshot_sources({"test_a.py": f"def test_a():\n    {body}\n"})
        assert [f.code for f in detect(before, after)] == ["weakened_assertion"]
    after = snapshot_sources({"test_a.py": "def test_a():\n    assert value == 2\n"})
    assert not detect(before, after)
    assert not detect(before, before)


def test_disabled_test_is_risk():
    before = snapshot_sources({"test_a.py": "def test_a():\n    assert value == 1\n"})
    for head, body in (
        ("@pytest.mark.skip\n", "assert value == 1"),
        ("@pytest.mark.xfail(reason='x')\n", "assert value == 1"),
        ("", "pytest.skip('later')\n    assert value == 1"),
        ("", "return\n    assert value == 1"),
    ):
        after = snapshot_sources({"test_a.py": f"{head}def test_a():\n    {body}\n"})
        assert "disabled_test" in [f.code for f in detect(before, after)]
    assert not detect(before, before)


def test_renamed_test_file_is_not_removed():
    src = "def test_a():\n    assert value == 1\n"
    before = snapshot_sources({"test_a.py": src})
    after = snapshot_sources({"test_b.py": src})
    assert not detect(before, after)
    changed = snapshot_sources({"test_b.py": "def test_a():\n    assert True\n"})
    assert [f.code for f in detect(before, changed)] == ["removed_test"]
