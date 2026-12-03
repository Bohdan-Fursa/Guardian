"""Bounded behavioral evidence for changed, isolated function bodies."""

from collections import Counter

from guardian.behavior import compare
from guardian.diff import ChangeKind, compare_snapshots
from guardian.model import EntityKind, Finding, RepositorySnapshot

MAX_FUNCTIONS = 32


def behavior_findings(before: RepositorySnapshot, after: RepositorySnapshot) -> tuple[Finding, ...]:
    old = {file.path: file.source for file in before.files}
    new = {file.path: file.source for file in after.files}
    counts = Counter()
    findings = []
    reasons = Counter()
    for change in compare_snapshots(before, after).changes:
        if change.kind not in (ChangeKind.MODIFIED, ChangeKind.SIGNATURE_CHANGED):
            continue
        counts["candidates"] += 1
        entity = change.after[0]
        name = entity.qualified_name
        path = entity.path
        eligible = entity.kind == EntityKind.FUNCTION and "." not in name or (
            entity.kind == EntityKind.METHOD and name.count(".") == 1
        )
        if not eligible or entity.is_async:
            counts["ineligible"] += 1
            reasons["not a synchronous function or one-level method"] += 1
            continue
        if counts["attempted"] >= MAX_FUNCTIONS:
            counts["budget_skipped"] += 1
            continue
        if old[path] is None or new[path] is None:
            counts["missing_source"] += 1
            continue
        counts["attempted"] += 1
        result = compare(old[path], new[path], name)
        status = result["status"]
        counts[status] += 1
        if status == "UNSUPPORTED":
            reasons[result.get("reason", "unspecified")] += 1
        if status == "CHANGED":
            findings.append(
                Finding(
                    "behavior_changed",
                    f"isolated body differs: {path}::{name}; inputs={result['inputs']!r}; "
                    f"before={result['before']!r}; after={result['after']!r}",
                    path,
                    name,
                )
            )
        elif status == "MATCHED":
            findings.append(
                Finding(
                    "behavior_matched",
                    f"isolated body matched: {path}::{name} ({result['checked']} inputs)",
                    path,
                    name,
                )
            )
    summary = ", ".join(
        f"{key}={counts[key]}"
        for key in (
            "candidates",
            "ineligible",
            "missing_source",
            "attempted",
            "CHANGED",
            "MATCHED",
            "UNSUPPORTED",
            "UNKNOWN",
            "budget_skipped",
        )
    )
    if reasons:
        summary += "; reasons: " + ", ".join(
            f"{reason}={count}" for reason, count in sorted(reasons.items())
        )
    findings.append(Finding("behavior_coverage", f"behavior coverage: {summary}"))
    return tuple(findings)
