import pytest

from guardian.policy import load_rules


def test_policy(tmp_path):
    assert load_rules(tmp_path) == ()
    (tmp_path / "guardian.toml").write_text('[[forbid]]\nsource="a.py"\ntarget="b.py"\n')
    assert load_rules(tmp_path)[0].target == "b.py"


def test_invalid_policy(tmp_path):
    (tmp_path / "guardian.toml").write_text('[[forbid]]\nsource="a.py"\n')
    with pytest.raises(ValueError):
        load_rules(tmp_path)
