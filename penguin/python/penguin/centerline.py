# SPDX-License-Identifier: GPL-3.0-or-later
"""Start and end a wire on the center of the metal under the pointer.

A click inside metal means the wire, not its nearest edge. The center line, the
middle of an end and the center of a pad replace the edges and corners there. So
do the places where a side of the wire lies on a side of the metal.
Over a wire of the next layer it means the place for a via.
"""
from typing import NamedTuple

from .landmarks import Candidate
from .snap_pick import APART, ENTER, LEAVE, POINTED, Place
from .tech import pya

OUTLINE = "Edge", "Corner", "Midpoint"
FLUSH = "Side"  # A side of the wire on a side of the metal.


class Spot(NamedTuple):
    """The ``what`` of a Place on the metal under the pointer."""
    kind: str  # "Center", "End" or FLUSH
    metal: str
    round: bool  # A pad has a center, a wire a center line with ends.


def name(x, y):
    """The kind of the point where these two meet. One of them can be None."""
    spots = [spot for spot in (x, y) if spot]
    kinds, metal = {spot.kind for spot in spots}, spots[0].metal
    if FLUSH in kinds:
        return f"{FLUSH} {metal}"
    if "End" in kinds:
        return f"End center {metal}"
    return f"Center {metal}" if spots[0].round and len(spots) == 2 else f"Center line {metal}"


def _run(region, p, reach, axis):
    """The metal that a line through p covers around p."""
    d = pya.Vector(0, reach) if axis else pya.Vector(reach, 0)
    for e in (pya.Edges(pya.Edge(p - d, p + d)) & region).each():
        low, high = sorted((e.y1, e.y2) if axis else (e.x1, e.x2))
        if low <= (p.y if axis else p.x) <= high:
            return low, high
    return None


def _runs(work, layer, p):
    """What the metal covers along x and y around p, or None beside it."""
    poly = next((s.polygon for s in work._index[layer].each_touching(pya.Box(p, p))
                 if s.polygon.inside(p)), None)
    if poly is None:
        return None
    region, box = pya.Region(poly), poly.bbox()
    return [_run(region, p, max(box.width(), box.height()) + 1, axis) for axis in (0, 1)]


def centers(work, layer, p, tol, width=0, apart=0, reach=0):
    """The closest places first, or None if p is not inside the metal.

    A wire of a ``width`` also fits with one of its sides on a side of the metal. These
    places need a distance of ``apart`` from the center. The nearest place wins, so the
    center reaches half of the way to them. Across the metal, a pointer beside it can have a longer ``reach``.
    """
    runs = _runs(work, layer, p)
    if runs is None:
        return None
    if None in runs:
        return []
    size = [high - low for low, high in runs]
    middle = [(low + high) // 2 // work.grid * work.grid for low, high in runs]
    at = [p.x, p.y]
    found = []

    def flush(axis):
        """Where a wire across this axis lies on a side of the metal."""
        low, high = runs[axis]
        if not width or abs(size[axis] - width) < 2 * max(apart, work.grid):
            return []
        return [low + width // 2, high - width // 2]

    def add(x, y, kind):
        q = pya.Point(x, y)
        # Anywhere in a normal wire, and within the snap radius on wide metal.
        across = max(tol, reach, min(size) // 2 + work.grid if min(size) < 2 * work.rules[layer].width else 0)
        if size[0] >= 2 * size[1]:
            near = abs(x - p.x) <= tol and abs(y - p.y) <= across
        elif size[1] >= 2 * size[0]:
            near = abs(y - p.y) <= tol and abs(x - p.x) <= across
        else:
            near = q.distance(p) <= across
        if near:
            found.append(Candidate(q, kind))

    if max(size) < 2 * min(size):
        add(*middle, "Center")
        for x in flush(0):
            add(x, middle[1], FLUSH)
        for y in flush(1):
            add(middle[0], y, FLUSH)
        found.sort(key=lambda c: c.point.sq_distance(p))
        return found
    along = size.index(max(size))
    across = 1 - along
    ends = [(end, "End center") for end in runs[along]]
    for side in sorted([middle[across], *flush(across)], key=lambda v: abs(v - at[across])):
        centered = side == middle[across]
        here = len(found)
        for end, kind in ends + ([(v, FLUSH) for v in flush(along)] if centered else []):
            q = [side, side]
            q[along] = end
            add(*q, kind if centered else FLUSH)
        found[here:] = sorted(found[here:], key=lambda c: c.point.sq_distance(p))
        q = [side, side]
        q[along] = at[along]
        add(*q, "Center line" if centered else FLUSH)
    return found


def places(base, layer, p, steps, px, width=0, anchor=None, slanted=False):
    """(layer of the metal under p or "", its Places for the axis x and y) for a wire of this width."""
    tech = base.tech
    if layer not in tech.routing:
        return "", [[], []]
    beside = {k for a, _, b in tech.transitions.values() if layer in (a, b) for k in (a, b)}
    way = None  # The axis of the wire if it is known.
    if anchor is not None:
        dx, dy = abs(p.x - anchor.x), abs(p.y - anchor.y)
        if min(dx, dy) <= ENTER * px:
            way = int(dx < dy)
        elif slanted and abs(dx - dy) <= ENTER * px:
            width = 0  # A wire at 45° has no side along the metal.
    for metal in (layer, *sorted(beside - {layer})):
        # Sides only count within one layer. Over the next one, this is the place for a via.
        found = _places(base, metal, p, steps, px, width if metal == layer else 0, way)
        if found is not None:
            return metal, found
    return "", [[], []]


def _places(work, layer, p, steps, px, width, way):
    runs = _runs(work, layer, p)
    if runs is None:
        return None
    if None in runs:
        return [[], []]
    size, at = [high - low for low, high in runs], (p.x, p.y)
    square = max(size) < 2 * min(size)
    along = None if square else size.index(max(size))
    # Anywhere in a normal wire, and like everything else on wide metal.
    wide = min(size) // 2 + work.grid if min(size) < 2 * work.rules[layer].width else 0
    result = [[], []]

    def add(axis, value, kind):
        value = round(value / steps[axis]) * steps[axis]
        result[axis].append(Place(value, POINTED, Spot(kind, layer, square), wide=0 if axis == along else wide))

    for axis, (low, high) in enumerate(runs):
        if axis != along:
            add(axis, (low + high) // 2, "Center")
        if width and way != axis and abs(size[axis] - width) >= 2 * max(APART * px, work.grid):
            add(axis, low + width // 2, FLUSH)
            add(axis, high - width // 2, FLUSH)
    if along is not None:
        # The ends belong to the center line and to the sides, not to the middle of wide metal.
        if any(abs(place.at - at[1 - along]) <= max(LEAVE * px, wide) for place in result[1 - along]):
            for value in runs[along]:
                add(along, value, "End")
        else:
            result[along] = []
    return result
