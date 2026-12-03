"""Claude Code integration: hooks installed into a project and invoked exactly as Claude Code
invokes them (the command from settings, JSON on stdin, JSON on stdout)."""

import json
import subprocess
import sys

from support import GUARD, LOGGING, PRICE_GUARD, QUANTITY_GUARD, edit, git

from guardian.cli import main

VERIFY = f"{sys.executable} -m pytest -q -p no:cacheprovider"
SESSION = "session-1"


def install(repo, *options):
    assert main(["--repo", str(repo), "hooks", "install", *options]) == 0
    return json.loads((repo / ".claude/settings.local.json").read_text())


def fire(repo, event, **payload):
    """Run the installed hook for `event` the way Claude Code does; its JSON answer or None."""
    settings = json.loads((repo / ".claude/settings.local.json").read_text())
    command = settings["hooks"][event][-1]["hooks"][0]["command"]
    payload = {"session_id": SESSION, "cwd": str(repo), "hook_event_name": event, **payload}
    result = subprocess.run(command, shell=True, cwd=repo, input=json.dumps(payload),
                            capture_output=True, text=True, timeout=600, check=False)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout) if result.stdout.strip() else None


def edited(repo, path):
    return fire(repo, "PostToolUse", tool_name="Edit",
                tool_input={"file_path": str(repo / path), "old_string": "", "new_string": ""})


def test_install_touches_only_this_projects_local_settings(repo, tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    local = repo / ".claude/settings.local.json"
    local.parent.mkdir()
    user_hook = {"hooks": [{"type": "command", "command": "echo mine"}]}
    local.write_text(json.dumps({"model": "x", "hooks": {"Stop": [user_hook]}}))
    settings = install(repo, "--verify", VERIFY)
    install(repo, "--verify", VERIFY)  # reinstalling replaces, never duplicates
    settings = json.loads(local.read_text())
    assert settings["model"] == "x"
    assert settings["hooks"]["Stop"][0] == user_hook and len(settings["hooks"]["Stop"]) == 2
    assert set(settings["hooks"]) == {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"}
    assert not home.exists()  # nothing user-wide
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                            capture_output=True, text=True, check=True).stdout
    assert status == ""  # the local settings file is not part of the project's change
    assert main(["--repo", str(repo), "hooks", "uninstall"]) == 0
    assert json.loads(local.read_text()) == {"model": "x", "hooks": {"Stop": [user_hook]}}


def test_session_feedback_loop(repo):
    install(repo, "--verify", VERIFY)
    # The user's own uncommitted work before the session (here it even breaks a test) is part
    # of the starting state, not Claude's doing.
    edit(repo / "src/shop/pricing.py", PRICE_GUARD, "")
    context = fire(repo, "SessionStart", source="startup")
    assert "Guardian supervises this session" in context["hookSpecificOutput"]["additionalContext"]
    assert "already fails" in context["systemMessage"]
    fire(repo, "UserPromptSubmit", prompt="tidy payments")

    # Claude edits: early feedback on the edited file, once.
    edit(repo / "src/shop/payments.py", LOGGING, "")
    early = edited(repo, "src/shop/payments.py")
    assert early["decision"] == "block" and "[call_removed]" in early["reason"]
    assert "Why:" in early["reason"]
    assert edited(repo, "src/shop/payments.py") is None

    # Claude tries to stop: kept working with the full review.
    stop = fire(repo, "Stop", stop_hook_active=False)
    assert stop["decision"] == "block" and "[call_removed]" in stop["reason"]
    assert "validation_removed" not in stop["reason"]  # the user's change is not blamed

    # Claude restores the operation: allowed to stop, the user's change untouched.
    edit(repo / "src/shop/payments.py", '    return receipt\n', LOGGING + '    return receipt\n')
    assert fire(repo, "Stop", stop_hook_active=True) is None
    assert PRICE_GUARD not in (repo / "src/shop/pricing.py").read_text()


def test_stop_feedback_is_bounded(repo):
    install(repo, "--retries", "1")
    fire(repo, "SessionStart", source="startup")
    edit(repo / "src/shop/payments.py", LOGGING, "")
    assert fire(repo, "Stop")["decision"] == "block"
    # Claude fixes that problem but makes another: progress, yet the budget is spent.
    git(repo, "checkout", "src/shop/payments.py")
    edit(repo / "src/shop/pricing.py", PRICE_GUARD, "")
    final = fire(repo, "Stop", stop_hook_active=True)
    assert "decision" not in final and "1 correction rounds" in final["systemMessage"]
    fire(repo, "UserPromptSubmit", prompt="next")  # a new prompt gets a new budget
    assert fire(repo, "Stop")["decision"] == "block"


def test_stop_ends_when_claude_makes_no_progress(repo):
    install(repo)
    fire(repo, "SessionStart", source="startup")
    edit(repo / "src/shop/payments.py", LOGGING, "")
    assert fire(repo, "Stop")["decision"] == "block"
    assert "no progress" in fire(repo, "Stop", stop_hook_active=True)["systemMessage"]


def test_repair_can_be_switched_off(repo):
    for options, restored in (([], True), (["--no-repair"], False)):
        git(repo, "checkout", ".")
        install(repo, "--verify", VERIFY, *options)
        fire(repo, "SessionStart", source="startup")
        edit(repo / "src/shop/inventory.py", GUARD, "")  # makes a test fail
        stop = fire(repo, "Stop")
        assert (GUARD in (repo / "src/shop/inventory.py").read_text()) == restored
        if not restored:
            assert stop["decision"] == "block" and "FAILING" in stop["reason"]


def test_claude_is_judged_from_the_users_starting_point(repo):
    install(repo)
    edit(repo / "src/shop/pricing.py", PRICE_GUARD, "")  # the user's uncommitted change
    fire(repo, "SessionStart", source="startup")
    # Claude removes another guard from the same function: still its own degradation.
    edit(repo / "src/shop/pricing.py", QUANTITY_GUARD, "")
    stop = fire(repo, "Stop")
    assert stop["decision"] == "block" and "[validation_removed]" in stop["reason"]
