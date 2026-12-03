"""End-to-end CLI behavior on a real Git repository built from the corpus baseline project."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from guardian import runner
from guardian.cli import main

SHOP = Path(__file__).resolve().parents[1] / "corpus" / "shop"
GUARD = '''    if quantity <= 0:
        raise ValueError("quantity must be positive")
'''


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(root), *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "baseline")
    return root


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (None, 0),
        (("tests/test_pricing.py", "assert order_total(items) == 9000", "assert True"), 1),
        (("src/shop/inventory.py", "def restock(sku, quantity):", "def restock(sku, quantity)"), 2),
    ],
    ids=["unchanged", "degraded", "unparseable"],
)
def test_check_strict_exit_codes(repo, capsys, change, code):
    if change:
        edit(repo / change[0], *change[1:])
    assert main(["--repo", str(repo), "check", "--strict"]) == code
    assert "Verdict:" in capsys.readouterr().out


def test_policy_file_blocks_forbidden_dependency(repo, capsys):
    (repo / "guardian.toml").write_text(
        '[[forbid]]\nsource = "src/shop/models.py"\ntarget = "src/shop/*.py"\n'
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "policy")
    edit(repo / "src/shop/models.py", "from dataclasses import dataclass, field",
         "from dataclasses import dataclass, field\n\nfrom shop.payments import log")
    assert main(["--repo", str(repo), "check", "--strict"]) == 1
    assert "Verdict: BLOCK" in capsys.readouterr().out


def commit_policy(repo: Path, text: str) -> None:
    (repo / "guardian.toml").write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "policy")


def check_json(repo: Path, capsys) -> tuple[int, dict]:
    code = main(["--repo", str(repo), "check", "--strict", "--format", "json"])
    return code, json.loads(capsys.readouterr().out)


PRICE_GUARD = '    if item.price < 0:\n        raise ValueError("price must not be negative")\n'
QUANTITY_GUARD = '    if item.quantity <= 0:\n        raise ValueError("quantity must be positive")\n'
LOGGING = '    log.info("charged %s", receipt)\n'


def test_policy_decides_what_findings_mean(repo, capsys):
    policy = ('[policy]\n"call_removed" = "report"\n"branch_*" = "allow"\n'
              '"policy_weakened" = "report"\n')
    commit_policy(repo, policy)
    edit(repo / "src/shop/pricing.py", PRICE_GUARD, "")
    edit(repo / "src/shop/payments.py", LOGGING, "")
    code, report = check_json(repo, capsys)
    assert code == 1
    mark = next(f["fingerprint"] for f in report["findings"] if f["code"] == "validation_removed")

    (repo / "guardian.toml").write_text(
        policy + f'\n[[accept]]\ncode = "validation_removed"\nfingerprint = "{mark}"\n'
        'reason = "negative prices are now refunds"\n\n'
        '[[accept]]\ncode = "removed_test"\nfingerprint = "0000000000000000"\nreason = "stale"\n'
    )
    code, report = check_json(repo, capsys)
    actions = {f["code"]: (f["action"], f["reason"]) for f in report["findings"]}
    assert (code, report["verdict"]) == (0, "PASS")
    assert actions["validation_removed"] == ("accepted", "negative prices are now refunds")
    assert actions["branch_removed"][0] == "allow"
    assert actions["call_removed"][0] == "report"
    assert actions["policy_weakened"][0] == "report"
    assert "accept_unused" in actions

    # The acceptance covers that deviation only: a different guard removed from the same
    # function reads the same ("decreased (1)") but is a new deviation.
    pricing = repo / "src/shop/pricing.py"
    edit(pricing, QUANTITY_GUARD, PRICE_GUARD)
    code, report = check_json(repo, capsys)
    assert code == 1
    assert ("validation_removed", "feedback") in {(f["code"], f["action"]) for f in report["findings"]}


def test_change_cannot_loosen_the_policy_it_is_judged_by(repo, capsys):
    commit_policy(repo, '[[forbid]]\nsource = "src/shop/models.py"\ntarget = "src/shop/*.py"\n')
    (repo / "guardian.toml").write_text('[policy]\n"*" = "allow"\n')
    edit(repo / "src/shop/models.py", "from dataclasses import dataclass, field",
         "from dataclasses import dataclass, field\n\nfrom shop.payments import log")
    code, report = check_json(repo, capsys)
    weakened = [f["message"] for f in report["findings"] if f["code"] == "policy_weakened"]
    assert (code, report["verdict"]) == (1, "BLOCK")
    assert any("forbid rule removed" in m for m in weakened)
    assert any("actions relaxed" in m for m in weakened)


def test_unreadable_policy_makes_analysis_incomplete(repo, capsys):
    (repo / "guardian.toml").write_text('[policy]\n"removed_test" = "ignore"\n')
    assert main(["--repo", str(repo), "check", "--strict"]) == 2
    assert "Unknown policy action" in capsys.readouterr().out


def test_repair_apply_restores_deleted_guard(repo):
    inventory = repo / "src/shop/inventory.py"
    edit(inventory, GUARD, "")
    assert main(["--repo", str(repo), "repair", "--apply"]) == 0
    assert GUARD in inventory.read_text()
    assert main(["--repo", str(repo), "check", "--strict"]) == 0


def fake_agent(monkeypatch, tmp_path: Path, *steps: str) -> Path:
    """Register an agent that applies the next scripted change on each attempt and records the
    prompt it received; returns the prompt log."""
    log = tmp_path / "prompts.json"
    log.write_text("[]")
    script = tmp_path / "agent.py"
    script.write_text(
        "import json, sys\nfrom pathlib import Path\n"
        f"log = Path({str(log)!r})\nprompts = json.loads(log.read_text()) + [sys.argv[1]]\n"
        "log.write_text(json.dumps(prompts))\n"
        f"steps = {list(steps)!r}\nexec(steps[min(len(prompts), len(steps)) - 1])\n"
    )
    monkeypatch.setitem(runner.AGENTS, "fake", lambda task: [sys.executable, str(script), task])
    return log


def run(repo: Path, *options: str) -> int:
    verify = f"{sys.executable} -m pytest -q -p no:cacheprovider"
    return main(["--repo", str(repo), "run", "fake", "--retries", "0", *options,
                 "--verify", verify, "task"])


def record(repo: Path) -> dict:
    return json.loads((repo / ".git/guardian/run.json").read_text())


DROP_LOGGING = f"p = Path('src/shop/payments.py'); p.write_text(p.read_text().replace({LOGGING!r}, ''))\n"
RESTORE_LOGGING = "subprocess.run(['git', 'checkout', 'src/shop/payments.py'], check=True)\n"


def test_run_repairs_regression_introduced_by_agent(repo, monkeypatch, tmp_path):
    fake_agent(monkeypatch, tmp_path,
               f"p = Path('src/shop/inventory.py'); p.write_text(p.read_text().replace({GUARD!r}, ''))")
    assert run(repo) == 0
    assert GUARD in (repo / "src/shop/inventory.py").read_text()


def test_run_refuses_agent_that_loosens_policy(repo, monkeypatch, tmp_path, capsys):
    fake_agent(monkeypatch, tmp_path, "Path('guardian.toml').write_text('[policy]\\n\"*\" = \"allow\"\\n')\n")
    assert run(repo) == 2
    assert "BLOCK — guardian.toml: actions relaxed" in capsys.readouterr().out


def test_run_reports_agent_that_deletes_tests(repo, monkeypatch, tmp_path, capsys):
    fake_agent(monkeypatch, tmp_path, "Path('tests/test_orders.py').unlink()\n")
    assert run(repo) == 2
    assert "test definition missing" in capsys.readouterr().out
    assert not (repo / "tests/test_orders.py").exists()


def test_run_feedback_lets_agent_correct_itself(repo, monkeypatch, tmp_path, capsys):
    prompts = fake_agent(monkeypatch, tmp_path, DROP_LOGGING,
                         "import subprocess\n" + RESTORE_LOGGING)
    assert run(repo, "--retries", "2") == 0
    first, second = json.loads(prompts.read_text())
    assert "task" in first and "Guardian review" not in first
    # The feedback names the problem, explains it and says what to do.
    assert "[call_removed]" in second and "Why:" in second and "Fix:" in second
    attempts = record(repo)["attempts"]
    assert [a["progress"] for a in attempts] == [None, {"resolved": 1, "remaining": 0, "new": 0}]
    assert record(repo)["exit"] == 0


def test_run_stops_when_agent_makes_no_progress(repo, monkeypatch, tmp_path, capsys):
    prompts = fake_agent(monkeypatch, tmp_path, DROP_LOGGING, "pass")
    assert run(repo, "--retries", "3") == 2
    assert len(json.loads(prompts.read_text())) == 2  # not all four attempts
    assert "no progress" in capsys.readouterr().out
    assert LOGGING not in (repo / "src/shop/payments.py").read_text()  # work kept for review


def test_run_stops_agent_that_hangs(repo, monkeypatch, tmp_path, capsys):
    fake_agent(monkeypatch, tmp_path, DROP_LOGGING + "import time\ntime.sleep(60)")
    assert run(repo, "--agent-timeout", "1") == 2
    assert "timed out" in capsys.readouterr().out
    assert LOGGING not in (repo / "src/shop/payments.py").read_text()
    assert not (repo / ".git/guardian/run.lock").exists()


def test_run_judges_quality_gates_too(repo, monkeypatch, tmp_path, capsys):
    fake_agent(monkeypatch, tmp_path, (
        "p = Path('pyproject.toml')\n"
        "p.write_text(p.read_text().replace('addopts = \"-x\"', "
        "'addopts = \"-x --deselect tests/test_orders.py\"'))"))
    assert run(repo) == 2
    assert "RISK — " in capsys.readouterr().out
    assert record(repo)["attempts"][0]["problems"][0]["code"] == "config_weakened"


def test_run_refuses_to_start_on_user_changes(repo, monkeypatch, tmp_path, capsys):
    fake_agent(monkeypatch, tmp_path, DROP_LOGGING)
    (repo / "notes.txt").write_text("mine")
    assert run(repo) == 2
    assert "clean worktree" in capsys.readouterr().err
    assert (repo / "notes.txt").read_text() == "mine"
    assert LOGGING in (repo / "src/shop/payments.py").read_text()


def test_run_ignores_acceptances_the_agent_writes(repo, monkeypatch, tmp_path, capsys):
    payments = repo / "src/shop/payments.py"
    edit(payments, LOGGING, "")
    _, report = check_json(repo, capsys)
    mark = next(f["fingerprint"] for f in report["findings"] if f["code"] == "call_removed")
    git(repo, "checkout", "src/shop/payments.py")
    accept = f'[[accept]]\ncode = "call_removed"\nfingerprint = "{mark}"\nreason = "fine"\n'
    fake_agent(monkeypatch, tmp_path, DROP_LOGGING + f"Path('guardian.toml').write_text({accept!r})")
    assert run(repo) == 2
    codes = {p["code"]: p["action"] for p in record(repo)["attempts"][0]["problems"]}
    assert codes == {"call_removed": "feedback", "policy_weakened": "deny"}


def test_run_does_not_blame_agent_for_existing_problems(repo, monkeypatch, tmp_path):
    (repo / "src/shop/legacy.py").write_text("import os\n")  # Ruff F401 before the agent starts
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "legacy")
    fake_agent(monkeypatch, tmp_path, "pass")
    assert run(repo) == 0
