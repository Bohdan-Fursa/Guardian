"""One judgement of a change against its baseline revision, shared by `check` and `run`."""

from dataclasses import replace
from pathlib import Path

from guardian.architecture import ForbiddenDependency
from guardian.config_integrity import gate_texts
from guardian.engine import analyze
from guardian.lint import lint_worktree
from guardian.model import Finding, RepositorySnapshot
from guardian.policy import LINE_NUMBER, POLICY, Decision, Policy, parse_policy
from guardian.snapshot import snapshot_revision, snapshot_worktree


def evaluate(
    root: Path,
    base: str,
    target: str | None = None,
    *,
    forbid: tuple[ForbiddenDependency, ...] = (),
    agent: bool = False,
) -> tuple[RepositorySnapshot, RepositorySnapshot, Policy, tuple[Decision, ...]]:
    """Decisions on `target` (default: the worktree) under the baseline's policy.

    Rules always come from the trusted baseline. For a reviewed change acceptances come from
    the change itself (adding one is reported as policy weakening); an agent may neither add
    acceptances nor loosen the policy at all.
    """
    before = snapshot_revision(root, base)
    after = snapshot_revision(root, target) if target else snapshot_worktree(root)
    config = (gate_texts(root, base), gate_texts(root, target))
    policy = parse_policy(config[0].get(POLICY))
    if not agent:
        try:
            proposed = parse_policy(config[1].get(POLICY)).accept
        except ValueError:
            proposed = ()  # the unreadable policy is reported as policy_unreadable
        policy = replace(policy, accept=proposed)
    policy = replace(policy, forbid=policy.forbid + forbid)
    findings = analyze(before, after, policy.forbid, config=config)
    # Ruff checks the whole current worktree, not a historical revision.
    findings += (
        (Finding("lint_unavailable", "Ruff revision analysis not supported"),)
        if target
        else lint_worktree(root, after)
    )
    decisions = policy.decide(findings, after)
    if agent:
        decisions = tuple(replace(d, action="deny") if d.finding.code == "policy_weakened" else d
                          for d in decisions)
    return before, after, policy, decisions


def identity(finding: Finding) -> tuple:
    """What a finding is about, stable while the code it points at is being edited."""
    detail = None if finding.entity else LINE_NUMBER.sub("", finding.message)
    return finding.code, finding.path, finding.entity, detail
