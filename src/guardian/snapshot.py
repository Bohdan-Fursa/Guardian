import subprocess
import tokenize
from collections.abc import Mapping
from pathlib import Path

from guardian.model import (
    FileSnapshot,
    ParseIssue,
    RepositorySnapshot,
)
from guardian.parser import parse_source


def snapshot_sources(
    sources: Mapping[str, str],
) -> RepositorySnapshot:
    return RepositorySnapshot(
        files=tuple(
            parse_source(source, path)
            for path, source in sorted(sources.items())
            if path.endswith(".py")
        )
    )


def repository_root(path: Path) -> Path:
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
        check=True,
        capture_output=True,
        text=True,
    )
    return Path(result.stdout.strip())


def python_files(root: Path) -> tuple[str, ...]:
    result = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "-z",
        ],
        check=True,
        capture_output=True,
    )

    paths = result.stdout.decode("utf-8", errors="surrogateescape").split("\0")

    return tuple(sorted({path for path in paths if path.endswith(".py")}))


def snapshot_worktree(path: Path) -> RepositorySnapshot:
    root = repository_root(path)
    files: list[FileSnapshot] = []

    for relative in python_files(root):
        target = root / relative

        try:
            if target.is_symlink():
                files.append(
                    FileSnapshot(
                        path=relative,
                        issues=(
                            ParseIssue(
                                relative,
                                "Symbolic links are not analyzed",
                                None,
                            ),
                        ),
                    )
                )
                continue

            if not target.resolve().is_relative_to(root.resolve()):
                files.append(
                    FileSnapshot(
                        path=relative,
                        issues=(
                            ParseIssue(
                                relative,
                                "Path resolves outside repository",
                                None,
                            ),
                        ),
                    )
                )
                continue

            with tokenize.open(target) as source:
                files.append(parse_source(source.read(), relative))

        except FileNotFoundError:
            continue

        except (OSError, UnicodeError, SyntaxError, LookupError) as exc:
            files.append(
                FileSnapshot(
                    path=relative,
                    issues=(ParseIssue(relative, str(exc), None),),
                )
            )

    return RepositorySnapshot(files=tuple(files))
