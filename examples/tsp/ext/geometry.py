"""Distances and a brute-force oracle (for tests), wrapping math and itertools."""
import itertools
import math

from predicate.ffi import pure_fn


@pure_fn
def matrix(xy):
    """Integer Euclidean distance matrix (rounded)."""
    return [[round(math.hypot(ax - bx, ay - by)) for (bx, by) in xy] for (ax, ay) in xy]


@pure_fn
def brute_force_optimum(xy):
    """Exact optimum by enumerating every tour that starts at city 0."""
    m = matrix(xy)
    n = len(xy)
    best = None
    for perm in itertools.permutations(range(1, n)):
        tour = (0,) + perm
        cost = sum(m[tour[i]][tour[(i + 1) % n]] for i in range(n))
        best = cost if best is None else min(best, cost)
    return best


@pure_fn
def mst_weight(m, nodes):
    """Test oracle: MST weight over `nodes` (Prim's algorithm with heapq). The program's own
    spanning tree is written in .pred (vocab.pred: spanning_tree_weight)."""
    import heapq
    nodes = list(nodes)
    if len(nodes) < 2:
        return 0
    seen = {nodes[0]}
    heap = [(m[nodes[0]][v], v) for v in nodes[1:]]
    heapq.heapify(heap)
    total = 0
    while heap and len(seen) < len(nodes):
        w, v = heapq.heappop(heap)
        if v in seen:
            continue
        seen.add(v)
        total += w
        for u in nodes:
            if u not in seen:
                heapq.heappush(heap, (m[v][u], u))
    return total

