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
    return [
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


def generated_cases(count: int, seed: int):
    rng = Random(seed)
    for index in range(count):
        name, expected, original, mutated = cases()[index % 8]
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
        "seed": seed,
        "families": families,
        "scope": "synthetic structural checks only; no Ruff or runtime execution",
        "counts": counts,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
        "cases": rows,
    }
