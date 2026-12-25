# SPDX-License-Identifier: GPL-3.0-or-later
"""Grid-aligned miter outlines for integer horizontal, vertical and 45° paths."""
from itertools import groupby
from math import isqrt, sqrt

from .tech import pya


class _Line:
    """Outward normal (x, y), with x*X + y*Y = k in grid units."""

    def __init__(self, normal, point, span, grid, cap=False):
        self.x, self.y = normal
        self.diagonal = bool(self.x and self.y)
        self.center = self.x * point.x + self.y * point.y
        self.extension = span // 2 if cap else None
        # Exact ceil(span * |normal| / 2), even for odd widths and large DBU.
        squared = span * span * (2 if self.diagonal else 1)
        offset = isqrt((squared - 1) // 4) + 1 if squared else 0
        self.k = (self.center + offset + grid - 1) // grid

    def corner(self, other, grid):
        d = self.x * other.y - self.y * other.x
        x = self.k * other.y - self.y * other.k
        y = self.x * other.k - self.k * other.x
        if not d or x % d or y % d:
            raise ValueError("Path has no grid miter")
        x, y = (x // d) * grid, (y // d) * grid
        if max(abs(x), abs(y)) > 2**31 - 1:
            raise ValueError("Path corner exceeds DBU range")
        return pya.Point(x, y)


def _join_diagonals(lines, grid):
    # The intersection of X+Y=a and X-Y=b is on-grid iff a,b have
    # the same parity. Include both end caps in this circular adjacency.
    start = next((i for i, line in enumerate(lines) if not line.diagonal), 0)
    for diagonal, group in groupby(lines[start:] + lines[:start], lambda line: line.diagonal):
        if not diagonal:
            continue
        run = list(group)
        # Resolve equal-cost choices from the geometry, independently of
        # travel direction and translation by a whole grid step.
        anchor = min(run, key=lambda line: (line.x, line.y, line.k))
        choices = []
        for parity in (0, 1):
            extra = [(line.k - parity) % 2 for line in run]
            caps = 0
            for line, step in zip(run, extra):
                if line.extension is not None:
                    distance = (line.k + step) * grid - line.center
                    if distance**2 > 2 * (line.extension + grid)**2:
                        break
                    caps += step
            else:
                # Prefer flush caps first, then minimal lateral growth.
                choices.append((caps, sum(extra), (anchor.k - parity) % 2, extra))
        if not choices:
            raise ValueError("Diagonal path caps need more than one grid step")
        for line, step in zip(run, min(choices)[-1]):
            line.k += step


def _outline(lines, grid):
    points = [lines[i-1].corner(line, grid) for i, line in enumerate(lines)]
    edges = []
    for line, a, b in zip(lines, points, points[1:] + points[:1]):
        # A turn can consume an entire short side or even reverse it.
        if (b.x - a.x)*line.y - (b.y - a.y)*line.x <= 0:
            raise ValueError("Path segment too short for a miter")
        edges.append(pya.Edge(a, b))
    # Reject even a point touch between non-adjacent sides. A merged
    # region could silently fill a loop or split a pinched corner.
    active = []
    for i, edge in sorted(enumerate(edges), key=lambda item: item[1].bbox().left):
        x = edge.bbox().left
        active = [(j, e) for j, e in active if e.bbox().right >= x]
        for j, previous in active:
            if abs(j - i) not in (1, len(edges)-1) and edge.intersects(previous):
                raise ValueError("Path outline crosses or touches itself")
        active.append((i, edge))
    return pya.Polygon(points)


def polygon_with_widths(path, grid, minimum=0):
    """Return (polygon, sorted distinct diagonal normal widths in DBU).

    Original centerline and extensions are minimum constraints. A cap can
    grow outwards by at most one grid pitch. Unsupported shapes raise ValueError.
    """
    if not isinstance(path, pya.Path) or not isinstance(grid, int) or not isinstance(minimum, int):
        raise ValueError("Use an integer DBU path, grid and minimum width")
    width = max(path.width, minimum)
    if grid <= 0 or width <= 0 or minimum < 0:
        raise ValueError("Choose a positive path width and grid")
    if path.is_round() or min(path.bgn_ext, path.end_ext) < 0:
        raise ValueError("Use nonnegative straight path caps")
    left, right = [], []
    first = last = direction = None
    for point in path.each_point():
        if last is None:
            first = last = point
            continue
        dx, dy = point.x - last.x, point.y - last.y
        if not dx and not dy:
            continue
        if dx and dy and abs(dx) != abs(dy):
            raise ValueError("Use 0°, 45° or 90° path segments")
        ux, uy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
        if direction and direction[0]*ux + direction[1]*uy < 0:
            raise ValueError("Keep path turns at 90° or less")
        if direction is None:
            begin = _Line((-ux, -uy), first, 2*path.bgn_ext, grid, cap=True)
        if (ux, uy) != direction:
            left.append(_Line((-uy, ux), last, width, grid))
            right.append(_Line((uy, -ux), last, width, grid))
        direction, last = (ux, uy), point
    if not direction:
        raise ValueError("Draw a nonzero path segment")
    end = _Line(direction, last, 2*path.end_ext, grid, cap=True)
    lines = [begin, *left, end, *reversed(right)]
    _join_diagonals(lines, grid)
    result = _outline(lines, grid)
    widths = {(a.k + b.k)*grid / sqrt(2) for a, b in zip(left, right) if a.diagonal}
    return result, tuple(sorted(widths))


def polygon(path, grid, minimum=0):
    return polygon_with_widths(path, grid, minimum)[0]
