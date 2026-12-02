import argparse
import subprocess
import sys
from collections import Counter
from pathlib import Path

from guardian.checks import check_duplicates
from guardian.diff import compare_snapshots
from guardian.model import RepositorySnapshot
from guardian.snapshot import snapshot_revision, snapshot_worktree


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

    print("\nSummary:")

    counts = Counter(change.kind.value for change in result.changes)

    for kind, count in sorted(counts.items()):
        print(f"  {kind}: {count}")

    print("\nVerdict: UNKNOWN — degradation checks not implemented")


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

    for command in ("diff", "check"):
        comparison = commands.add_parser(command)
        comparison.add_argument("--base", default="HEAD")
        comparison.add_argument("--target")

    args = parser.parse_args(argv)

    try:
        if args.command == "snapshot":
            print_snapshot(snapshot_worktree(args.repo))
            return 0

        before = snapshot_revision(args.repo, args.base)

        after = (
            snapshot_revision(args.repo, args.target)
            if args.target
            else snapshot_worktree(args.repo)
        )

        if args.command == "check":
            findings = check_duplicates(before, after)
            for group in findings:
                print("RISK — increased exact structural duplication")
                for entity in group:
                    print(f"  {entity.path}:{entity.line}::{entity.qualified_name}")
            for issue in (*before.issues, *after.issues):
                print(f"UNKNOWN {issue.path}:{issue.line}: {issue.message}")
            verdict = "RISK" if findings else "UNKNOWN" if before.issues or after.issues else "PASS"
            print(f"Verdict: {verdict} — exact clone growth check only")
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
