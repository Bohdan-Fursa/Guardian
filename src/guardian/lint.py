"""Optional Ruff diagnostics, restricted to the current worktree."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

from guardian.model import Finding, RepositorySnapshot


def lint_worktree(root: Path, snapshot: RepositorySnapshot) -> tuple[Finding, ...]:
    """Ruff diagnostics as `lint` findings; `lint_unavailable` when Ruff could not finish."""
    findings, problem = _diagnostics(root, snapshot)
    if problem:
        findings.append(Finding("lint_unavailable", problem))
    return tuple(findings)


def _diagnostics(root: Path, snapshot: RepositorySnapshot) -> tuple[list[Finding], str | None]:
    executable = Path(sys.executable).with_name("ruff")
    command = str(executable) if executable.is_file() else shutil.which("ruff")
    if not command:
        return [], "Ruff unavailable"
    findings = []
    paths = [file.path for file in snapshot.files if not file.issues]
    try:
        for start in range(0, len(paths), 100):
            result = subprocess.run(
                [
                    command,
                    "check",
                    "--output-format=json",
                    "--no-fix",
                    "--",
                    *paths[start : start + 100],
                ],
                cwd=root,
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
            if result.returncode not in (0, 1):
                return findings, f"Ruff failed (exit {result.returncode})"
            for item in json.loads(result.stdout):
                path = Path(item["filename"]).relative_to(root).as_posix()
                findings.append(
                    Finding(
                        "lint",
                        f"Ruff {path}:{item['location']['row']}: {item['code']} {item['message']}",
                        path,
                    )
                )
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        return findings, f"Ruff incomplete: {exc}"
    return findings, None
