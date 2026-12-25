# SPDX-License-Identifier: GPL-3.0-or-later
"""Pass a corner of metal at 45°, as close as the rule and the grid allow (#406).

The gray around a corner is round. Seen from the corner, the points at x + y = c, outward positive, are one line
at 45°. A side of the drawing may lie at c = ``closest(space, grid)`` or further out. The sides of a Path are
``half(...)`` away from its center line, in the same measure, and the center line of a Polygon side is the side itself.

Along the metal the center line keeps ``far`` = spacing + half of the width. So it turns to 45° and back at

    (c - far, far) and (far, c - far),  c = closest + half.

Nothing here adds a corner. These are only more places that pull the pointer, see drawing_snap. An ``area`` is the
one of path_keepout: ``hits`` and ``entry`` tell where any bend has room, ``clear`` what a way at 45° alone needs.
"""
from functools import lru_cache
from math import isqrt, sqrt
from typing import NamedTuple

from . import path_grid
from .snap_pick import ENTER, LEAVE, RULE, Place
from .tech import pya


class Corner(NamedTuple):
    """A convex corner of metal with sides along the axes. ``x`` and ``y``, 1 or -1, point away from the metal."""
    at: pya.Point
    x: int
    y: int

    def line(self, p):
        """On which line at 45° in front of the corner a point lies."""
        return self.x * (p.x - self.at.x) + self.y * (p.y - self.at.y)

    def point(self, x, y):
        """From the distances outward."""
        return pya.Point(self.at.x + self.x * x, self.at.y + self.y * y)

    def out(self, p, axis):
        return self.y * (p.y - self.at.y) if axis else self.x * (p.x - self.at.x)


@lru_cache(maxsize=64)
def closest(space, grid):
    """The first line on the grid that is at least the spacing away from the corner."""
    return (isqrt(-(-2 * space * space // grid ** 2) - 1) + 1) * grid if space else 0


@lru_cache(maxsize=64)
def half(width, grid, minimum):
    """From the center line of a wire at 45° to its sides, while its flush end is still open.

    The outline has to be on the grid, so it is a little wider than the wire, see path_grid.
    """
    far = 20 * (-(-width // grid)) * grid
    path = pya.Path([pya.Point(0, 0), pya.Point(far, far)], width)
    _, widths = path_grid.polygon_with_widths(path, grid, minimum)
    return round(max(widths) / sqrt(2))


def shortest(width, grid, slanted):
    """The shortest open end behind a bend of 45°, along x or y. Its outer side has to be as long as the wire is wide."""
    if slanted:
        least = width / sqrt(2) + half(width, grid, width) / 2 - width // 2
    else:
        least = width + width // 2 + width * sqrt(2) // -2 // grid * grid
    return -(-round(least) // grid) * grid


def corners(polygons, box):
    """The corners of metal in a box."""
    if not polygons:
        return []
    region = pya.Region(polygons)
    if any(p.num_points() > 40 for p in polygons):
        region &= pya.Region(box.enlarged(100))  # A supply net can have thousands. The cut lies outside of the box.
    found = []
    for polygon in region.merged().each():
        points = list(polygon.each_point_hull())
        for a, p, b in zip(points[-1:] + points[:-1], points, points[1:] + points[:1]):
            if not box.contains(p):
                continue
            u, v = p - a, b - p
            if not u.sprod(v) and (not u.x or not u.y) and u.vprod(v) < 0:  # The hull runs clockwise.
                found.append(Corner(p, 1 if u.x > 0 or v.x < 0 else -1, 1 if u.y > 0 or v.y < 0 else -1))
    return found


class Turn(NamedTuple):
    """How a center line passes one corner."""
    corner: Corner
    line: int  # The closest one.
    far: int  # Along the sides of the metal.
    space: int

    def turn(self, axis):
        """The place on the border along an axis where the way at 45° begins, or where the one from the other side ends."""
        return self.corner.point(*(((self.far, self.line - self.far) if axis else (self.line - self.far, self.far))))

    def back(self, start, way):
        """Where a way at 45° from the start reaches the border of the side behind the corner, or None."""
        c = self.corner
        if way.x * c.x == way.y * c.y or not self.line <= c.line(start) < 2 * self.far:
            return None
        axis = 0 if way.x == c.x else 1
        n = self.far - c.out(start, axis)
        return start + way * n if n > 0 else None


def turns(area, p, width, h):
    """All corners around a point, for a drawing of this width whose sides at 45° are ``h`` away from the line."""
    key = p.x, p.y, width, h
    found = area.turns.get(key)
    if found is None:
        if len(area.turns) > 50:
            area.turns.clear()  # One motion asks for the same few points again and again.
        found = area.turns[key] = []
        for shapes, space in area.sides:
            near = pya.Box(p, p).enlarged(2 * space + width)  # Twice as far as a way along the metal is.
            for corner in corners([s.polygon for s in shapes.each_touching(near)], near):
                found.append(Turn(corner, closest(space, area.grid) + h, space + width // 2, space))
    return found


def _along(area, start, point, near, h):
    """The places where a way at 45° passes one of the corners near it, on the way from the start along an axis.

    The way runs on the border beside the metal. Where a second corner on the other side leaves only a gap, the
    last place that still keeps its distance from that one counts as well. Returns [(point, direction, Turn)].
    """
    d = point - start
    if bool(d.x) == bool(d.y):
        return []
    axis = int(not d.x)
    sign, found = 1 if d.x + d.y > 0 else -1, []
    step = pya.Vector(0, sign) if axis else pya.Vector(sign, 0)
    for t in near:
        c = t.corner
        if (c.y if axis else c.x) != sign or c.out(start, 1 - axis) != t.far:
            continue
        first = t.turn(axis)
        way = pya.Vector(-c.x, sign) if axis else pya.Vector(sign, -c.y)
        slack = [o.corner.line(first) - o.line for o in near if (o.corner.x, o.corner.y) == (-c.x, -c.y)]
        for q in [first, *(first + step * n for n in slack if n > 0)]:
            if (q - start).sprod(d) > 0 and not area.hits(q) and area.clear(q, way, 2 * t.far - t.line, h):
                found.append((q, way, t))
    return found


def begins(area, start, q, near, width, h, borders=((), ())):
    """The Places, per axis, where a way that runs beside metal up to ``q`` can turn to 45° in front of a corner."""
    result, found = ([], []), turns(area, q, width, h)
    for axis in (0, 1) if found else ():
        across, at = (q.x, start.x) if axis else (q.y, start.y)
        levels = {at} if abs(across - at) <= LEAVE * near.px else set()
        levels |= {b.at for b in borders[1 - axis] if abs(b.at - across) <= ENTER * near.px} or {across}
        for level in levels:
            a, b = (pya.Point(level, p.y) if axis else pya.Point(p.x, level) for p in (start, q))
            result[axis].extend(Place(p.y if axis else p.x, RULE, near.wall, t.space)
                                for p, _, t in _along(area, a, b, found, h))
    return result


def returns(area, start, p, near, width, h):
    """The Places along x, on the way at 45° from the start to ``p``, where it can go on along the side behind a corner."""
    way = pya.Vector((p.x > start.x) - (p.x < start.x), (p.y > start.y) - (p.y < start.y))
    found = [(t.back(start, way), t.space) for t in turns(area, p, width, h)]
    return [Place(q.x, RULE, near.wall, space) for q, space in found if q and not area.hits(q)]


def tangents(area, start, target, px, reach, width, h, least=0, bend=True):
    """Ends of a way at 45° past a corner, up to ``reach`` from the target. It comes from the start or has one ``bend``.

    Directly from the start it is at least ``least`` long.
    """
    ways, found, grid = [], [], area.grid
    for t in turns(area, target, width, h):
        c = t.corner
        x, y, old = c.out(target, 0), c.out(target, 1), c.line(start)
        line = max(t.line, round((x + y) / grid) * grid)
        if line >= 2 * t.far:
            continue
        x = (x + line - y) / 2
        if t.line <= old < 2 * t.far and abs(old - line) <= ENTER * px:
            line, bends = old, [(start, least)]
        elif bend and line - t.far <= x <= t.far:
            short = shortest(width, grid, True)
            bends = [(c.point(line - c.out(start, 1), c.out(start, 1)), short),
                     (c.point(c.out(start, 0), line - c.out(start, 0)), short)]
        else:
            continue
        x = round(min(t.far, max(line - t.far, x)) / grid) * grid
        if c.point(x, line - x).distance(target) > reach:
            continue
        for corner, short in bends:
            d, leg = c.point(x, line - x) - corner, corner - start
            if not d.x or corner != start and (leg.length() < width or leg.sprod(d) < 0):
                continue
            way, n = pya.Vector(1 if d.x > 0 else -1, 1 if d.y > 0 else -1), max(abs(d.x), short)
            q = corner + way * n
            if n == abs(d.x) or max(c.out(q, 0), c.out(q, 1)) <= t.far:
                ways.append((q.sq_distance(target), len(ways), q, corner, way, n))
    for _, _, q, corner, way, n in sorted(ways, key=lambda w: w[:2]):
        if (corner == start or not area.hits(corner) and area.entry(start, corner) is None) and area.clear(corner, way, n, h):
            found.append(q)
            if len(found) == 2:
                break
    return found


def shown(area, a, b, width, h):
    """What to mark on the last part of a drawing from a to b.

    That is (the Turn it passes at the closest distance or None, the way at 45° on from b or None, whether b is behind a corner).
    The way is (its direction, where it reaches the border behind the corner). That place is None where the wire cannot
    end or turn: too close to other metal, or too close behind the bend.
    """
    d = b - a
    if not d.x or not d.y:
        for q, way, t in _along(area, a, b, turns(area, b, width, h), h):
            if q == b:
                end = t.back(b, way)
                if end and (area.hits(end) or width and abs(end.x - b.x) < shortest(width, area.grid, True)):
                    end = None
                return None, (way, end), False
        return None, None, False
    if abs(d.x) != abs(d.y):
        return None, None, False
    found = [t for t in turns(area, b, width, h)
             if (t.corner.x * d.x < 0) != (t.corner.y * d.y < 0)]
    way = pya.Vector(1 if d.x > 0 else -1, 1 if d.y > 0 else -1)
    node = any(q is not None and q == b for q in (t.back(a, way) for t in found))
    # The foot of the corner on the line has to be on this part.
    found = [t for t in found if t.corner.line(a) == t.line and (t.corner.at - a).sprod(d) >= 0 >= (t.corner.at - b).sprod(d)]
    return min(found, key=lambda t: t.corner.at.sq_distance(b), default=None), None, node
