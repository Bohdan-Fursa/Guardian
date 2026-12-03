"""Repository policy: what each finding means and what Guardian does about it."""

import tomllib
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from guardian.architecture import ForbiddenDependency
from guardian.model import Finding

# code -> (kind, axis, report area); dict order is the report order.
# kind: "degradation" is judged by policy; "incomplete" means analysis coverage is missing.
CODES = {
    "parse_issue": ("incomplete", None, "Python parsing"),
    "clone": ("degradation", "entropy", "Duplicate growth"),
    "cycle": ("degradation", "entropy", "New dependency cycles"),
    "removed_symbol": ("degradation", "integrity", "Removed imported symbols"),
    "invalid_call": ("degradation", "integrity", "Direct call signatures"),
    "removed_test": ("degradation", "integrity", "Test integrity"),
    "weakened_assertion": ("degradation", "integrity", "Test integrity"),
    "disabled_test": ("degradation", "integrity", "Test integrity"),
    "implementation_stub": ("degradation", "integrity", "Implementation integrity"),
    "validation_removed": ("degradation", "integrity", "Implementation integrity"),
    "branch_removed": ("degradation", "integrity", "Implementation integrity"),
    "exception_suppressed": ("degradation", "integrity", "Implementation integrity"),
    "call_removed": ("degradation", "integrity", "Implementation integrity"),
    "control_bypass": ("degradation", "integrity", "Implementation integrity"),
    "control_restricted": ("degradation", "integrity", "Implementation integrity"),
    "function_growth": ("degradation", "entropy", "Growth control"),
    "complexity_growth": ("degradation", "entropy", "Growth control"),
    "nesting_growth": ("degradation", "entropy", "Growth control"),
    "module_growth": ("degradation", "entropy", "Growth control"),
    "dependency_growth": ("degradation", "entropy", "Growth control"),
    "config_weakened": ("degradation", "integrity", "Quality gates"),
    "config_unreadable": ("incomplete", None, "Quality gates"),
    "forbidden_dependency": ("degradation", "entropy", "Architecture policy"),
    "behavior_changed": ("degradation", "integrity", "Behavioral verification"),
    "behavior_matched": ("info", None, "Behavioral verification"),
    "behavior_coverage": ("info", None, "Behavioral verification"),
    "lint": ("degradation", "integrity", "Ruff (worktree)"),
    "lint_unavailable": ("incomplete", None, "Ruff (worktree)"),
    "accept_unused": ("info", None, None),  # policy housekeeping, not an analysis area
}
DEGRADATIONS = tuple(code for code, (kind, _, _) in CODES.items() if kind == "degradation")

# allow: hidden; report: shown only; feedback: must be addressed; deny: hard stop.
ACTIONS = ("allow", "report", "feedback", "deny")
FAILING = ("feedback", "deny")
# An explicit architecture rule is the owner's decision; everything else asks for a fix.
DEFAULT_ACTIONS = {"forbidden_dependency": "deny"}
LABELS = {"allow": None, "report": "REPORT", "feedback": "RISK", "deny": "BLOCK",
          "accepted": "ACCEPTED"}


@dataclass(frozen=True)
class Decision:
    finding: Finding
    action: str
    reason: str | None = None

    @property
    def kind(self) -> str:
        return CODES[self.finding.code][0]

    @property
    def label(self) -> str | None:
        if self.kind == "incomplete":
            return "UNKNOWN"
        if self.kind == "info":
            return "INFO"
        return LABELS[self.action]

    @property
    def failing(self) -> bool:
        return self.kind == "degradation" and self.action in FAILING

    def as_dict(self) -> dict:
        kind, axis, area = CODES[self.finding.code]
        return {
            "code": self.finding.code, "kind": kind, "axis": axis, "area": area,
            "action": self.action, "message": self.finding.message, "path": self.finding.path,
            "entity": self.finding.entity, "reason": self.reason,
        }


@dataclass(frozen=True)
class Accept:
    """A degradation the owner accepted, with the reason; it stays visible in reports."""

    code: str
    path: str
    reason: str
    entity: str | None = None

    def matches(self, finding: Finding) -> bool:
        return (finding.code, finding.path) == (self.code, self.path) and (
            self.entity is None or finding.entity == self.entity
        )


@dataclass(frozen=True)
class Policy:
    forbid: tuple[ForbiddenDependency, ...] = ()
    actions: tuple[tuple[str, str], ...] = ()  # (code pattern, action) in file order
    accept: tuple[Accept, ...] = ()

    def action(self, code: str) -> str:
        exact = dict(self.actions).get(code)
        if exact:
            return exact
        pattern = next((action for pattern, action in self.actions if fnmatchcase(code, pattern)),
                       None)
        return pattern or DEFAULT_ACTIONS.get(code, "feedback")

    def decide(self, findings: tuple[Finding, ...]) -> tuple[Decision, ...]:
        decisions, used = [], set()
        for finding in findings:
            if CODES[finding.code][0] != "degradation":
                decisions.append(Decision(finding, "report"))
                continue
            accepted = next((entry for entry in self.accept if entry.matches(finding)), None)
            if accepted:
                used.add(accepted)
                decisions.append(Decision(finding, "accepted", accepted.reason))
            else:
                decisions.append(Decision(finding, self.action(finding.code)))
        for entry in self.accept:
            if entry not in used:
                where = f"{entry.path}::{entry.entity}" if entry.entity else entry.path
                message = f"accept entry no longer matches a finding, remove it: {entry.code} {where}"
                decisions.append(Decision(Finding("accept_unused", message, entry.path), "report"))
        return tuple(decisions)


def verdict(decisions: tuple[Decision, ...]) -> tuple[str, bool]:
    """Overall verdict and whether the analysis covered everything."""
    incomplete = any(d.kind == "incomplete" for d in decisions)
    actions = {d.action for d in decisions if d.kind == "degradation"}
    if "deny" in actions:
        return "BLOCK", incomplete
    if "feedback" in actions:
        return "RISK", incomplete
    return ("UNKNOWN" if incomplete else "PASS"), incomplete


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def load_policy(root: Path) -> Policy:
    path = root / "guardian.toml"
    if not path.exists():
        return Policy()
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    if set(data) - {"forbid", "policy", "accept"} or not all(
        isinstance(data.get(key, []), list) for key in ("forbid", "accept")
    ) or not isinstance(data.get("policy", {}), dict):
        raise ValueError("Invalid guardian.toml policy")
    rules = []
    for rule in data.get("forbid", []):
        if not isinstance(rule, dict) or set(rule) != {"source", "target"}:
            raise ValueError("Each forbid rule requires source and target")
        if not all(_text(v) for v in rule.values()):
            raise ValueError("Policy patterns must be nonempty strings")
        rules.append(ForbiddenDependency(**rule))
    actions = []
    for pattern, action in data.get("policy", {}).items():
        if action not in ACTIONS:
            raise ValueError(f"Unknown policy action {action!r}; expected one of {ACTIONS}")
        if not any(fnmatchcase(code, pattern) for code in DEGRADATIONS):
            raise ValueError(f"Policy pattern {pattern!r} matches no degradation code")
        actions.append((pattern, action))
    accepted = []
    for entry in data.get("accept", []):
        if (
            not isinstance(entry, dict)
            or not {"code", "path", "reason"} <= set(entry) <= {"code", "path", "entity", "reason"}
            or not all(_text(v) for v in entry.values())
        ):
            raise ValueError("Each accept entry requires nonempty code, path and reason")
        if entry["code"] not in DEGRADATIONS:
            raise ValueError(f"Accept entry names unknown degradation code {entry['code']!r}")
        accepted.append(Accept(**entry))
    return Policy(tuple(rules), tuple(actions), tuple(accepted))
