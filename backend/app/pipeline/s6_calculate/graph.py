"""
Metric dependency graph; cycle check at start-up; downstream recompute set.

`deps` maps each metric key to its input keys. An input that is itself a metric key is an edge; anything else
(a field key, case.price) is a leaf. Order is deterministic: catalogue order, dependencies first.

Inputs:   registry
Outputs:  topological order
Tests:    cycle raises at start-up (tests/test_calculations.py)
Design:   docs/design.md §4.7
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable, Mapping


class CycleError(ValueError):
    """The metric catalogue has a dependency cycle. Raised when the registry loads."""


def topological_order(deps: Mapping[str, Iterable[str]]) -> list[str]:
    edges = {n: [d for d in deps[n] if d in deps] for n in deps}
    state: dict[str, str] = {}
    order: list[str] = []

    def visit(node: str, path: list[str]) -> None:
        if state.get(node) == "done":
            return
        if state.get(node) == "active":
            cycle = path[path.index(node):] + [node]
            raise CycleError("metric dependency cycle: " + " -> ".join(cycle))
        state[node] = "active"
        for dep in edges[node]:
            visit(dep, path + [node])
        state[node] = "done"
        order.append(node)

    for node in edges:
        visit(node, [])
    return order


def downstream(deps: Mapping[str, Iterable[str]], changed: Iterable[str]) -> list[str]:
    """Metrics that depend, directly or through other metrics, on any changed key. Topological order."""
    deps = {n: list(d) for n, d in deps.items()}
    dirty = set(changed)
    hit: list[str] = []
    for node in topological_order(deps):
        if any(d in dirty for d in deps[node]):
            hit.append(node)
            dirty.add(node)
    return hit
