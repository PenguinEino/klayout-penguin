# SPDX-License-Identifier: GPL-3.0-or-later
"""Bring a straight section of a wire that the native Partial shifts to a place close by.

The section moves sideways as one piece, so its places are those of a Move along one
axis, see move_snap. What it is attached to stretches and does not hold it off.
"""
import pya

from . import alignment, wire_drag
from .move_snap import Spacing


class Section(Spacing):
    def lines(self, ed, changes, target, grid):
        return alignment.moving(ed, "move", changes, target, grid, skip=self.whole)

    def _own(self, ed, area, changes, wide):
        old = pya.Region([key[1] for key in changes if key[0] == area.layer]).sized(area.work.grid)
        return [item for item in super()._own(ed, area, changes, wide) if item[1].interacting(old).is_empty()]


def grabbed(changes, edits):
    """The sections of one Partial as the changes of a Move and their displacement, or None if it is another edit."""
    found, way = {}, None
    for key in changes:
        (kind, old), _, modified = edits[key]
        hit = wire_drag.grabbed(kind, old, modified[1]) if modified and modified[0] == kind else None
        if hit is None or way not in (None, hit[1]):
            return None
        body, way = hit
        found[(key[0], pya.Polygon(body), *key[2:])] = pya.Polygon(body.moved(way))
    return (found, way) if found else None


def shifted(kind, old, new, offset):
    """The edited shape with its section this much further."""
    if kind == "box":
        return new.moved(offset)
    if kind == "path":
        value = new.dup()
        value.points = [q if q == p else q + offset for p, q in zip(old.each_point(), new.each_point())]
        return value
    fixed = {p for ring in _rings(old) for p in ring}
    rings = [[p if p in fixed else p + offset for p in ring] for ring in _rings(new)]
    if kind == "simple_polygon":
        return pya.SimplePolygon(rings[0])
    value = pya.Polygon(rings[0])
    for ring in rings[1:]:
        value.insert_hole(ring)
    return value


def _rings(value):
    if isinstance(value, pya.SimplePolygon):
        return [list(value.each_point())]
    return [list(value.each_point_hull()), *(list(value.each_point_hole(i)) for i in range(value.holes()))]


def polygon(value):
    return value.polygon() if isinstance(value, pya.Path) else pya.Polygon(value)
