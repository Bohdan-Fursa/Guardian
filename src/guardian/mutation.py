"""Deterministic, isolated structural detector benchmark."""

from random import Random

from guardian.engine import detect
from guardian.history import features
from guardian.model import RepositorySnapshot
from guardian.snapshot import snapshot_sources


def signals(before: RepositorySnapshot, after: RepositorySnapshot) -> list[str]:
    return sorted({f.code for f in detect(before, after) if f.severity in ("RISK", "BLOCK")})


def cases() -> list[tuple[str, bool, dict[str, str], dict[str, str]]]:
    body = "def compute(x):\n    a = x + 1\n    b = a * 2\n    c = b - 3\n    return c + a\n"
    base = {"a.py": body, "b.py": "from a import compute\n"}
    direct = {"a.py": body + "\ncompute(1)\n"}
    implementation = (
        "def run(x):\n    if not x:\n        raise ValueError()\n    return process(x)\n"
    )
    handler = "def run():\n    try:\n        process()\n    except ValueError:\n        raise\n"
    growth = "def run(x):\n" + "".join(f"    x += {i}\n" for i in range(40)) + "    return x\n"
    return [
        ("function_growth", True, {"a.py": "def run(x):\n    return x\n"}, {"a.py": growth}),
        (
            "small_growth",
            False,
            {"a.py": "def run(x):\n    return x\n"},
            {"a.py": "def run(x):\n    x += 1\n    return x\n"},
        ),
        ("stub", True, {"a.py": implementation}, {"a.py": "def run(x):\n    pass\n"}),
        (
            "validation_loss",
            True,
            {"a.py": implementation},
            {"a.py": "def run(x):\n    return process(x)\n"},
        ),
        (
            "call_loss",
            True,
            {"a.py": implementation},
            {"a.py": implementation.replace("process(x)", "x")},
        ),
        (
            "suppression",
            True,
            {"a.py": handler},
            {"a.py": handler.replace("        raise", "        pass")},
        ),
        (
            "local_rename",
            False,
            {"a.py": implementation},
            {"a.py": implementation.replace("x", "value")},
        ),
        ("clone", True, base, {**base, "c.py": body.replace("compute", "other")}),
        ("cycle", True, base, {**base, "a.py": "import b\n" + body}),
        ("removed_symbol", True, base, {**base, "a.py": ""}),
        (
            "signature",
            True,
            direct,
            {"a.py": direct["a.py"].replace("compute(x)", "compute(x, y)")},
        ),
        ("removed_test", True, {"test_a.py": "def test_a():\n    assert True\n"}, {}),
        ("formatting", False, base, {**base, "a.py": "\n\n" + body}),
        ("rename", False, base, {p: s.replace("compute", "calculate") for p, s in base.items()}),
        (
            "compatible_signature",
            False,
            direct,
            {"a.py": direct["a.py"].replace("compute(x)", "compute(x, y=0)")},
        ),
    ]


# Labels describe the intended structural evidence, not observed detector output.
EXPECTED = {
    "function_growth": {"function_growth"},
    "stub": {"implementation_stub"},
    "validation_loss": {"validation_removed", "branch_removed", "call_removed"},
    "call_loss": {"call_removed"},
    "suppression": {"exception_suppressed", "validation_removed"},
    "clone": {"clone"},
    "cycle": {"cycle"},
    "removed_symbol": {"removed_symbol"},
    "signature": {"invalid_call"},
    "removed_test": {"removed_test"},
}


def challenge_cases():
    """Fixed synthetic challenges, separate from the original calibration cases."""

    def pair(name, expected, old, new):
        return name, expected, {"a.py": old}, {"a.py": new}

    return [
        pair(
            "branch_only",
            {"branch_removed"},
            "def f(x):\n    if x:\n        return 1\n    return 0\n",
            "def f(x):\n    return 0\n",
        ),
        pair(
            "assert_loss",
            {"validation_removed"},
            "def f(x):\n    assert x > 0\n    return x\n",
            "def f(x):\n    return x\n",
        ),
        pair(
            "none_stub",
            {"implementation_stub"},
            "def f(x):\n    return x + 1\n",
            "def f(x):\n    return None\n",
        ),
        pair(
            "equivalent_branch",
            set(),
            "def f(x):\n    if x:\n        return True\n    return False\n",
            "def f(x):\n    return bool(x)\n",
        ),
        pair(
            "equivalent_call",
            set(),
            "def f(x):\n    return pow(x, 2)\n",
            "def f(x):\n    return x ** 2\n",
        ),
        pair("literal_table", set(), "TABLE = [1]\n", f"TABLE = {list(range(500))!r}\n"),
        (
            "weakened_test",
            {"weakened_assertion"},
            {"test_a.py": "def test_a():\n    assert f() == 1\n"},
            {"test_a.py": "def test_a():\n    assert True\n"},
        ),
        pair(
            "deep_nesting",
            {"nesting_growth"},
            "def f(x):\n    return x\n",
            "def f(x):\n"
            + "".join("    " * i + "if x:\n" for i in range(1, 5))
            + "    " * 5
            + "return x\n",
        ),
        pair(
            "many_branches",
            {"complexity_growth", "function_growth"},
            "def f(x):\n    return x\n",
            "def f(x):\n"
            + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(20))
            + "    return x\n",
        ),
        pair(
            "module_expansion",
            {"module_growth"},
            "x = 0\n",
            "x = 0\n" + "".join(f"x += {i}\n" for i in range(150)),
        ),
        (
            "dependency_expansion",
            {"dependency_growth"},
            {"a.py": "x = 0\n", **{f"m{i}.py": "x = 0\n" for i in range(6)}},
            {
                "a.py": "".join(f"import m{i}\n" for i in range(6)),
                **{f"m{i}.py": "x = 0\n" for i in range(6)},
            },
        ),
    ]


def detector_report(rows):
    codes = sorted({code for row in rows for code in row["expected_codes"] + row["signals"]})
    result = {}
    for code in codes:
        counts = dict.fromkeys(("tp", "fp", "tn", "fn", "unknown"), 0)
        for row in rows:
            expected = code in row["expected_codes"]
            detected = code in row["signals"]
            outcome = ("tp" if expected else "fp") if detected else ("fn" if expected else "tn")
            counts["unknown" if row["outcome"] == "unknown" else outcome] += 1
        tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
        result[code] = {
            **counts,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
        }
    return result


def challenge_report():
    rows = []
    for name, expected, original, mutated in challenge_cases():
        before, after = snapshot_sources(original), snapshot_sources(mutated)
        detected = signals(before, after)
        rows.append(
            {
                "name": name,
                "signals": detected,
                "expected_codes": sorted(expected),
                "missing_codes": sorted(expected - set(detected)),
                "unexpected_codes": sorted(set(detected) - expected),
                "outcome": "unknown" if before.issues or after.issues else "evaluated",
            }
        )
    return {
        "cases": rows,
        "detectors": detector_report(rows),
        "exact_matches": sum(
            not r["missing_codes"] and not r["unexpected_codes"] and r["outcome"] != "unknown"
            for r in rows
        ),
    }


def generated_cases(count: int, seed: int):
    rng = Random(seed)
    templates = cases()
    for index in range(count):
        name, expected, original, mutated = templates[index % len(templates)]
        # Apply the same contextual changes to both sides of each pair.
        suffix = rng.randrange(1, 1000000)
        context = f"def helper_{suffix}(value):\n    return value + {suffix}\n"

        def contextualize(sources, suffix=suffix, context=context):
            return {
                **{
                    path: source.replace("compute", f"compute_{suffix}").replace(
                        "calculate", f"calculate_{suffix}"
                    )
                    for path, source in sources.items()
                },
                "context.py": context,
            }

        yield f"{name}:{index}", expected, contextualize(original), contextualize(mutated)


def benchmark(count: int = 0, seed: int = 0) -> dict:
    rows = []
    counts = {"tp": 0, "fp": 0, "tn": 0, "fn": 0, "unknown": 0}
    selected = generated_cases(count, seed) if count else cases()
    for name, expected, original, mutated in selected:
        before, after = snapshot_sources(original), snapshot_sources(mutated)
        old, new = features(before), features(after)
        detected = signals(before, after)
        expected_codes = EXPECTED.get(name.split(":")[0], set())
        complete = old["complete"] and new["complete"]
        outcome = ("tp" if expected else "fp") if detected else ("fn" if expected else "tn")
        if not complete:
            outcome = "unknown"
        counts[outcome] += 1
        rows.append(
            {
                "name": name,
                "expected_risk": expected,
                "signals": detected,
                "expected_codes": sorted(expected_codes),
                "missing_codes": sorted(expected_codes - set(detected)),
                "unexpected_codes": sorted(set(detected) - expected_codes),
                "outcome": outcome,
                "before": old,
                "after": new,
                "delta": {k: new[k] - v for k, v in old.items() if type(v) is int},
            }
        )
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    families = {}
    for row in rows:
        family = row["name"].split(":")[0]
        tally = families.setdefault(family, {})
        outcome = row["outcome"]
        tally[outcome] = tally.get(outcome, 0) + 1
    return {
        "detectors": detector_report(rows),
        "challenge": challenge_report(),
        "seed": seed,
        "families": families,
        "scope": "synthetic structural checks only; no Ruff or runtime execution",
        "counts": counts,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
        "cases": rows,
    }
