"""The corpus shop project as a real Git repository, shared by the end-to-end tests."""

import shutil
import subprocess
from pathlib import Path

import pytest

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


PRICE_GUARD = '    if item.price < 0:\n        raise ValueError("price must not be negative")\n'
QUANTITY_GUARD = '    if item.quantity <= 0:\n        raise ValueError("quantity must be positive")\n'
LOGGING = '    log.info("charged %s", receipt)\n'
