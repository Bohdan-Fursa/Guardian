import subprocess
from collections import Counter
from pathlib import Path

from guardian.graph import dependency_edges, new_cycle_edges
from guardian.model import RepositorySnapshot
from guardian.snapshot import repository_root, snapshot_revision


def features(snapshot: RepositorySnapshot) -> dict:
    entities = snapshot.entities
    edges = dependency_edges(snapshot)
    clones = Counter(e.clone_hash for e in entities if e.clone_hash is not None)
    complexity = [e.complexity for e in entities if e.complexity is not None]
    return {
        "files": len(snapshot.files),
        "entities": len(entities),
        "imports": len(snapshot.imports),
        "ast_nodes": sum(f.ast_nodes for f in snapshot.files),
        "complexity_total": sum(complexity),
        "complexity_max": max(complexity, default=0),
        "internal_edges": len(edges),
        "fan_in_max": max(Counter(e.target for e in edges).values(), default=0),
        "fan_out_max": max(Counter(e.source for e in edges).values(), default=0),
        "cyclic_edges": len(new_cycle_edges(frozenset(), edges)),
        "clone_entities": sum(n for n in clones.values() if n > 1),
        "test_functions": sum(
            e.kind.value in ("function", "method")
            and e.qualified_name.split(".")[-1].startswith("test_")
            for e in entities
        ),
        "parse_issues": len(snapshot.issues),
        "complete": not snapshot.issues,
    }


def history(path: Path, limit: int) -> list[dict]:
    root = repository_root(path)
    commits = subprocess.run(
        ["git", "rev-list", "--first-parent", f"--max-count={limit}", "HEAD"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    return [
        {"commit": commit, **features(snapshot_revision(root, commit))}
        for commit in reversed(commits)
    ]
