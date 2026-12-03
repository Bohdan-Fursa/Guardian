"""Claude Code adapter: the supervision loop of `guardian run`, driven by Claude Code hooks.

- SessionStart fixes the starting state of the worktree (uncommitted user changes included).
- PostToolUse gives early feedback on problems in the file just edited, each once.
- Stop judges the whole session's change; problems keep Claude working, within a bounded
  number of correction rounds per prompt, and only while it makes progress.
- UserPromptSubmit gives each new prompt its own correction budget.

The analysis, policy and feedback are those of the core; hooks only carry them. Hooks are
written to the project's `.claude/settings.local.json`, never to user-wide settings.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from guardian.evaluation import evaluate, identity
from guardian.feedback import RULES, describe, failing, progress, render
from guardian.repair_verify import verify
from guardian.runner import baseline_problems, review
from guardian.snapshot import repository_root

SETTINGS = ".claude/settings.local.json"
EDIT_TOOLS = "Edit|Write|MultiEdit|NotebookEdit"
EVENTS = {"SessionStart": "session-start", "UserPromptSubmit": "user-prompt-submit",
          "PostToolUse": "post-tool-use", "Stop": "stop"}
MARK = "guardian.cli hook "  # identifies Guardian's entries among the user's hooks


def _git(root, *args, env=None):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True, env=env).stdout.strip()


def capture(root: Path) -> str:
    """A commit object holding the worktree as it is now, tracked and untracked files alike.

    Built with a private index, so the user's index, branches and files stay untouched."""
    with tempfile.TemporaryDirectory(prefix="guardian-index-") as directory:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(directory) / "index"),
               "GIT_AUTHOR_NAME": "Guardian", "GIT_AUTHOR_EMAIL": "guardian@localhost",
               "GIT_COMMITTER_NAME": "Guardian", "GIT_COMMITTER_EMAIL": "guardian@localhost"}
        _git(root, "add", "-A", env=env)
        tree = _git(root, "write-tree", env=env)
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "-q", "--verify", "HEAD"],
                              check=False, capture_output=True, text=True).stdout.strip()
        parent = ["-p", head] if head else []
        return _git(root, "commit-tree", tree, *parent, "-m", "Guardian session baseline", env=env)


class _State:
    """Per-session record in the Git directory: baseline, known problems, correction rounds."""

    def __init__(self, root: Path, session: str):
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", session or "default")
        self.path = root / _git(root, "rev-parse", "--git-path", f"guardian/hooks/{name}.json")
        self.data = json.loads(self.path.read_text()) if self.path.is_file() else None

    def start(self, root: Path, verifier: str | None, timeout: int) -> None:
        base = capture(root)
        known = [list(key) for key in baseline_problems(root, base)]
        # Failing verification at the start (the user's work in progress) is not Claude's doing.
        verified = verify(root, {}, verifier, timeout) == 0 if verifier else True
        self.data = {"base": base, "known": known, "verified": verified, "reported": [],
                     "rounds": 0, "last": None, "last_status": None}
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2) + "\n")

    def keys(self, name: str) -> set[tuple]:
        return {tuple(key) for key in self.data[name] or ()}


def _relative(root: Path, payload: dict) -> str | None:
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not path:
        return None
    path = Path(path)
    try:
        return (path if path.is_absolute() else root / path).resolve().relative_to(
            root.resolve()).as_posix()
    except ValueError:
        return None  # outside the repository


def respond(event: str, payload: dict, *, verifier: str | None = None, timeout: int = 60,
            retries: int = 3, repairs: bool = True) -> dict | None:
    """The hook's JSON answer to Claude Code, or None for no output."""
    root = repository_root(Path(payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR", ".")))
    state = _State(root, payload.get("session_id", ""))
    if state.data is None or (event == "session-start" and payload.get("source") == "startup"):
        state.start(root, verifier, timeout)
    base, known = state.data["base"], state.keys("known")
    if not state.data["verified"]:
        verifier = None  # verification already failed before Claude changed anything

    if event == "session-start":
        answer = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": (
            "Guardian supervises this session: your changes are compared with the project as it "
            "is now, and problems they introduce are reported back to you. " + RULES)}}
        if not state.data["verified"]:
            answer["systemMessage"] = ("Guardian: the verification command already fails before "
                                       "Claude starts; only structural checks will apply.")
        return answer

    if event == "user-prompt-submit":
        state.data.update(rounds=0, last=None, last_status=None)
        state.save()
        return None

    if event == "post-tool-use":
        path = _relative(root, payload)
        if path is None:
            return None
        reported = state.keys("reported")
        problems = tuple(d for d in failing(evaluate(root, base, agent=True)[3], known)
                         if d.finding.path == path and identity(d.finding) not in reported)
        if not problems:
            return None
        state.data["reported"] += [list(identity(d.finding)) for d in problems]
        state.save()
        reason = "\n".join([f"Guardian early check of {path}:", *describe(problems),
                            "Address these now, or explain why they are intended."])
        return {"decision": "block", "reason": reason}

    if event != "stop":
        raise ValueError(f"Unknown hook event: {event}")
    status, repaired, problems = review(root, base, known, verifier, timeout, repairs=repairs)
    if status not in (0, 1):
        return {"systemMessage": "Guardian: verification inconclusive; review the changes."}
    if status == 0 and not problems:
        return None
    current = {identity(d.finding) for d in problems}
    previous = state.keys("last") if state.data["last"] is not None else None
    change = progress(previous, current) if previous is not None else None
    stalled = change is not None and not change["resolved"] and not change["new"] \
        and status == state.data["last_status"]
    if state.data["rounds"] >= retries or stalled:
        why = "no progress on the feedback" if stalled else f"{retries} correction rounds"
        summary = "\n".join([f"Guardian: problems remain after {why}; review before committing.",
                             *describe(problems)])
        return {"systemMessage": summary}
    state.data.update(rounds=state.data["rounds"] + 1, last=[list(k) for k in current],
                      last_status=status)
    state.save()
    reason = render(None, state.data["rounds"], retries + 1, problems, status == 1, change,
                    repaired)
    return {"decision": "block", "reason": reason}


def hook(event: str, **options) -> int:
    """Entry point for a hook command: JSON from stdin, JSON answer on stdout.

    Everything else Guardian or the verification command prints goes to stderr, which Claude
    Code ignores on success, so stdout stays valid JSON."""
    answer_stream = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    try:
        answer = respond(event, json.load(sys.stdin), **options)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Guardian hook failed: {exc}", file=sys.stderr)
        return 1  # a non-blocking error: Claude Code shows it and carries on
    if answer:
        answer_stream.write(json.dumps(answer))
    answer_stream.flush()
    return 0


def _ours(group: dict) -> bool:
    return any(MARK in h.get("command", "") for h in group.get("hooks", []))


def install(root: Path, *, verifier: str | None, timeout: int, retries: int,
            repairs: bool) -> Path:
    """Add Guardian's hooks to the project's local Claude Code settings, keeping everything else
    in that file; return its path."""
    path = root / SETTINGS
    settings = _load(path)
    options = ["--timeout", str(timeout), "--retries", str(retries)]
    options += ["--verify", verifier] if verifier else []
    options += [] if repairs else ["--no-repair"]
    hooks = settings.setdefault("hooks", {})
    for event, name in EVENTS.items():
        command = shlex.join([sys.executable, "-m", "guardian.cli", "hook", name, *options])
        # Stop may run the verification command several times (repair included); session
        # start runs it once to know whether it passed before Claude changed anything.
        limit = {"Stop": 6 * timeout + 120, "SessionStart": timeout + 120}.get(event, 120)
        handler = {"type": "command", "command": command, "timeout": limit}
        group = {"matcher": EDIT_TOOLS, "hooks": [handler]} if event == "PostToolUse" \
            else {"hooks": [handler]}
        hooks[event] = [g for g in hooks.get(event, []) if not _ours(g)] + [group]
    _write(path, settings)
    # Keep the local settings file out of the change Guardian and Git see.
    if subprocess.run(["git", "-C", str(root), "check-ignore", "-q", SETTINGS],
                      check=False).returncode:
        exclude = root / _git(root, "rev-parse", "--git-path", "info/exclude")
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a") as stream:
            stream.write(f"\n{SETTINGS}\n")
    return path


def uninstall(root: Path) -> Path:
    path = root / SETTINGS
    settings = _load(path)
    hooks = settings.get("hooks", {})
    for event in EVENTS:
        kept = [g for g in hooks.get(event, []) if not _ours(g)]
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event, None)
    if not hooks:
        settings.pop("hooks", None)
    _write(path, settings)
    return path


def _load(path: Path) -> dict:
    if not path.is_file():
        return {}
    settings = json.loads(path.read_text())
    if not isinstance(settings, dict):
        # Bad file content, reported like other invalid input (the CLI reports ValueError).
        raise ValueError(f"{path} is not a JSON object; refusing to change it")  # noqa: TRY004
    return settings


def _write(path: Path, settings: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n")
