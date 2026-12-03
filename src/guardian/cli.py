import argparse
import json
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from guardian.architecture import ForbiddenDependency, complexity_growth
from guardian.behavior import compare as compare_behavior
from guardian.block_repair import preview as block_preview
from guardian.corpus import benchmark
from guardian.dashboard import print_dashboard
from guardian.diff import compare_snapshots
from guardian.engine import analyze
from guardian.evaluation import evaluate
from guardian.graph import dependency_edges
from guardian.history import history
from guardian.hooks import EVENTS, hook, install, uninstall
from guardian.lint import lint_worktree
from guardian.model import RepositorySnapshot
from guardian.pdg import report as pdg_report
from guardian.policy import load_policy, verdict
from guardian.repair import repair
from guardian.runner import AGENTS, run
from guardian.snapshot import repository_root, snapshot_revision, snapshot_worktree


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

    print("\nComplexity growth (informational):")
    for old, new in complexity_growth(before, after):
        print(f"  {new.path}::{new.qualified_name}: {old.complexity} -> {new.complexity}")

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
        required=False,
    )

    commands.add_parser("snapshot")
    runner = commands.add_parser("run")
    runner.add_argument("agent", choices=sorted(AGENTS))
    runner.add_argument("--verify", required=True)
    runner.add_argument("--timeout", type=int, default=60)
    runner.add_argument("--retries", type=int, choices=range(4), default=3)
    runner.add_argument("--agent-timeout", type=int, default=1800,
                        help="Seconds one agent attempt may take")
    runner.add_argument("--no-repair", action="store_true",
                        help="Never edit the agent's work; only report and give feedback")
    runner.add_argument("prompt")
    for name in ("hook", "hooks"):
        adapter = commands.add_parser(
            name, help="Claude Code hook entry point" if name == "hook"
            else "Install or remove Guardian's Claude Code hooks in this project")
        adapter.add_argument("action", choices=(sorted(EVENTS.values()) if name == "hook"
                                                else ("install", "uninstall")))
        adapter.add_argument("--verify", help="Verification command run when Claude stops")
        adapter.add_argument("--timeout", type=int, default=60)
        adapter.add_argument("--retries", type=int, choices=range(4), default=3,
                             help="Correction rounds per prompt")
        adapter.add_argument("--no-repair", action="store_true",
                             help="Never edit the agent's work; only report and give feedback")
    pdg = commands.add_parser("pdg")
    pdg.add_argument("before", type=Path)
    pdg.add_argument("after", type=Path)
    pdg.add_argument("function")
    pdg.add_argument("--repair-preview", action="store_true")
    repair_parser = commands.add_parser("repair")
    repair_parser.add_argument("--base", default="HEAD")
    repair_parser.add_argument("--auto", action="store_true")
    repair_parser.add_argument("--verify", help="Trusted regression command (no shell)")
    repair_parser.add_argument("--timeout", type=int, default=60)
    mode = repair_parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    behavior = commands.add_parser("behavior")
    behavior.add_argument("before", type=Path)
    behavior.add_argument("after", type=Path)
    behavior.add_argument("function")
    commands.add_parser("benchmark", help="Detector precision and recall on the corpus")
    historical = commands.add_parser("history")
    historical.add_argument("--limit", type=int, default=30)
    audit_parser = commands.add_parser("audit")
    audit_parser.add_argument("--strict", action="store_true")
    audit_parser.add_argument("--forbid", nargs=2, action="append", default=[])
    audit_parser.add_argument("--format", choices=("text", "json"), default="text")

    for command in ("diff", "check"):
        comparison = commands.add_parser(command)
        comparison.add_argument("--base", default="HEAD")
        comparison.add_argument("--target")
        if command == "check":
            comparison.add_argument("--strict", action="store_true")
            comparison.add_argument("--forbid", nargs=2, action="append", default=[])
            comparison.add_argument("--format", choices=("text", "json"), default="text")

    args = parser.parse_args(argv)

    dashboard = args.command is None
    if dashboard:
        args.command = "check"
        args.base, args.target, args.strict, args.forbid = "HEAD", None, True, []
        args.format = "text"
    started = perf_counter()

    try:
        if args.command == "run":
            return run(args.repo, args.prompt, args.verify, args.timeout, retries=args.retries,
                       agent=args.agent, agent_timeout=args.agent_timeout,
                       repairs=not args.no_repair)
        if args.command == "hook":
            return hook(args.action, verifier=args.verify, timeout=args.timeout,
                        retries=args.retries, repairs=not args.no_repair)
        if args.command == "hooks":
            root = repository_root(args.repo)
            if args.action == "uninstall":
                print(f"Guardian hooks removed from {uninstall(root)}")
                return 0
            path = install(root, verifier=args.verify, timeout=args.timeout,
                           retries=args.retries, repairs=not args.no_repair)
            print(f"Guardian hooks installed in {path} (this project only)")
            return 0
        if args.command == "pdg":
            if args.repair_preview:
                block_preview(args.before, args.after, args.function)
            else:
                pdg_report(args.before, args.after, args.function)
            return 0
        if args.command == "repair":
            return repair(args.repo, args.base, args.apply, auto=args.auto,
                          verifier=args.verify, timeout=args.timeout)
        if args.command == "behavior":
            result = compare_behavior(
                args.before.read_text(), args.after.read_text(), args.function
            )
            print(json.dumps(result, indent=2))
            return {"MATCHED": 0, "CHANGED": 1}.get(result["status"], 2)
        if args.command == "benchmark":
            print(json.dumps(benchmark(repository_root(args.repo) / "corpus"), indent=2))
            return 0
        if args.command == "history":
            if args.limit < 1:
                parser.error("--limit must be positive")
            print(json.dumps(history(args.repo, args.limit), indent=2))
            return 0
        if args.command == "snapshot":
            print_snapshot(snapshot_worktree(args.repo))
            return 0

        audit = args.command == "audit"
        forbid = tuple(ForbiddenDependency(*pair) for pair in getattr(args, "forbid", []))
        root = repository_root(args.repo)
        if audit:
            before, after = RepositorySnapshot(files=()), snapshot_worktree(args.repo)
            policy = load_policy(root)
            policy = replace(policy, forbid=policy.forbid + forbid)
            findings = analyze(before, after, policy.forbid, audit=True) + lint_worktree(root, after)
            decisions = policy.decide(findings, after)
        elif args.command == "check":
            before, after, policy, decisions = evaluate(root, args.base, args.target, forbid=forbid)
        else:
            before = snapshot_revision(args.repo, args.base)
            after = (snapshot_revision(args.repo, args.target) if args.target
                     else snapshot_worktree(args.repo))

        if args.command in ("check", "audit"):
            outcome, incomplete = verdict(decisions)
            if args.format == "json":
                print(json.dumps({"verdict": outcome, "complete": not incomplete,
                                  "findings": [d.as_dict() for d in decisions]}, indent=2))
            else:
                if dashboard:
                    print_dashboard(before, after, decisions, policy, root,
                                    perf_counter() - started)
                for d in decisions:
                    if d.label:
                        mark = f" [{d.fingerprint}]" if d.fingerprint else ""
                        accepted = f" (accepted: {d.reason})" if d.reason else ""
                        print(f"{d.label} — {d.finding.message}{mark}{accepted}")
                print(
                    f"Verdict: {outcome} — structural checks, bounded behavior checks (comparison only), and current-worktree Ruff"
                )
                if incomplete:
                    print("Coverage: incomplete")
            if args.strict:
                if incomplete:
                    return 2
                if outcome in ("RISK", "BLOCK"):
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

    except (OSError, ValueError) as exc:
        print(f"Guardian: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
