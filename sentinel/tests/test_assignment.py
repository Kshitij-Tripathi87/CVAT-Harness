from itertools import combinations, permutations

from sentinel.eval.assignment import linear_sum_assignment


def brute_force(cost):
    n, m = len(cost), len(cost[0])
    best, best_cost = None, float("inf")
    if n <= m:
        for perm in permutations(range(m), n):
            best_cost = min(best_cost, sum(cost[i][perm[i]] for i in range(n)))
    else:  # choose which rows participate, then assign them to all columns
        for rows in combinations(range(n), m):
            for perm in permutations(range(m)):
                best_cost = min(best_cost, sum(cost[r][perm[k]] for k, r in enumerate(rows)))
    return best_cost


def total(cost, pairs):
    return sum(cost[r][c] for r, c in pairs)


def test_matches_brute_force_square():
    cost = [[4.0, 1.0, 3.0], [2.0, 0.0, 5.0], [3.0, 2.0, 2.0]]
    pairs = linear_sum_assignment(cost)
    assert len(pairs) == 3
    assert abs(total(cost, pairs) - brute_force(cost)) < 1e-9


def test_matches_brute_force_rectangular():
    cost = [[1.0, 5.0, 2.0, 9.0], [7.0, 2.0, 6.0, 3.0]]
    pairs = linear_sum_assignment(cost)
    assert len(pairs) == 2
    assert abs(total(cost, pairs) - brute_force(cost)) < 1e-9


def test_tall_matrix():
    cost = [[1.0, 9.0], [5.0, 2.0], [4.0, 4.0]]
    pairs = linear_sum_assignment(cost)
    assert len(pairs) == 2
    assert abs(total(cost, pairs) - brute_force(cost)) < 1e-9


def test_deterministic_on_ties():
    cost = [[1.0, 1.0], [1.0, 1.0]]
    assert linear_sum_assignment(cost) == linear_sum_assignment(cost)


def test_empty():
    assert linear_sum_assignment([]) == []
    assert linear_sum_assignment([[]]) == []