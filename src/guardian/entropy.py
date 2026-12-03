"""Structural decay introduced by a change: duplication instead of reuse, code nobody uses,
layers that only forward, unrelated responsibilities and dependencies against the layering.

Each signal compares the change with its baseline, so existing debt is not reported again.
"""

from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import PurePosixPath

from guardian.graph import Edge, cycle_witness
from guardian.model import Entity, EntityKind, Finding, RepositorySnapshot, is_test_file
from guardian.symbols import named_imports

SIMILAR = 0.8  # share of matching structure that makes a new function a variant of another one


def _changed(before: RepositorySnapshot, after: RepositorySnapshot, excluded) -> list[Entity]:
    """Entities of the change: new or modified, outside unparseable files."""
    old = {(e.path, e.qualified_name): e.structural_hash for e in before.entities}
    return [e for e in after.entities if e.path not in excluded
            and old.get((e.path, e.qualified_name)) != e.structural_hash]


DATA = {"Constant", "List", "Tuple", "Dict", "Set", "keyword"}
MIN_LOGIC = 20  # shared logic below this is a configuration variant, not duplicated logic


class _Body:
    """Clone tokens of a function with the features compared before aligning them."""

    def __init__(self, tokens: tuple[str, ...]):
        self.tokens = tokens
        self.logic = sum(t not in DATA for t in tokens)
        self.names = {t for t in tokens if t[0] in "$."}


def _similarity(a: _Body, b: _Body) -> float:
    """Share of common structure, for functions doing nontrivial logic with the same names.

    Literal values are abstracted in the tokens, so functions that differ only in their data
    (configuration factories) have no logic to share; and the same shape over different names
    (layers applying their own operations in sequence) is not the same work.
    """
    if min(a.logic, b.logic) < MIN_LOGIC:
        return 0.0
    if len(a.names & b.names) < SIMILAR * len(a.names | b.names) / 2:
        return 0.0
    matcher = SequenceMatcher(None, a.tokens, b.tokens, autojunk=False)
    return matcher.ratio() if matcher.real_quick_ratio() >= SIMILAR else 0.0


def _nested(a: Entity, b: Entity) -> bool:
    return a.path == b.path and (a.qualified_name.startswith(b.qualified_name + ".")
                                 or b.qualified_name.startswith(a.qualified_name + "."))


def near_duplicates(before, after, excluded):
    """A changed function that is a close variant of another function, unless both already
    existed alike in the baseline (also when moved). Exact copies are reported by clone groups."""
    old = {(e.path, e.qualified_name): _Body(e.clone_tokens)
           for e in before.entities if e.clone_tokens}
    old_bodies = {body.tokens for body in old.values()}
    # Tests share one arrange-act-assert skeleton, so their likeness is not a missed reuse.
    pool = [(e, _Body(e.clone_tokens), e.clone_tokens in old_bodies) for e in after.entities
            if e.clone_tokens and e.path not in excluded and not is_test_file(e.path)]
    bodies = {(e.path, e.qualified_name): (body, existed) for e, body, existed in pool}
    reported = set()
    for entity in _changed(before, after, excluded):
        key = (entity.path, entity.qualified_name)
        if key not in bodies:
            continue
        body, existed = bodies[key]
        best, match = SIMILAR, None
        for other, other_body, other_existed in pool:
            pair = (key, (other.path, other.qualified_name))
            if (pair[0] == pair[1] or pair[::-1] in reported or (existed and other_existed)
                    or (entity.clone_hash and entity.clone_hash == other.clone_hash)
                    or _nested(entity, other)):
                continue
            score = _similarity(body, other_body)
            # Both alike already in the baseline: existing debt, not added by this change.
            if score >= best and not (pair[0] in old and pair[1] in old
                                      and _similarity(old[pair[0]], old[pair[1]]) >= SIMILAR):
                best, match = score, other
        if match is not None:
            reported.add((key, (match.path, match.qualified_name)))
            yield Finding(
                "clone",
                f"near-duplicate ({best:.2f}) of {match.path}::{match.qualified_name}: "
                f"{entity.path}::{entity.qualified_name}",
                *key,
            )


def _top_level(entity: Entity) -> bool:
    return "." not in entity.qualified_name and not entity.qualified_name.startswith("__")


def dead_code(before, after, excluded):
    """Production definitions nobody refers to: added by the change, or left behind by it."""
    # Orphaned means production code used it before; losing only test callers is reported by
    # the test-integrity checks.
    was_used = set().union(*(f.references for f in before.files if not is_test_file(f.path)))
    now_used = set().union(*(f.references for f in after.files))
    old = {(e.path, e.qualified_name) for e in before.entities}
    for e in after.entities:
        name = e.qualified_name
        if (e.path in excluded or is_test_file(e.path) or e.path.endswith("__init__.py")
                or not _top_level(e) or name in now_used):
            continue
        if (e.path, name) not in old:
            yield Finding("dead_code", f"new definition is never used: {e.path}::{name}",
                          e.path, name)
        elif name in was_used:
            yield Finding("dead_code", f"definition left unused by the change: {e.path}::{name}",
                          e.path, name)


def needless_abstractions(before, after, excluded):
    """New functions and classes that only pass their arguments on to repository code: a layer
    of indirection. Thin wrappers over external libraries isolate a dependency and are kept."""
    old = {(e.path, e.qualified_name) for e in before.entities}
    internal = _internal_imports(after)  # plus the module's own functions and classes:
    for e in after.entities:               # a module-level object may wrap an external library
        if "." not in e.qualified_name:
            internal[e.path].add(e.qualified_name)

    def wraps(entity):
        return entity.forwards and entity.forwards.split(".")[0] in internal[entity.path]

    methods = defaultdict(list)
    for e in after.entities:
        if e.kind == EntityKind.METHOD:
            methods[e.path, e.qualified_name.rpartition(".")[0]].append(e)
    for e in after.entities:
        if ((e.path, e.qualified_name) in old or e.path in excluded or is_test_file(e.path)
                or "." in e.qualified_name):
            continue
        if e.kind == EntityKind.FUNCTION and wraps(e):
            yield Finding("needless_abstraction",
                          f"new function only forwards to {e.forwards}: {e.path}::{e.qualified_name}",
                          e.path, e.qualified_name)
        elif e.kind == EntityKind.CLASS and not e.bases:
            own = methods[e.path, e.qualified_name]
            if own and all(wraps(m) for m in own):
                targets = ", ".join(sorted({m.forwards for m in own}))
                yield Finding("needless_abstraction",
                              f"new class only forwards to {targets}: {e.path}::{e.qualified_name}",
                              e.path, e.qualified_name)


def _groups(links: dict[str, frozenset[str]], connectors: set[str]) -> list[set[str]]:
    parent = {name: name for name in links}

    def root(name):
        while parent[name] != name:
            name = parent[name]
        return name

    first_user = {}  # imported repository name -> first definition referring to it
    for name, refs in links.items():
        for ref in refs:
            if ref in links:
                parent[root(name)] = root(ref)
            elif ref in connectors:
                parent[root(name)] = root(first_user.setdefault(ref, name))
    groups = defaultdict(set)
    for name in links:
        groups[root(name)].add(name)
    return list(groups.values())


def _internal_imports(snapshot: RepositorySnapshot) -> dict[str, set[str]]:
    """Per module, the local names it imports at module level from the repository itself."""
    packages = {PurePosixPath(f.path).with_suffix("").parts[f.path.startswith("src/")]
                for f in snapshot.files}
    internal = defaultdict(set)
    for file, item, module in named_imports(snapshot):
        if not item.scope and (item.level or module.split(".")[0] in packages):
            internal[file.path].add(item.alias or item.name)
    return internal


def _responsibilities(snapshot: RepositorySnapshot) -> dict[str, list[set[str]]]:
    """Per module, its top-level definitions grouped by what they share: references to each other
    or to the same name imported from the repository. Each group is one responsibility."""
    internal = _internal_imports(snapshot)
    return {file.path: _groups(dict(file.links), internal[file.path]) for file in snapshot.files}


def added_responsibilities(before, after, excluded):
    """A cohesive module (all its definitions form one group) that only gains definitions, among
    them a group of related new ones sharing nothing with what the module already does.

    Toolbox modules of independent helpers and restructured modules are not judged: there a new
    group is the module's nature or a replacement, not a loss of cohesion."""
    old, new = _responsibilities(before), _responsibilities(after)
    for path, groups in new.items():
        if path in excluded or is_test_file(path) or path.endswith("__init__.py"):
            continue
        prior = old.get(path, [])
        existing = set().union(*prior)
        if len(prior) != 1 or not existing <= set().union(*groups):
            continue
        for group in groups:
            if len(group) >= 2 and not group & existing:
                yield Finding(
                    "responsibility_added",
                    f"unrelated group of definitions added ({', '.join(sorted(group))}): {path}",
                    path,
                )


def layer_violations(before, old_edges: frozenset[Edge], new_edges: frozenset[Edge]):
    """A foundation module (other modules build on it, it depends on none of them) starts
    depending on a module fewer modules use: the lower layer now reaches up.

    Instability measures alone (Ce/(Ca+Ce)) flag ordinary orchestration on small real graphs,
    so only this unambiguous inversion is reported; new cycles are reported as cycles.
    """
    production = {f.path for f in before.files if not is_test_file(f.path)}
    edges = [e for e in old_edges if e.source in production and e.target in production]
    fan_in, fan_out = Counter(e.target for e in edges), Counter(e.source for e in edges)
    for edge in sorted(new_edges - old_edges):
        a, b = edge.source, edge.target
        if (a in production and b in production and not fan_out[a] and fan_in[b] < fan_in[a]
                and not cycle_witness(edge, new_edges)):
            yield Finding("layer_violation",
                          f"foundation module depends on a less used one (used by {fan_in[a]} "
                          f"-> used by {fan_in[b]}): {a} -> {b}", a)


def entropy_findings(before, after, excluded, old_edges, new_edges):
    yield from near_duplicates(before, after, excluded)
    yield from dead_code(before, after, excluded)
    yield from needless_abstractions(before, after, excluded)
    yield from added_responsibilities(before, after, excluded)
    yield from layer_violations(before, old_edges, new_edges)
