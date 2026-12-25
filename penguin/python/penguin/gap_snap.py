# SPDX-License-Identifier: GPL-3.0-or-later
"""Skip the illegal gap in front of other metal.

A wire that approaches metal of its own net first violates the spacing rule and
is legal again once both touch. In the outer half of that gap the end of the wire
rests at the exact spacing, where it can be clicked. In the inner half it goes to
the metal and joins. In front of any other metal it always stops at the spacing. Only positions are proposed here. The caller checks each of them with the
same check as its preview.
"""
from typing import NamedTuple

import pya

from . import snap_pick
from .wording import pick


class Switch:
    """Rest at the edge of the gap, or join. The closer one wins, and the current one a bit longer."""

    def __init__(self):
        self.joined = {}

    def joins(self, gap, space, key=0, rim=0):
        """Is the metal closer than the edge of the gap? ``rim`` are the pixels before the gap, see rim()."""
        more = rim * snap_pick.SWITCH / snap_pick.ENTER if rim else space * .16
        # In a gap of a few pixels both places still have to be within reach.
        more = min(more, space * .16) * (1 if self.joined.get(key) else -1)
        self.joined[key] = gap < (space + more) / 2
        return self.joined[key]


switch = Switch()


def rim(ed):
    """How far before the gap its edge already pulls."""
    return round(snap_pick.ENTER * snap_pick.pixel(ed))


def label(touched):
    return pick("接続", "Connect") if touched else pick("最小間隔", "Minimum spacing")


class Side(NamedTuple):
    """One moving side of a wire or box: where it is and what it sweeps."""
    axis: int  # 0 moves along x, 1 along y.
    sign: int
    at: int
    low: int  # Extent on the other axis.
    high: int


class Stop(NamedTuple):
    shift: int  # Signed displacement on the axis.
    joins: object  # The point on the metal that is touched, or None.


def leg(a, b, width):
    """The free end of the last segment of a flush path."""
    if a == b or a.x != b.x and a.y != b.y:
        return None
    axis = int(a.x == b.x)
    along, across = (b.y, b.x) if axis else (b.x, b.y)
    start = a.y if axis else a.x
    return Side(axis, 1 if along > start else -1, along, across - width // 2, across + width // 2)


def corner(fixed, point):
    """Both free sides of a box."""
    if fixed.x == point.x or fixed.y == point.y:
        return []
    box = pya.Box(fixed, point)
    return [Side(0, 1 if point.x > fixed.x else -1, point.x, box.bottom, box.top),
            Side(1, 1 if point.y > fixed.y else -1, point.y, box.left, box.right)]


def _point(axis, along, across):
    return pya.Point(across, along) if axis else pya.Point(along, across)


def _friendly(work, nets, layer, point):
    """``nets`` are those of the drawing, or a function that tells whether the metal at a point belongs to it."""
    if callable(nets):
        return nets(layer, point)
    owners = work.probe(layer, point)
    if not owners:
        return work.loose(layer, point)
    return owners <= nets if nets else len(owners) == 1


def stops(work, nets, layer, side, step, reach=0, calm=False):
    """Joining positions first, then the nearest legal distance.

    In the outer half of a gap that can be joined, the legal distance is first.
    So it is up to ``reach`` in front of the gap, as the only position. A ``calm``
    side violates nothing, so only that edge in front of it counts.
    """
    axis, sign, at, low, high = side
    space = work.clearance(layer, True)
    limit = space + reach
    ahead = None
    area = pya.Box(_point(axis, at, low), _point(axis, at + sign * limit, high))
    joins, gaps = [], []
    for shape in work._index[layer].each_touching(area):
        polygon = shape.polygon
        friendly = None
        for edge in polygon.each_edge():
            p, q = (edge.p1, edge.p2) if axis else (pya.Point(edge.y1, edge.x1), pya.Point(edge.y2, edge.x2))
            # Now x runs along the edge and y towards it.
            if p.y != q.y or not 0 <= (p.y - at) * sign < limit:
                continue
            a, b = max(low, min(p.x, q.x)), min(high, max(p.x, q.x))
            # KLayout keeps the material on the right. Skip the far sides.
            faces = 1 if (q.x > p.x) == bool(axis) else -1
            if a >= b or faces == sign:
                continue
            touch = _point(axis, p.y, (a + b) // 2)
            if friendly is None:
                friendly = _friendly(work, nets, layer, polygon.point_hull(0))
            gap = abs(p.y - at)
            if not friendly and (calm or gap >= space):
                continue
            if friendly:
                ahead = gap if ahead is None else min(gap, ahead)
            if friendly and gap < space:
                # Flush contact first. A partly covered end needs to go deeper,
                # until no narrow place is left beside the corner.
                for depth in (0, (high - low) // 2, high - low, 2 * (high - low)):
                    shift = (gap + depth + step - 1) // step * step
                    joins.append((shift, Stop(sign * shift, touch)))
            for wide in (False, True):
                back = work.clearance(layer, wide) - gap
                if back > 0 and not calm or friendly and -reach <= back <= 0:
                    back = -(-back // step) * step
                    gaps.append(((wide, abs(back)), Stop(-sign * back, None)))
    normal = work.clearance(layer, False)
    if ahead is None:
        switch.joined.pop(axis, None)
    rests = ahead is not None and not switch.joins(ahead, normal, axis, reach)
    if ahead is not None and ahead >= normal:
        joins = [j for j in joins if ahead < space]
    if calm:
        joins = []
    joins, gaps = sorted(joins, key=lambda j: j[0]), sorted(gaps, key=lambda g: g[0])
    order = {}
    for _, stop in gaps + joins if rests else joins + gaps:
        order.setdefault(stop.shift, stop)
    return list(order.values())


def proposals(work, nets, layer, sides, steps, *, nearest=False, reach=0, calm=False):
    """Yield (displacement, touched points) for one side or for both sides of a corner.

    The order of the stops decides, unless only the nearest one is wanted: a
    notch in one shape is already connected.
    """
    ranked = [stops(work, nets, layer, side, steps[side.axis], reach, calm) for side in sides]

    def vector(*found):
        d = [0, 0]
        for side, stop in found:
            d[side.axis] = stop.shift
        return pya.Vector(*d), [stop.joins for _, stop in found if stop.joins is not None]

    singles = []
    for side, found in zip(sides, ranked):
        for stop in found[:6]:
            # The kind of stop that this side wants goes before the other kind.
            singles.append(((stop.joins is None) != (found[0].joins is None), vector((side, stop))))
    singles.sort(key=lambda s: s[1][0].length() if nearest else (s[0], not s[1][1]))
    yield from (s for _, s in singles)
    if len(sides) == 2:
        for x in ranked[0][:4]:
            for y in ranked[1][:4]:
                yield vector((sides[0], x), (sides[1], y))


def accepts(work, layer, before, after, touched):
    """The new shape keeps its contacts and adds only the metal it was sent to."""
    if not before <= after:
        return False
    targets = {work._cluster(layer, p) for p in touched}
    return all(hit[0] in targets for hit in after - before)
