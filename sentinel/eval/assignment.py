"""Min-cost one-to-one assignment (Hungarian / Kuhn-Munkres), pure Python.

No SciPy dependency: works offline on any Windows device. O(n^2 m) for an
n x m cost matrix. Ties resolve deterministically to the lowest indices.
"""

from __future__ import annotations

from typing import Sequence


def linear_sum_assignment(cost: Sequence[Sequence[float]]) -> list[tuple[int, int]]:
    """Return the min-total-cost assignment as sorted (row, col) pairs."""
    n = len(cost)
    if n == 0:
        return []
    m = len(cost[0])
    if m == 0:
        return []
    if m < n:  # transposed solve keeps the algorithm's n <= m invariant
        pairs = linear_sum_assignment([[cost[i][j] for i in range(n)] for j in range(m)])
        return sorted((r, c) for c, r in pairs)

    inf = float("inf")
    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)  # p[j] = row (1-based) matched to column j
    way = [0] * (m + 1)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], inf, 0
            row = cost[i0 - 1]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = row[j - 1] - u[i0] - v[j]
                    if cur < minv[j] - 1e-12:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta - 1e-12:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    return sorted((p[j] - 1, j - 1) for j in range(1, m + 1) if p[j])