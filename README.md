
### Strict checks and optional Git hook

`guardian check --strict` and `guardian audit --strict` return 0 for PASS,
1 for RISK, and 2 for incomplete analysis or execution errors. Without
`--strict`, findings remain advisory. Incomplete coverage takes precedence
in the exit code even if the displayed verdict is RISK.

To opt in to a local pre-commit hook, first check `git config --get core.hooksPath`.
If no custom hooks path is configured and no existing pre-commit hook exists,
copy `scripts/pre-commit` to `.git/hooks/pre-commit`. The hook refuses unstaged
tracked changes and non-ignored untracked files, then runs a strict full audit.
It is intentionally conservative, does not support partial staging, and can
be bypassed with Git's `--no-verify`. It does not replace CI or tests.
