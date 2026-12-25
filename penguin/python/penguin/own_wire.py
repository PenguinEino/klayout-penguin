# SPDX-License-Identifier: GPL-3.0-or-later
"""The earlier parts of a wire in work, which keep their minimum spacing from its end (#445).

M1.S1 and the like also count between two sides of one shape. So a part of the wire closes the places around it to
the next one, like metal of another net does. Two things differ:

- The part that ends at the last corner is no obstacle. The next one begins in it.
- The part before that one, and every earlier one, only counts on the side from which the wire came. The wire has
  left it with a bend, and whatever goes on ahead of that bend never faces it. This makes small steps possible.

Parts before a via lie on the way of the same wire as well. The wire has left them for another layer, so they count on
every side, and only on their own layer.

With d along a part and q the end of the part after it, the center of the wire can only be closed out at p where
(p - q) * d < 0. Its metal reaches back by half of the width, so the border for metal is that much further back.
"""
from math import hypot, pi, tan, atan2

from . import convex_sum
from .tech import pya


def corners(points):
    """The ends of the straight parts of a wire."""
    points = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
    found = points[:1]
    for p, q in zip(points[1:], points[2:]):
        a, b = p - found[-1], q - p
        if a.vprod(b) or a.sprod(b) < 0:
            found.append(p)
    return found + points[-1:] if len(points) > 1 else found


def _way(d):
    """A direction. Along an axis and at 45° its parts are 1, 0 or -1."""
    if not d.x or not d.y or abs(d.x) == abs(d.y):
        return pya.DVector((d.x > 0) - (d.x < 0), (d.y > 0) - (d.y < 0))
    return pya.DVector(d.x, d.y) * (1 / hypot(d.x, d.y))


def _beyond(width, before, after):
    """How far the metal of a part goes on at a corner."""
    turn = abs(atan2(before.vprod(after), before.sprod(after)))
    return round(width / 2 * min(1, tan(min(turn, pi / 2) / 2)))


def _cut(region, q, way, back):
    """What of a region lies more than ``back`` steps of a direction behind a point."""
    box = region.bbox()
    far = box.width() + box.height() + abs(q.x - box.center().x) + abs(q.y - box.center().y) + 1000
    a, side = pya.DPoint(q.x, q.y) - way * back, pya.DVector(-way.y, way.x) * far
    points = a + side, a - side, a - side - way * far, a + side - way * far
    return region & pya.Region(pya.Polygon([pya.Point(round(p.x), round(p.y)) for p in points]))


class Earlier:
    """The earlier parts of a wire with some fixed points. Without any, it is false."""

    def __init__(self, path, outline, before=None):
        """``outline`` gives the metal of a Path, on the grid also at 45°. ``before`` is its metal up to the last via."""
        points, width = corners(list(path.each_point())), path.width
        self.width, self.parts, self.metal, self._closed, self._gaps = width, [], pya.Region(), {}, {}
        self.before = pya.Region()
        ways = [b - a for a, b in zip(points, points[1:])]
        if before is not None and not before.is_empty():
            wire = pya.Region(outline(path)) if ways else pya.Region(pya.Box(points[0], points[0]).enlarged(1))
            self.before = before.merged().not_interacting(wire)
        if len(ways) < 2:
            self.metal = self.before
            return
        self.metal = pya.Region(outline(path))
        bodies = []
        for i, way in enumerate(ways):
            slanted = way.x and way.y  # On the grid such a part is a little wider.
            ends = [_beyond(width, way, ways[k]) if 0 <= k < len(ways) else 0 for k in (i - 1, i + 1)]
            body = pya.Region(pya.Path(points[i:i + 2], width * 6 // 5 if slanted else width, *ends).polygon())
            bodies.append(body & self.metal if slanted else body)
        last = bodies[-1]
        for i, way in enumerate(ways[:-1]):
            metal = bodies[i] - bodies[i + 1]  # What the next part covers does not face anything itself.
            # A wire that runs into itself, or back over itself, has joined that part.
            joined = (not metal.interacting(last).is_empty() if i < len(ways) - 2 else
                      not way.vprod(ways[-1]) and way.sprod(ways[-1]) < 0)
            if not joined and not metal.is_empty():
                self.parts.append((metal, points[i + 2], _way(way)))
        self.metal += self.before

    def __bool__(self):
        return bool(self.parts) or not self.before.is_empty()

    def closed(self, space, pen=(0, 0, 0, 0)):
        """The places closed to other metal, or to the center of a ``pen``, see convex_sum.grown. Computed once."""
        key = space, tuple(pen)
        if key not in self._closed:
            if not any(pen):
                self._gaps[space] = [_cut(convex_sum.grown(metal, space), q, way, self.width // 2) for metal, q, way in self.parts]
                found = convex_sum.grown(self.before, space)
                for gap in self._gaps[space]:
                    found += gap
            else:
                self.closed(space)
                found = convex_sum.grown(self.before, space, pen)
                for gap, (_, q, way) in zip(self._gaps[space], self.parts):
                    found += _cut(convex_sum.grown(gap, 0, pen), q, way, 0)
            self._closed[key] = found.merged()
        return self._closed[key]

    def covers(self, p):
        return any(polygon.inside(p) for metal in (self.before, *(part[0] for part in self.parts)) for polygon in metal.each())

    def near(self, box):
        """The metal of the wire at a box."""
        return [polygon for polygon in self.metal.each() if polygon.touches(box)]
