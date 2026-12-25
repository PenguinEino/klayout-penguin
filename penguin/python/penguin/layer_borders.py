# SPDX-License-Identifier: GPL-3.0-or-later
"""Where a side of a shape in work just keeps all rules, on the layers that have no closed area.

A well, an active area or a cut is often incomplete until its last click, so nothing stops it.
But a side that follows the pointer comes to rest where every rule holds, and not at one rule in
the middle of another. For that each side is looked at alone: a shape close by closes a range of
its positions, and only the ends of what all of them close together are places.

    a well around a PMOS:   ... open | closed, crosses the active area | open, 7 µm around it ...

Only shapes that are drawn count. The complete check still judges the result.
"""
from math import ceil, sqrt
from typing import NamedTuple

from . import alignment, snap_pick
from .snap_pick import RULE, Place
from .tech import pya


FAR = 1 << 40


class Side(NamedTuple):
    """One side that follows the pointer. It moves along ``axis``, and ``out`` is 1 or -1 for its way out."""
    axis: int
    out: int
    at: int
    low: int  # The ends of the side,
    high: int
    still: int  # and the one of them that does not move.
    start: int  # The other side of the shape,
    width: int = 0  # which stays at least this far away.

    @property
    def box(self):
        return pya.Box(self.low, self.start, self.high, self.at) if self.axis else pya.Box(self.start, self.low, self.at, self.high)


class Bound(NamedTuple):
    """What closes one end of a range."""
    rule: str
    distance: int
    other: str
    edge: int
    box: object


class Range(NamedTuple):
    """Closed positions, counted along the way out. Both ends are still open."""
    low: int
    high: int
    first: object  # The Bound of each end, or None if no rule holds there.
    last: object


def sides(shape, point, fixed, width):
    """The Sides of a Box from ``fixed``, or of a Polygon, that meet at the pointer."""
    if fixed is not None:
        found = []
        for axis in (0, 1):
            at, start = alignment._coordinate(point, axis), alignment._coordinate(fixed, axis)
            to, still = alignment._coordinate(point, 1 - axis), alignment._coordinate(fixed, 1 - axis)
            if at != start:
                found.append(Side(axis, 1 if at > start else -1, at, min(to, still), max(to, still), still, start, width))
        return found
    found, box = [], shape.polygon.bbox()
    for e in shape.polygon.each_edge() if shape.is_polygon() else ():
        if point not in (e.p1, e.p2) or e.p1 == e.p2 or e.x1 != e.x2 and e.y1 != e.y2:
            continue
        axis = int(e.y1 == e.y2)
        # KLayout keeps the material on the right of each edge.
        up = alignment._coordinate(e.p2, 1 - axis) > alignment._coordinate(e.p1, 1 - axis)
        out = 1 if up == bool(axis) else -1
        low, high = sorted(alignment._coordinate(p, 1 - axis) for p in (e.p1, e.p2))
        start = alignment._span(box, axis)[out < 0]
        found.append(Side(axis, out, alignment._coordinate(point, axis), low, high,
                          alignment._coordinate(e.p1 if e.p2 == point else e.p2, 1 - axis), start))
    return found


def _boxes(polygon, axis):
    """Its parts, each as long as possible along the axis."""
    if polygon.is_box():
        return [polygon.bbox()]
    mode = pya.Polygon.TD_vtrapezoids if axis else pya.Polygon.TD_htrapezoids
    return [p.bbox() for p in pya.Region(polygon).decompose_trapezoids_to_region(mode).each()]


def _rules(process, layer, bounds):
    """{mask: {relation: (rule, distance)}}, the largest of each."""
    found = {}
    for rule, relation, distance, other in process.snap_limits(layer, bounds):
        known = found.setdefault(other, {})
        if relation not in known or known[relation][1] < distance:
            known[relation] = rule, distance
    return found


def _near(ed, layer, axis, at, low, high, bounds, far):
    """(mask, its rules, polygon) of everything drawn that may close positions around ``at``."""
    for other, rules in _rules(ed.base.process, layer, bounds).items():
        most = far + max(distance for _, distance in rules.values())
        for polygon in alignment._masks(ed.base, other, alignment._strip(axis, at, most, low - most, high + most)):
            yield other, rules, polygon


def _joins(ed, layer, other):
    return ed.base.process.drawn_layer(other) == ed.base.process.drawn_layer(layer)


def _apart(distance, beside):
    """The spacing along one axis between two that are ``beside`` apart on the other."""
    return ceil(sqrt(distance ** 2 - beside ** 2)) if beside else distance


def _here(axis, at, near, end, beside):
    """Whether a corner that is too close is a matter of this axis. The way out is shorter along the larger distance."""
    far = max(near - at, at - end, 0)
    return not beside or far > beside or far == beside and not axis


class _Ranges:
    """Closed ranges, merged, and the places at their ends. Counted along ``out``, that is 1 or -1."""

    def __init__(self, ed, layer, axis, at, out, found):
        self.layer, self.axis, self.at, self.out = layer, axis, at * out, out
        self.dbu, self.far, self.ranges = ed.dbu, round(snap_pick.SEARCH * snap_pick.pixel(ed)), []
        for r in sorted(found, key=lambda r: r.low):
            last = self.ranges[-1] if self.ranges else None
            if last is None or r.low >= last.high:
                self.ranges.append(r)
            elif r.high > last.high:
                self.ranges[-1] = last._replace(high=r.high, last=r.last)

    def open(self, at):
        at *= self.out
        return not any(r.low < at < r.high for r in self.ranges)

    def places(self, step):
        """At the ends that a rule holds."""
        ends = [end for r in self.ranges for end in ((r.low // step * step, r.first), (-(-r.high // step) * step, r.last))]
        return [self.place(at * self.out, bound) for at, bound in ends
                if bound and abs(at - self.at) <= self.far and self.open(at * self.out)]

    def place(self, at, bound):
        middle = sum(alignment._span(bound.box, 1 - self.axis)) // 2
        point = pya.Point(middle, bound.edge) if self.axis else pya.Point(bound.edge, middle)
        text = f"{bound.rule or self.layer} {bound.distance * self.dbu:g} µm"
        return Place(at, RULE, alignment.Guide("XY"[self.axis], at, "Limit", bound.other, point, bound.box, text, self.layer), bound.distance)


class Borders(_Ranges):
    """The positions that are closed to one Side."""

    def __init__(self, ed, layer, side, bounds):
        super().__init__(ed, layer, side.axis, side.at, side.out, self._closed(ed, layer, side, bounds))

    @staticmethod
    def _closed(ed, layer, side, bounds):
        axis, out, start = side.axis, side.out, side.start * side.out
        yield Range(-FAR, start, None, None)
        if side.width:
            point = pya.Point(side.still, side.start) if axis else pya.Point(side.start, side.still)
            yield Range(start, start + side.width, None, Bound("", side.width, layer, side.start, pya.Box(point, point)))
        far = round(snap_pick.SEARCH * snap_pick.pixel(ed))
        for other, rules, polygon in _near(ed, layer, axis, side.at, side.low, side.high, bounds, far):
            parts = _boxes(polygon, axis)
            around = "inside" in rules and [end for y in (side.still, (side.low + side.high) // 2, side.low, side.high)
                                            for end in _exits(parts, axis, out, side.start, y)]
            if around:
                rule, distance = rules["inside"]
                yield Range(min(around) - distance, FAR, Bound(rule, distance, other, min(around) * out, polygon.bbox()), None)
                continue
            holds = "cover" in rules and ed.base.process.snap_holds(layer, other, polygon)
            for part in parts:
                yield from _part(side, part, polygon.bbox(), other, rules, _joins(ed, layer, other), holds)


def _exits(parts, axis, out, start, y):
    """Where the way out from a point leaves a polygon that holds it."""
    for part in parts:
        near, end = sorted(at * out for at in alignment._span(part, axis))
        low, high = alignment._span(part, 1 - axis)
        if low <= y <= high and near <= start * out < end:
            yield end


def _part(side, part, box, other, rules, joins, holds):
    near, end = sorted(at * side.out for at in alignment._span(part, side.axis))
    low, high = alignment._span(part, 1 - side.axis)
    if end <= side.start * side.out:
        return
    beside = max(0, low - side.high, side.low - high)
    # What reaches beyond the side that stays can never be inside.
    holds = holds and not beside and not (low < side.still if side.still == side.low else high > side.still)
    first = last = None
    before = near
    follows = low > side.high if side.still == side.low else high < side.low  # Beside the end that moves.
    if "space" in rules and beside < rules["space"][1] and (
            not follows or _here(side.axis, side.at * side.out, near, end, beside)):
        first = Bound(rules["space"][0], rules["space"][1], other, near * side.out, box)
        before -= _apart(first.distance, beside)
    if holds:
        last = Bound(rules["cover"][0], rules["cover"][1], other, end * side.out, box)
    if joins and not beside:
        if first:
            yield Range(before, near, first, None)  # Then it becomes a part of that shape.
    elif last:
        yield Range(before, end + last.distance, first, last)
    elif first and near > side.start * side.out:
        yield Range(before, FAR, first, None)


class Corner(_Ranges):
    """The same for the first corner. The shape can become larger on each side of it, and surround what is close by."""

    def __init__(self, ed, layer, axis, point):
        self.around = []
        at, across = alignment._coordinate(point, axis), alignment._coordinate(point, 1 - axis)
        super().__init__(ed, layer, axis, at, 1, self._closed(ed, layer, axis, at, across, pya.Box(point, point)))

    def _closed(self, ed, layer, axis, at, across, bounds):
        far = round(snap_pick.SEARCH * snap_pick.pixel(ed))
        point, drawn = bounds.p1, ed.base.process.drawn_layer
        holders = {drawn(other) for other, rules in _rules(ed.base.process, layer, bounds).items() if "inside" in rules}
        for other, rules, polygon in _near(ed, layer, axis, at, across, across, bounds, far):
            parts, box = _boxes(polygon, axis), polygon.bbox()
            within = drawn(other) in holders and polygon.inside(point)
            if within and "inside" not in rules:
                continue  # The spacing to a well counts from the outside only.
            if within:
                rule, distance = rules["inside"]
                for out in (1, -1):
                    end = min(_exits(parts, axis, out, at, across), default=None)
                    if end is not None:
                        bound = Bound(rule, distance, other, end * out, box)
                        yield Range(end - distance, FAR, bound, None) if out > 0 else Range(-FAR, distance - end, None, bound)
                continue
            for part in parts:
                near, end = alignment._span(part, axis)
                low, high = alignment._span(part, 1 - axis)
                beside = max(0, low - across, across - high)
                if "space" in rules and beside < rules["space"][1] and _here(axis, at, near, end, beside):
                    rule, distance = rules["space"]
                    room = _apart(distance, beside)
                    first, last = (Bound(rule, distance, other, edge, box) for edge in (near, end))
                    if _joins(ed, layer, other) and not beside:
                        yield Range(near - room, near, first, None)
                        yield Range(end, end + room, None, last)
                    else:
                        yield Range(near - room, end + room, first, last)
                if "cover" in rules and beside <= rules["cover"][1] + far and ed.base.process.snap_holds(layer, other, polygon):
                    rule, distance = rules["cover"]
                    self.around += [(near - distance, Bound(rule, distance, other, near, box)),
                                    (end + distance, Bound(rule, distance, other, end, box))]

    def places(self, step):
        return super().places(step) + [self.place(at, bound) for at, bound in self.around
                                       if at % step == 0 and abs(at - self.at) <= self.far and self.open(at)]
