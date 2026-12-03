"""Supervise a coding agent: fix the starting state, judge every attempt against it, give the
agent explained feedback and a bounded number of chances to correct itself.

Guardian never discards work: the worktree must start clean, and the agent's changes are always
left in place for review. The only edit Guardian makes itself is a repair that restores removed
safeguards and is proven by the verification command; it can be switched off.
"""

import json
import os
import signal
import subprocess
import sys
import time
from hashlib import sha256

from guardian.evaluation import evaluate, identity
from guardian.feedback import failing, progress, render
from guardian.repair import repair
from guardian.repair_verify import verify
from guardian.snapshot import repository_files, repository_root

AGENTS = {
    'codex': lambda task: [
        'codex', 'exec', '--sandbox', 'workspace-write', '--ephemeral', task],
    'claude': lambda task: [
        'claude', '-p', task, '--permission-mode', 'acceptEdits'],
}


def _git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args]).decode().strip()


def _banner(message, color):
    use_color = sys.stdout.isatty()
    print(f'\033[{color}m{message}\033[0m' if use_color else message, flush=True)


def _state(root):
    """Digest of the worktree content Guardian judges, to tell whether an attempt changed it."""
    digest = sha256()
    for name in sorted(repository_files(root)):
        path = root / name
        digest.update(name.encode() + b'\0')
        digest.update(path.read_bytes() if path.is_file() and not path.is_symlink() else b'-')
    return digest.hexdigest()


def _agent(command, root, timeout):
    """Exit code of the agent, or None when it ran out of time (its process group is stopped)."""
    process = subprocess.Popen(command, cwd=root, start_new_session=True)
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        return None


class _Session:
    """The run record in the Git directory (outside the worktree) and the lock against a second
    supervisor on the same repository."""

    def __init__(self, root, record):
        self.directory = root / _git(root, 'rev-parse', '--git-path', 'guardian')
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = self.directory / 'run.lock'
        try:
            self.lock.touch(exist_ok=False)
        except FileExistsError:
            raise ValueError(f'Another Guardian run is active (remove {self.lock} if not)') from None
        self.record = record

    def save(self, **fields):
        self.record.update(fields)
        (self.directory / 'run.json').write_text(json.dumps(self.record, indent=2) + '\n')

    def close(self):
        self.lock.unlink(missing_ok=True)


def run(repo, prompt, verifier, timeout, *, retries=3, agent='codex', agent_timeout=1800,
        repairs=True):
    if agent not in AGENTS:
        raise ValueError(f'Unknown agent: {agent}')
    root = repository_root(repo)
    if not prompt.strip() or timeout <= 0 or agent_timeout <= 0 or not 0 <= retries <= 3:
        raise ValueError('Expected a prompt, positive timeouts and 0–3 retries')
    if _git(root, 'status', '--porcelain', '--untracked-files=all'):
        raise ValueError('Run requires a clean worktree; commit or stash your changes first')
    base = _git(root, 'rev-parse', 'HEAD')
    session = _Session(root, {'base': base, 'agent': agent, 'prompt': prompt,
                              'started': time.strftime('%Y-%m-%dT%H:%M:%S'), 'attempts': []})
    try:
        return _supervise(root, base, session, prompt, verifier, timeout, retries, agent,
                          agent_timeout, repairs)
    finally:
        session.close()


def baseline_problems(root, base):
    """Problems present before the agent starts (only whole-worktree lint can have any): they
    are not the agent's to fix."""
    return {identity(d.finding) for d in failing(evaluate(root, base, agent=True)[3], set())}


def review(root, base, known, verifier, timeout, *, repairs=True):
    """One judgement of the agent's work so far: (verification status, whether Guardian repaired
    something, problems the agent must address). Without a verifier the status is 0."""
    status = verify(root, {}, verifier, timeout) if verifier else 0
    repaired = False
    if status == 1 and repairs:
        _banner('YOU SHALL NOT PASS!', '1;31')
        before_repair = _state(root)
        repair(root, base, True, auto=True, verifier=verifier, timeout=timeout)
        repaired = _state(root) != before_repair
        status = verify(root, {}, verifier, timeout)
        if repaired and status == 0:
            _banner('REGRESSION NEUTRALIZED', '1;32')
    if status not in (0, 1):
        return status, repaired, ()
    return status, repaired, failing(evaluate(root, base, agent=True)[3], known)


def _supervise(root, base, session, prompt, verifier, timeout, retries, agent, agent_timeout,
               repairs):
    if verify(root, {}, verifier, timeout) != 0:
        raise ValueError('Baseline verification failed; agent was not started')
    known = baseline_problems(root, base)
    session.save()
    task = prompt + '\n\nDo not commit. Do not change tests, quality gates or guardian.toml ' \
        'unless the task asks for it.'
    previous, state, last, outcome = None, _state(root), None, None
    for attempt in range(1, retries + 2):
        code = _agent(AGENTS[agent](task), root, agent_timeout)
        if _git(root, 'rev-parse', 'HEAD') != base:
            outcome = (2, 'HEAD changed during agent execution; review manually')
            break
        if code is None or code:
            reason = 'timed out' if code is None else f'failed (exit {code})'
            outcome = (2, f'{agent} {reason}; changes retained for inspection')
            break
        status, repaired, problems = review(root, base, known, verifier, timeout,
                                            repairs=repairs)
        if status not in (0, 1):
            outcome = (2, 'Verification inconclusive; changes retained for review')
            break
        current = {identity(d.finding) for d in problems}
        change = progress(previous, current) if previous is not None else None
        new_state = _state(root)
        session.record['attempts'].append({
            'attempt': attempt, 'verification': status, 'repaired': repaired,
            'problems': [d.as_dict() for d in problems], 'progress': change})
        session.save()
        for d in problems:
            print(f'{d.label} — {d.finding.message}')
        if status == 0 and not problems:
            outcome = (0, 'Verification passed, no degradation found; changes retained')
            break
        if attempt > retries:
            break
        # Another round only helps when the agent is moving: an attempt that changed nothing,
        # or changed code without resolving or introducing anything, will not converge.
        unchanged = change and not change['resolved'] and not change['new'] and status == last
        if attempt > 1 and (new_state == state or unchanged):
            outcome = (2, 'Agent made no progress on the feedback; changes retained for review')
            break
        previous, state, last = current, new_state, status
        print(f'Guardian feedback {attempt}/{retries}', flush=True)
        task = render(prompt, attempt, retries + 1, problems, status == 1, change, repaired)
    if outcome is None:
        outcome = ((1, 'Regression unresolved; changes retained for review') if status == 1 else
                   (2, 'Problems remain after the last attempt; manual review required'))
    code, message = outcome
    if code == 1:
        _banner('YOU SHALL NOT PASS!', '1;31')
    print(message)
    session.save(outcome=message, exit=code, finished=time.strftime('%Y-%m-%dT%H:%M:%S'))
    print(f'Run record: {session.directory / "run.json"}')
    return code
