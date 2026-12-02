"""Run Codex with an explicit regression gate; never commit or discard changes."""

import subprocess
import sys

from guardian.repair import repair
from guardian.repair_verify import verify
from guardian.snapshot import repository_root


def _git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args])


def _banner(message, color):
    use_color = sys.stdout.isatty()
    print(f'\033[{color}m{message}\033[0m' if use_color else message, flush=True)


def run(repo, prompt, verifier, timeout):
    root = repository_root(repo)
    if not prompt.strip() or timeout <= 0:
        raise ValueError('Expected a prompt and positive timeout')
    if _git(root, 'status', '--porcelain', '--untracked-files=all'):
        raise ValueError('Run requires a clean worktree; commit or stash your changes first')
    base = _git(root, 'rev-parse', 'HEAD').decode().strip()
    if verify(root, {}, verifier, timeout) != 0:
        raise ValueError('Baseline verification failed; Codex was not started')
    result = subprocess.run(
        ['codex', 'exec', '--sandbox', 'workspace-write', '--ephemeral', prompt + '\nDo not commit or modify verification tests.'],
        cwd=root, check=False,
    )
    if result.returncode:
        print('Codex failed; changes retained for inspection')
        return 2
    if _git(root, 'rev-parse', 'HEAD').decode().strip() != base:
        raise ValueError('HEAD changed during Codex execution; review manually')
    status = verify(root, {}, verifier, timeout)
    if status == 0:
        print('Verification passed; changes retained for review')
        return 0
    if status != 1:
        raise ValueError('Verification inconclusive; changes retained for review')
    _banner('YOU SHALL NOT PASS!', '1;31')
    repair(root, base, True, auto=True, verifier=verifier, timeout=timeout)
    if verify(root, {}, verifier, timeout) == 0:
        _banner('REGRESSION NEUTRALIZED', '1;32')
        return 0
    print('Regression unresolved; changes retained for review')
    return 1
