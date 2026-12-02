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
    statements = tuple((keys[i], contexts[i]) for i in sorted(reachable))
    exits = []
    for i, node in enumerate(nodes):
        if i not in reachable or not node.key.startswith(tuple(
            f'Module(body=[{kind}' for kind in ('Return', 'Break', 'Continue', 'Raise')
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
        exits.append((keys[i], contexts[i], later))
    return statements, tuple(exits)


def changes(old, new):
    old_statements, old_exits = old
    new_statements, new_exits = new
    old_counts = Counter(key for key, _ in old_statements)
    new_counts = Counter(key for key, _ in new_statements)
    old_contexts = dict(old_statements)
    old_exit_counts = Counter((key, ctx) for key, ctx, _ in old_exits)
    bypasses = 0
    for key, ctx, later in new_exits:
        if old_exit_counts[key, ctx]:
            old_exit_counts[key, ctx] -= 1
        elif any(old_counts[k] == 1 for k in later):
            bypasses += 1
    restricted = sum(
        old_counts[key] == new_counts[key] == 1
        and (len(ctx) > len(old_contexts[key]) or any(
            (parent, "orelse" if side == "body" else "body") in old_contexts[key]
            for parent, side in ctx
        ))
        for key, ctx in new_statements
    )
    return bypasses, restricted
