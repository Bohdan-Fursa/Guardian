import os
import shutil
import sys
from collections import Counter

from guardian.diff import compare_snapshots
from guardian.policy import CODES


def print_dashboard(before, after, decisions, policy, root, elapsed):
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
    palette = {"OK": "36", "RISK": "33", "BLOCK": "31", "UNKNOWN": "33", "SKIP": "90"}
    print()
    for area in dict.fromkeys(area for _, _, area in CODES.values() if area):
        matches = [d for d in decisions if CODES[d.finding.code][2] == area]
        actions = {d.action for d in matches if d.kind == "degradation"}
        status = (
            "BLOCK"
            if "deny" in actions
            else "RISK"
            if "feedback" in actions
            else "UNKNOWN"
            if before.issues or after.issues or any(d.kind == "incomplete" for d in matches)
            else "SKIP"
            if area == "Architecture policy" and not policy.forbid
            else "OK"
        )
        print(f"  {tint(f'[{status:7}]', palette[status])} {area}")
    print(f"\n  Analysis: {elapsed:.3f}s\n")
