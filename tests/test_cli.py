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


def fake_agent(monkeypatch, tmp_path: Path, body: str) -> None:
    """Register an agent that applies a scripted change to the repository it runs in."""
    script = tmp_path / "agent.py"
    script.write_text("from pathlib import Path\n" + body)
    monkeypatch.setitem(runner.AGENTS, "fake", lambda task: [sys.executable, str(script)])


def run(repo: Path) -> int:
    verify = f"{sys.executable} -m pytest -q -p no:cacheprovider"
    return main(["--repo", str(repo), "run", "fake", "--retries", "0", "--verify", verify, "task"])


def test_run_repairs_regression_introduced_by_agent(repo, monkeypatch, tmp_path):
    fake_agent(monkeypatch, tmp_path, (
        "path = Path('src/shop/inventory.py')\n"
        f"path.write_text(path.read_text().replace({GUARD!r}, ''))\n"
    ))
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
