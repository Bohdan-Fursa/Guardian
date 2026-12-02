import tomllib
from pathlib import Path

from guardian.architecture import ForbiddenDependency


def load_rules(root: Path) -> tuple[ForbiddenDependency, ...]:
    path = root / "guardian.toml"
    if not path.exists():
        return ()
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    if set(data) - {"forbid"} or not isinstance(data.get("forbid", []), list):
        raise ValueError("Invalid guardian.toml policy")
    rules = []
    for rule in data.get("forbid", []):
        if not isinstance(rule, dict) or set(rule) != {"source", "target"}:
            raise ValueError("Each forbid rule requires source and target")
        if not all(isinstance(v, str) and v.strip() for v in rule.values()):
            raise ValueError("Policy patterns must be nonempty strings")
        rules.append(ForbiddenDependency(**rule))
    return tuple(rules)
