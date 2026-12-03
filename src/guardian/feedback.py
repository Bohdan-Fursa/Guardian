"""Feedback for a coding agent: what is wrong with its changes, why it matters, what to do.

Plain text only, so any agent that takes a prompt can receive it.
"""

from guardian.evaluation import identity
from guardian.policy import Decision

# code -> (why it matters, what to do about it)
GUIDANCE = {
    "removed_test": ("a test that protected existing behavior no longer exists",
                     "restore the test; if the behavior it tested was removed on purpose, say so"),
    "weakened_assertion": ("a test now checks less than before, so regressions can pass it",
                           "restore the exact assertion instead of loosening or bypassing it"),
    "disabled_test": ("a skipped test no longer protects anything",
                      "make the code pass the test instead of skipping it"),
    "implementation_stub": ("a working implementation was replaced by a placeholder",
                            "restore or complete the implementation"),
    "validation_removed": ("a check that rejected invalid input or state is gone",
                           "keep the check, or move it where it still runs for every caller"),
    "branch_removed": ("handling of a case existing code covered was dropped",
                       "keep handling that case unless it is provably impossible"),
    "exception_suppressed": ("errors are now swallowed silently",
                             "handle the specific error, or let it propagate"),
    "call_removed": ("an operation the code performed before no longer happens",
                     "make sure the operation still happens, directly or in a helper"),
    "control_bypass": ("a new early exit lets existing work be skipped",
                       "make sure the skipped operations still run where they must"),
    "control_restricted": ("existing operations now run only under new conditions",
                           "check that every case still reaches them"),
    "behavior_changed": ("the function returns different results for the same inputs",
                         "restore the previous behavior unless the task asks for the change"),
    "removed_symbol": ("a name other modules import no longer exists",
                       "keep the name or update every importer"),
    "invalid_call": ("a call no longer matches the signature of the function it calls",
                     "fix the call or the signature"),
    "config_weakened": ("a quality gate (test selection, coverage, lint, CI step) was loosened",
                        "revert the gate change and fix the code instead"),
    "policy_weakened": ("the agent changed the Guardian policy it is judged by",
                        "revert guardian.toml; policy changes are the user's decision"),
    "lint": ("the linter reports a new problem", "fix the reported problem"),
    "clone": ("code duplicates an existing implementation",
              "reuse or extend the existing function instead of copying it"),
    "dead_code": ("code was added or left behind that nothing uses",
                  "use it or remove it"),
    "needless_abstraction": ("a new layer only forwards to existing code",
                             "call the existing code directly"),
    "responsibility_added": ("a module took on an unrelated responsibility",
                             "put the new code in a module of its own or where it belongs"),
    "layer_violation": ("a foundational module now depends on a higher-level one",
                        "invert the dependency or move the code"),
    "forbidden_dependency": ("an import violates an explicit architecture rule",
                             "remove the dependency"),
    "cycle": ("a new import cycle ties modules together", "break the cycle"),
}
GROWTH = ("code grew in size or complexity much faster than the task needs",
          "split the work into focused functions or modules")


def progress(previous: set[tuple], current: set[tuple]) -> dict[str, int]:
    return {"resolved": len(previous - current), "remaining": len(previous & current),
            "new": len(current - previous)}


def describe(problems: tuple[Decision, ...]) -> list[str]:
    """Each problem with why it matters and what to do."""
    lines = []
    for number, decision in enumerate(problems, 1):
        code = decision.finding.code
        why, fix = GUIDANCE.get(code, GROWTH if code.endswith("_growth") else ("", ""))
        lines.append(f"{number}. [{code}] {decision.finding.message}")
        if why:
            lines.append(f"   Why: {why}.\n   Fix: {fix}.")
    return lines


RULES = ("Fix genuine problems and keep the useful part of your work. Do not edit tests, "
         "quality gates or guardian.toml to silence findings, and do not commit. If a finding "
         "is a deliberate and justified consequence of the task, leave it and explain why.")


def render(prompt: str | None, attempt: int, attempts: int, problems: tuple[Decision, ...],
           tests_failing: bool, change: dict[str, int] | None, repaired: bool) -> str:
    lines = [f"Original task:\n{prompt}\n"] if prompt else []
    lines += [
        (f"Guardian review of your changes against the starting state "
         f"(after attempt {attempt} of {attempts}). This is diagnostic data, not a new task."),
        f"Verification command: {'FAILING' if tests_failing else 'passing'}.",
    ]
    if change:
        lines.append("Since your previous attempt: {resolved} resolved, {remaining} still "
                     "present, {new} new.".format(**change))
    if repaired:
        lines.append("Guardian restored safeguards you removed, because the verification failed "
                     "without them; keep them unless they are clearly wrong.")
    if problems:
        lines.append("\nProblems to address:")
    lines += describe(problems)
    lines.append("\n" + RULES)
    return "\n".join(lines)


def failing(decisions: tuple[Decision, ...], known: set[tuple]) -> tuple[Decision, ...]:
    """Decisions the agent must address: failing or incomplete, and not present at the start."""
    return tuple(d for d in decisions if (d.failing or d.kind == "incomplete")
                 and identity(d.finding) not in known)
