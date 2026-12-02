from types import SimpleNamespace

from guardian import runner


def test_runner_repairs_confirmed_regression(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(runner, 'repository_root', lambda _: tmp_path)
    monkeypatch.setattr(runner, '_git', lambda _, *args: b'' if args[0] == 'status' else b'abc')
    statuses = iter([0, 1, 0])
    monkeypatch.setattr(runner, 'verify', lambda *args: next(statuses))
    monkeypatch.setattr(runner.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0))
    calls = []
    monkeypatch.setattr(runner, 'repair', lambda *a, **kw: calls.append((a, kw)))
    assert runner.run(tmp_path, 'fix', 'test', 60) == 0
    assert calls[0][0] == (tmp_path, 'abc', True)
    assert 'YOU SHALL NOT PASS!' in capsys.readouterr().out
