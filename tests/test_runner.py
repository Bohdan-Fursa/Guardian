from types import SimpleNamespace

from guardian import runner


def test_runner_repairs_confirmed_regression(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(runner, 'repository_root', lambda _: tmp_path)
    monkeypatch.setattr(runner, '_git', lambda _, *args: b'' if args[0] == 'status' else b'abc')
    monkeypatch.setattr(runner, "snapshot_revision", lambda *a: None)
    monkeypatch.setattr(runner, "_findings", lambda *a: [])
    statuses = iter([0, 1, 0])
    monkeypatch.setattr(runner, 'verify', lambda *args: next(statuses))
    monkeypatch.setattr(runner.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0))
    calls = []
    monkeypatch.setattr(runner, 'repair', lambda *a, **kw: calls.append((a, kw)))
    assert runner.run(tmp_path, 'fix', 'test', 60) == 0
    assert calls[0][0] == (tmp_path, 'abc', True)
    assert 'YOU SHALL NOT PASS!' in capsys.readouterr().out


def test_runner_feedback_on_passing_tests(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, 'repository_root', lambda _: tmp_path)
    monkeypatch.setattr(runner, '_git', lambda _, *a: b'' if a[0] == 'status' else b'abc')
    monkeypatch.setattr(runner, 'snapshot_revision', lambda *a: None)
    monkeypatch.setattr(runner, 'verify', lambda *a: 0)
    findings = iter([[SimpleNamespace(severity='RISK', message='new exit')], []])
    monkeypatch.setattr(runner, '_findings', lambda *a: next(findings))
    prompts = []

    def agent(argv, **kwargs):
        prompts.append(argv[-1])
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(runner.subprocess, 'run', agent)
    assert runner.run(tmp_path, 'optimize', 'test', 60) == 0
    assert len(prompts) == 2
    assert 'new exit' in prompts[1]


def test_runner_stops_at_retry_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, 'repository_root', lambda _: tmp_path)
    monkeypatch.setattr(runner, '_git', lambda _, *a: b'' if a[0] == 'status' else b'abc')
    monkeypatch.setattr(runner, 'snapshot_revision', lambda *a: None)
    monkeypatch.setattr(runner, 'verify', lambda *a: 0)
    monkeypatch.setattr(runner, '_findings', lambda *a: [
        SimpleNamespace(severity='RISK', message='new exit')])
    calls = []

    def agent(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(runner.subprocess, 'run', agent)
    assert runner.run(tmp_path, 'optimize', 'test', 60, retries=1) == 2
    assert len(calls) == 2
