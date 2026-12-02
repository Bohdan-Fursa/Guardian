from guardian.parser import parse_source


def test_missing_argument():
    assert len(parse_source("def f(a, b): pass\nf(1)", "a.py").invalid_calls) == 1


def test_defaults_and_keywords():
    assert not parse_source("def f(a, b=2, *, c): pass\nf(1, c=3)", "a.py").invalid_calls


def test_positional_only():
    assert parse_source("def f(a, /): pass\nf(a=1)", "a.py").invalid_calls


def test_dynamic_skipped():
    assert not parse_source("def f(a): pass\nf(*args)\nf = other\nf()", "a.py").invalid_calls


def test_decorated_skipped():
    assert not parse_source("@wrapper\ndef f(a): pass\nf()", "a.py").invalid_calls
