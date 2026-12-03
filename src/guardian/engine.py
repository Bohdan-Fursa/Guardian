"""Shared detection for every entry point: CLI, agent runner, repair and corpus."""

from collections import Counter
from collections.abc import Mapping

from guardian.architecture import ForbiddenDependency, forbidden_edges
from guardian.behavior_integration import behavior_findings
from guardian.checks import check_duplicates
from guardian.config_integrity import config_findings
from guardian.entropy import entropy_findings
from guardian.graph import dependency_edges, new_cycle_edges
from guardian.growth import growth_findings
from guardian.implementation import regressions
from guardian.model import Finding, RepositorySnapshot, is_test_file
from guardian.policy import POLICY, policy_findings
from guardian.symbols import removed_symbol_references


def _test_counts(snapshot: RepositorySnapshot, excluded: set[str]) -> Counter:
    return Counter(
        (e.path, e.qualified_name)
        for e in snapshot.entities
        if e.path not in excluded
        and e.kind.value in ("function", "method")
        and e.qualified_name.split(".")[-1].startswith("test_")
        and is_test_file(e.path)
    )


def _assertion_findings(before, after, excluded):
    old = _test_counts(before, excluded)
    new = _test_counts(after, excluded)
    previous = {(e.path, e.qualified_name): e for e in before.entities}
    for entity in after.entities:
        key = (entity.path, entity.qualified_name)
        if old[key] != 1 or new[key] != 1:
            continue
        prior = previous[key]
        counts = [(prior.assertion_count, entity.assertion_count),
                  (prior.strong_assertion_count, entity.strong_assertion_count),
                  (prior.trivial_assertion_count, entity.trivial_assertion_count)]
        (total, now), (strong, strong_now), (vacuous, vacuous_now) = counts
        if now < total or strong_now < strong or vacuous_now > vacuous:
            yield Finding(
                "weakened_assertion",
                f"assertions weakened (total {total}->{now}, exact {strong}->{strong_now}, "
                f"vacuous {vacuous}->{vacuous_now}): {key[0]}::{key[1]}",
                *key,
            )


def _disabled_findings(before, after, excluded):
    previous = {}
    for e in before.entities:
        previous.setdefault((e.path, e.qualified_name), []).append(e)
    for e in after.entities:
        key = (e.path, e.qualified_name)
        if e.path in excluded or not e.disabled or key not in previous:
            continue
        if not any(p.disabled for p in previous[key]) and key in _test_counts(after, excluded):
            yield Finding("disabled_test", f"test disabled by skip/xfail: {key[0]}::{key[1]}", *key)


def _relocated(before, after, excluded, missing):
    """Drop missing tests that reappear unchanged under another path (file rename/move)."""
    pool = Counter(
        (e.qualified_name, e.structural_hash)
        for e in after.entities
        if e.path not in excluded and e.kind.value in ("function", "method")
    )
    hashes = {}
    for e in before.entities:
        hashes.setdefault((e.path, e.qualified_name), []).append(e.structural_hash)
    kept = Counter()
    for (path, name), count in sorted(missing.items()):
        for h in hashes.get((path, name), [])[:count]:
            if pool[(name, h)] > 0:
                pool[(name, h)] -= 1
            else:
                kept[(path, name)] += 1
    return kept


def detect(
    before: RepositorySnapshot,
    after: RepositorySnapshot,
    rules: tuple[ForbiddenDependency, ...] = (),
    *,
    audit: bool = False,
) -> tuple[Finding, ...]:
    result = []
    edges = dependency_edges(after)
    old_edges = dependency_edges(before)
    for edge in forbidden_edges(edges, rules):
        result.append(
            Finding(
                "forbidden_dependency",
                f"forbidden dependency: {edge.source} -> {edge.target}",
                edge.source,
            )
        )
    for group in check_duplicates(before, after):
        label = (
            "exact structural duplication" if audit else "increased exact structural duplication"
        )
        details = "\n".join(f"  {e.path}:{e.line}::{e.qualified_name}" for e in group)
        result.append(Finding("clone", f"{label}\n{details}"))
    for issue in (*before.issues, *after.issues):
        result.append(
            Finding("parse_issue", f"{issue.path}:{issue.line}: {issue.message}", issue.path)
        )
    for cycle in new_cycle_edges(old_edges, edges):
        result.append(
            Finding(
                "cycle", "new edge participates in import cycle: " + " -> ".join(cycle), cycle[0]
            )
        )
    for ref in removed_symbol_references(before, after):
        result.append(
            Finding(
                "removed_symbol",
                f"previously resolved imported symbol missing: {ref.source}::{ref.scope or '<module>'} -> {ref.module}.{ref.name}",
                ref.source,
                ref.scope or None,
            )
        )
    old_calls = Counter(
        (file.path, call.name, call.positional, call.keywords)
        for file in before.files
        for call in file.invalid_calls
    )
    for file in after.files:
        if any(issue.path == file.path for issue in before.issues):
            continue
        for call in file.invalid_calls:
            key = (file.path, call.name, call.positional, call.keywords)
            if old_calls[key]:
                old_calls[key] -= 1
            else:
                result.append(
                    Finding(
                        "invalid_call",
                        f"incompatible direct call: {file.path}:{call.line}::{call.name}",
                        file.path,
                        call.name,
                    )
                )
    excluded = {issue.path for issue in (*before.issues, *after.issues)}
    missing = _relocated(
        before, after, excluded, _test_counts(before, excluded) - _test_counts(after, excluded)
    )
    for (path, name), count in sorted(missing.items()):
        result.append(
            Finding("removed_test", f"test definition missing: {path}::{name} ({count})", path, name)
        )
    result.extend(_assertion_findings(before, after, excluded))
    result.extend(_disabled_findings(before, after, excluded))
    result.extend(regressions(before, after, excluded, set(_test_counts(before, excluded))))
    result.extend(growth_findings(before, after, excluded, old_edges, edges))
    if not audit:
        result.extend(entropy_findings(before, after, excluded, old_edges, edges))
    return tuple(result)


def analyze(
    before: RepositorySnapshot,
    after: RepositorySnapshot,
    rules: tuple[ForbiddenDependency, ...] = (),
    *,
    audit: bool = False,
    config: tuple[Mapping[str, str], Mapping[str, str]] = ({}, {}),
) -> tuple[Finding, ...]:
    """Every revision-comparing analysis; an audit has no baseline to compare behavior or config.

    `config` holds quality-gate file texts (path -> text) of both revisions.
    """
    findings = detect(before, after, rules, audit=audit)
    if audit:
        return findings
    old, new = config
    return (
        findings
        + behavior_findings(before, after)
        + config_findings(old, new)
        + policy_findings(old.get(POLICY), new.get(POLICY))
    )
