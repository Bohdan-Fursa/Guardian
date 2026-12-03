"""Evidence of new bypass paths in the supported structured CFG subset."""

from collections import Counter
from hashlib import sha256

from guardian.pdg import operations


def profile(function):
    nodes = operations(function)
    reachable = set()
    pending = [0] if nodes else []
    while pending:
        i = pending.pop()
        if i not in reachable:
            reachable.add(i)
            pending.extend(nodes.successors[i] - reachable)

    def digest(key):
        return sha256(key.encode()).hexdigest()

    keys = [digest(node.key) for node in nodes]
    contexts = [tuple((keys[parent], side) for parent, side in path)
                for path in nodes.branch_paths]
    # Statement kind and branch nesting, without the content of conditions or values.
    shapes = [tuple((nodes[parent].key.split('(')[0], side) for parent, side in path)
              for path in nodes.branch_paths]
    statements = tuple((keys[i], contexts[i]) for i in sorted(reachable))
    exits = []
    for i, node in enumerate(nodes):
        # Only silent exits can skip work unnoticed; a raise is a visible failure, usually a
        # new validation, and the caller observes it.
        if i not in reachable or not node.key.startswith(tuple(
            f'Module(body=[{kind}' for kind in ('Return', 'Break', 'Continue')
        )):
            continue
        # A later statement in the same lexical loop can be bypassed by this exit.
        loop = next((p for p in reversed(node.controls) if nodes[p].key.startswith(tuple(
            f'{kind}(' for kind in ('For', 'AsyncFor', 'While')
        ))), None)
        local_exit = node.key.startswith(('Module(body=[Break', 'Module(body=[Continue'))
        later = tuple(keys[j] for j in sorted(reachable) if j > i and (
            not local_exit or loop in nodes[j].controls
        ) and contexts[j][:len(contexts[i])] != contexts[i])
        # Unconditional exits can make the suffix unreachable in the new CFG.
        if not contexts[i]:
            later = tuple(keys[j] for j in range(i + 1, len(nodes)))
        kind = node.key.removeprefix('Module(body=[').split('(')[0]
        exits.append((keys[i], contexts[i], later, (kind, shapes[i])))
    return statements, tuple(exits)


def changes(old, new):
    old_statements, old_exits = old
    new_statements, new_exits = new
    old_counts = Counter(key for key, _ in old_statements)
    new_counts = Counter(key for key, _ in new_statements)
    old_contexts = dict(old_statements)
    skipped = [{k for k in later if old_counts[k] == 1} for _, _, later, _ in new_exits]
    free, pair = set(range(len(old_exits))), {}
    # Pair each exit with an old counterpart: first identical statements in the same branch,
    # then exits of the same kind and nesting whose value, exception type or condition changed,
    # cheapest pairs first so one new exit cannot shift every following pairing.
    for i, (key, ctx, _, _) in enumerate(new_exits):
        j = next((j for j in sorted(free) if old_exits[j][:2] == (key, ctx)), None)
        if j is not None:
            pair[i] = j
            free.discard(j)
    costs = sorted(
        (len(skipped[i] - set(old_exits[j][2])), i, j)
        for i in range(len(new_exits)) if i not in pair
        for j in free if old_exits[j][3] == new_exits[i][3]
    )
    for _, i, j in costs:
        if i not in pair and j in free:
            pair[i] = j
            free.discard(j)
    # An exit is a new bypass when it can skip existing operations its counterpart could not.
    bypasses = sum(
        bool(skipped[i] - (set(old_exits[pair[i]][2]) if i in pair else set()))
        for i in range(len(new_exits))
    )
    restricted = sum(
        old_counts[key] == new_counts[key] == 1
        and (len(ctx) > len(old_contexts[key]) or any(
            (parent, "orelse" if side == "body" else "body") in old_contexts[key]
            for parent, side in ctx
        ))
        for key, ctx in new_statements
    )
    return bypasses, restricted
