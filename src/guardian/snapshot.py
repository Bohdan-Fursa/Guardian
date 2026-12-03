import subprocess
import tokenize
from collections.abc import Mapping
from pathlib import Path

from guardian.model import (
    FileSnapshot,
    ParseIssue,
    RepositorySnapshot,
)
from guardian.parser import parse_source, parse_source_bytes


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


def repository_files(root: Path) -> tuple[str, ...]:
    """Tracked and untracked, non-ignored files of the worktree."""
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
    return tuple(sorted(set(paths) - {""}))


def python_files(root: Path) -> tuple[str, ...]:
    return tuple(path for path in repository_files(root) if path.endswith(".py"))


def revision_files(root: Path, revision: str) -> tuple[str, ...]:
    result = subprocess.run(
        ["git", "-C", str(root), "ls-tree", "-r", "--name-only", "-z", revision],
        check=True,
        capture_output=True,
    )
    paths = result.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    return tuple(sorted(set(paths) - {""}))


def revision_text(root: Path, revision: str, path: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(root), "show", f"{revision}:{path}"],
        capture_output=True,
        check=False,
    )
    return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else None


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


def snapshot_revision(
    path: Path,
    revision: str = "HEAD",
) -> RepositorySnapshot:
    root = repository_root(path)

    resolved = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "rev-parse",
            "--verify",
            "--end-of-options",
            f"{revision}^{{commit}}",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    result = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "ls-tree",
            "-r",
            "-z",
            resolved,
        ],
        check=True,
        capture_output=True,
    )

    files: list[FileSnapshot] = []

    for entry in result.stdout.split(b"\0"):
        if not entry:
            continue

        metadata, raw_path = entry.split(b"\t", 1)
        mode, object_type, object_id = metadata.split()
        relative = raw_path.decode("utf-8", errors="surrogateescape")

        if not relative.endswith(".py"):
            continue

        if object_type != b"blob" or mode == b"120000":
            files.append(
                FileSnapshot(
                    path=relative,
                    issues=(
                        ParseIssue(
                            relative,
                            "Unsupported Git object",
                            None,
                        ),
                    ),
                )
            )
            continue

        try:
            raw = subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "cat-file",
                    "blob",
                    object_id.decode("ascii"),
                ],
                check=True,
                capture_output=True,
            ).stdout

            files.append(parse_source_bytes(raw, relative))

        except subprocess.CalledProcessError as exc:
            files.append(
                FileSnapshot(
                    path=relative,
                    issues=(ParseIssue(relative, str(exc), None),),
                )
            )

    return RepositorySnapshot(files=tuple(sorted(files, key=lambda file: file.path)))
