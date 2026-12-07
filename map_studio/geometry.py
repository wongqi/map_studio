"""Map-local centre-point geometry; ports are finite polygon edges."""

import math

EPS = 1e-8


def cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def on_segment(a, b, p):
    return abs(cross(a, b, p)) <= EPS and all(min(a[i], b[i]) - EPS <= p[i] <= max(a[i], b[i]) + EPS for i in (0, 1))


def intersects(a, b, c, d):
    x, y, u, v = cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)
    return (
        (x * y < 0 and u * v < 0)
        or on_segment(a, b, c)
        or on_segment(a, b, d)
        or on_segment(c, d, a)
        or on_segment(c, d, b)
    )


def location(polygon, p):
    """-1 outside, 0 boundary, 1 strictly inside."""
    inside = False
    for a, b in edges(polygon):
        if on_segment(a, b, p):
            return 0
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return 1 if inside else -1


def edges(polygon):
    return list(zip(polygon, polygon[1:] + polygon[:1]))


def area(polygon):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in edges(polygon)) / 2


def validate_polygon(polygon):
    if not isinstance(polygon, list) or len(polygon) < 3 or len(polygon) > 512:
        raise ValueError("polygon needs 3..512 vertices")
    for p in polygon:
        point(p)
    if len({tuple(p) for p in polygon}) != len(polygon) or abs(area(polygon)) <= EPS:
        raise ValueError("polygon has repeated vertices or zero area")
    pairs = edges(polygon)
    for i, (a, b) in enumerate(pairs):
        for j, (c, d) in enumerate(pairs):
            if j <= i or j == i + 1 or (i == 0 and j == len(pairs) - 1):
                continue
            if intersects(a, b, c, d):
                raise ValueError("polygon self-intersects")


def point(value):
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value)
    ):
        raise ValueError("point must be two finite numbers")
    return value
