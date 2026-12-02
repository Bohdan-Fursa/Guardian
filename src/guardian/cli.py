import argparse
import subprocess
import sys
from collections import Counter
from pathlib import Path

from guardian.checks import check_duplicates
from guardian.diff import compare_snapshots
from guardian.graph import dependency_edges, new_cycle_edges
from guardian.lint import lint_worktree
from guardian.model import RepositorySnapshot
from guardian.snapshot import repository_root, snapshot_revision, snapshot_worktree
from guardian.symbols import removed_symbol_references


def print_snapshot(snapshot: RepositorySnapshot) -> None:
    print("GUARDIAN — Structural Snapshot")
    print(f"Files:    {len(snapshot.files)}")
    print(f"Entities: {len(snapshot.entities)}")
    print(f"Imports:  {len(snapshot.imports)}")
    print(f"Issues:   {len(snapshot.issues)}")

    for kind, count in sorted(Counter(e.kind.value for e in snapshot.entities).items()):
        print(f"  {kind}: {count}")

    for issue in snapshot.issues:
        print(f"UNKNOWN {issue.path}:{issue.line}: {issue.message}")


def print_diff(
    before: RepositorySnapshot,
    after: RepositorySnapshot,
) -> None:
    result = compare_snapshots(before, after)

    print("GUARDIAN — Structural Diff")
    print()

    for label, old, new in (
        ("Files", len(before.files), len(after.files)),
        ("Entities", len(before.entities), len(after.entities)),
        ("Imports", len(before.imports), len(after.imports)),
    ):
        print(f"{label:10} {old} -> {new} ({new - old:+d})")

    print("\nEntity changes:")

    for change in result.changes:
        print(f"  {change.kind.value.upper()}")

        for entity in change.before:
            print(f"    - {entity.path}:{entity.line}::{entity.qualified_name}")

        for entity in change.after:
            print(f"    + {entity.path}:{entity.line}::{entity.qualified_name}")

    if not result.changes:
        print("  No supported entity changes detected")

    if result.excluded_paths:
        print("\nExcluded paths:")

        for path in result.excluded_paths:
            print(f"  UNKNOWN {path}")

    old_edges, new_edges = dependency_edges(before), dependency_edges(after)
    print("\nInternal dependency changes:")
    for edge in sorted(new_edges - old_edges):
        print(f"  + {edge.source} -> {edge.target}")
    for edge in sorted(old_edges - new_edges):
        print(f"  - {edge.source} -> {edge.target}")

    print("\nSummary:")

    counts = Counter(change.kind.value for change in result.changes)

    for kind, count in sorted(counts.items()):
        print(f"  {kind}: {count}")

    print("\nVerdict: UNKNOWN — diff is descriptive; use check or audit")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="guardian",
        description="The firewall against vibe coding.",
    )

    parser.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    commands.add_parser("snapshot")
    audit_parser = commands.add_parser("audit")
    audit_parser.add_argument("--strict", action="store_true")

    for command in ("diff", "check"):
        comparison = commands.add_parser(command)
        comparison.add_argument("--base", default="HEAD")
        comparison.add_argument("--target")
        if command == "check":
            comparison.add_argument("--strict", action="store_true")

    args = parser.parse_args(argv)

    try:
        if args.command == "snapshot":
            print_snapshot(snapshot_worktree(args.repo))
            return 0

        audit = args.command == "audit"
        before = RepositorySnapshot(files=()) if audit else snapshot_revision(args.repo, args.base)
        target = None if audit else args.target

        after = snapshot_revision(args.repo, target) if target else snapshot_worktree(args.repo)

        if args.command in ("check", "audit"):
            findings = check_duplicates(before, after)
            for group in findings:
                print(
                    "RISK — exact structural duplication"
                    if audit
                    else "RISK — increased exact structural duplication"
                )
                for entity in group:
                    print(f"  {entity.path}:{entity.line}::{entity.qualified_name}")
            for issue in (*before.issues, *after.issues):
                print(f"UNKNOWN {issue.path}:{issue.line}: {issue.message}")
            cycles = new_cycle_edges(dependency_edges(before), dependency_edges(after))
            for cycle in cycles:
                print("RISK — new edge participates in import cycle: " + " -> ".join(cycle))
            removed = removed_symbol_references(before, after)
            for ref in removed:
                print(
                    f"RISK — previously resolved imported symbol missing: "
                    f"{ref.source}::{ref.scope or '<module>'} -> {ref.module}.{ref.name}"
                )
            old_calls = Counter(
                (file.path, call.name, call.positional, call.keywords)
                for file in before.files
                for call in file.invalid_calls
            )
            call_risks = []
            for file in after.files:
                if any(issue.path == file.path for issue in before.issues):
                    continue
                for call in file.invalid_calls:
                    key = (file.path, call.name, call.positional, call.keywords)
                    if old_calls[key]:
                        old_calls[key] -= 1
                    else:
                        call_risks.append(call)
                        print(
                            f"RISK — incompatible direct call: {file.path}:{call.line}::{call.name}"
                        )
            # Ruff checks the whole current worktree, not a historical revision.
            diagnostics, unavailable = (
                ([], "Ruff revision analysis not supported")
                if target
                else lint_worktree(repository_root(args.repo), after)
            )
            for diagnostic in diagnostics:
                print(f"RISK — Ruff {diagnostic}")
            if unavailable:
                print(f"UNKNOWN — {unavailable}")
            incomplete = bool(before.issues or after.issues or unavailable)
            verdict = (
                "RISK"
                if findings or cycles or diagnostics or removed or call_risks
                else "UNKNOWN"
                if incomplete
                else "PASS"
            )
            print(f"Verdict: {verdict} — structural checks and current-worktree Ruff")
            if incomplete:
                print("Coverage: incomplete")
            if args.strict:
                if incomplete:
                    return 2
                if verdict == "RISK":
                    return 1
            return 0

        print_diff(before, after)
        return 0

    except subprocess.CalledProcessError as exc:
        message = exc.stderr or str(exc)

        if isinstance(message, bytes):
            message = message.decode(errors="replace")

        print(
            f"Guardian: {message.strip()}",
            file=sys.stderr,
        )
        return 2

    except OSError as exc:
        print(f"Guardian: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
