"""Run an explicitly authorized regression check in a disposable source copy."""

import shlex
import subprocess
import tempfile
from pathlib import Path


def verify(root, sources, command, timeout):
    argv = shlex.split(command)
    if not argv or timeout <= 0:
        raise ValueError('Expected a verifier command and positive timeout')
    paths = subprocess.check_output(
        ['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others',
         '--exclude-standard']
    ).decode().split('\0')
    with tempfile.TemporaryDirectory(prefix='guardian-verify-') as directory:
        copy = Path(directory)
        for name in sorted(set(paths) - {''}):
            source = root / name
            if source.is_symlink() or not source.resolve().is_relative_to(root.resolve()):
                raise ValueError('Verifier copy refuses symbolic links or external paths')
            if not source.exists():
                continue
            if not source.is_file():
                raise ValueError('Verifier copy requires regular files')
            target = copy / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
        for name, content in sources.items():
            target = copy / name
            if not target.is_file():
                raise ValueError('Verifier source missing from copy')
            target.write_bytes(content.encode('utf-8'))
        try:
            return subprocess.run(argv, cwd=copy, timeout=timeout, check=False).returncode
        except subprocess.TimeoutExpired:
            return None
