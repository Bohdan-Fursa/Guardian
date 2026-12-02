import os
import shutil
import sys
from collections import Counter

from guardian.diff import compare_snapshots


def print_dashboard(before, after, findings, diagnostics, unavailable, rules, root, elapsed):
    color = (
        sys.stdout.isatty() and "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb"
    )

    def tint(value, code="36"):
        return f"\033[{code}m{value}\033[0m" if color else value

    shield = (
        "▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓",
        "▓░░░░░░░░░░░░░░░░░░░░▓",
        "▓░░░░░▒▒▒▒▒▒▒▒▒▒░░░░░▓",
        "▓░░░░▒▒▒░░░░░░░░░░░░░▓",
        "▓░░░░▒▒▒░░░▒▒▒▒▒▒░░░░▓",
        "▓░░░░▒▒▒░░░░░░▒▒▒░░░░▓",
        "▓░░░░░▒▒▒▒▒▒▒▒▒▒░░░░░▓",
        " ▓▓░░░░░░░░░░░░░░░▓▓",
        "   ▓▓▓░░░░░░░░▓▓▓",
        "      ▓▓▓▓▓▓▓▓",
    )

    glyphs = {
        "U": ("##  ##", "##  ##", "##  ##", "##  ##", " #### "),
        "A": (" #### ", "##  ##", "######", "##  ##", "##  ##"),
        "R": ("##### ", "##  ##", "##### ", "## ## ", "##  ##"),
        "D": ("##### ", "##  ##", "##  ##", "##  ##", "##### "),
        "I": ("######", "  ##  ", "  ##  ", "  ##  ", "######"),
        "N": ("##  ##", "### ##", "## ###", "##  ##", "##  ##"),
    }

    word = [" ".join(glyphs[c][i] for c in "UARDIAN").replace("#", "░") for i in range(5)]

    bright = "38;2;110;240;225"
    muted = "38;2;135;145;145"

    colors = {
        "▓": "38;2;30;150;140",
        "▒": bright,
        "░": "38;2;15;65;60",
    }

    slogan = "Defend your codebase."
    width = 22

    if shutil.get_terminal_size().columns >= width + 2 + len(word[0]):
        for i, line in enumerate(shield):
            line = line.strip().center(width)
            art = "".join(tint(c, colors[c]) if c in colors else c for c in line)

            suffix = ""
            if 2 <= i <= 6:
                suffix = tint(word[i - 2], bright)
            elif i == 8:
                suffix = tint(slogan, muted)

            print(art + "  " + suffix)
    else:
        print(tint("[G]UARDIAN", bright))
        print(tint(slogan, muted))

    print()
    print(f"  Repository   {root.name}")
    print("  Comparison   HEAD -> worktree")
    print(f"  Python files {len(before.files)} -> {len(after.files)}")
    print(f"  Entities     {len(before.entities)} -> {len(after.entities)}")
    changes = Counter(c.kind.value for c in compare_snapshots(before, after).changes)
    summary = ", ".join(f"{k}: {v}" for k, v in sorted(changes.items())) or "none"
    print(f"  Changes      {summary}")
    print()
    for label, codes in (
        ("Python parsing", {"parse_issue"}),
        ("Duplicate growth", {"clone"}),
        ("New dependency cycles", {"cycle"}),
        ("Removed imported symbols", {"removed_symbol"}),
        ("Direct call signatures", {"invalid_call"}),
        ("Test integrity", {"removed_test", "weakened_assertion"}),
        (
            "Implementation integrity",
            {
                "implementation_stub",
                "validation_removed",
                "branch_removed",
                "exception_suppressed",
                "call_removed",
                "control_bypass",
                "control_restricted",
            },
        ),
        (
            "Growth control",
            {
                "function_growth",
                "complexity_growth",
                "nesting_growth",
                "module_growth",
                "dependency_growth",
            },
        ),
        ("Architecture policy", {"forbidden_dependency"}),
    ):
        matches = [f for f in findings if f.code in codes]
        status = (
            "BLOCK"
            if any(f.severity == "BLOCK" for f in matches)
            else "RISK"
            if any(f.severity == "RISK" for f in matches)
            else "UNKNOWN"
            if before.issues or after.issues
            else "SKIP"
            if label == "Architecture policy" and not rules
            else "OK"
        )
        palette = {"OK": "36", "RISK": "33", "BLOCK": "31", "UNKNOWN": "33", "SKIP": "90"}
        print(f"  {tint(f'[{status:7}]', palette[status])} {label}")
    behavior = [f for f in findings if f.code.startswith("behavior_")]
    if behavior:
        status = "RISK" if any(f.severity == "RISK" for f in behavior) else "INFO"
        print(
            f"  {tint(f'[{status:7}]', '33' if status == 'RISK' else '36')} Behavioral verification"
        )
    status = "RISK" if diagnostics else "UNKNOWN" if unavailable or after.issues else "OK"
    print(f"  {tint(f'[{status:7}]', '36' if status == 'OK' else '33')} Ruff (worktree)")
    print(f"\n  Analysis: {elapsed:.3f}s\n")
