# SPDX-License-Identifier: GPL-3.0-or-later
"""Regions grown by a rule, built piece by piece.

The result is that of Region.minkowski_sum, which needs ten times as long for
the many edges of a circle. A sum of convex shapes is the hull of the sums of
their corners, and nearly all metal falls apart into boxes.
"""
from functools import lru_cache
from math import cos, pi, sin

from .tech import pya

SECTORS = 64


def disc(radius):
    """A circle from outside, exact along the axes and the diagonals."""
    size = radius / cos(pi / SECTORS)
    points = []
    for i in range(SECTORS):
        a = (2 * i + 1) * pi / SECTORS
        points.append(pya.Point(round(size * cos(a)), round(size * sin(a))))
    return pya.Polygon(points)


@lru_cache(maxsize=256)
def _pen(radius, box):
    """The corners of a circle that is swept over a box."""
    left, bottom, right, top = box
    if not radius:
        return [(x, y) for x in (left, right) for y in (bottom, top)]
    return [(p.x + (right if p.x > 0 else left), p.y + (top if p.y > 0 else bottom))
            for p in disc(radius).each_point_hull()]


def _hull(points):
    points = sorted(set(points))

    def half(items):
        found = []
        for p in items:
            while len(found) > 1 and ((found[-1][0] - found[-2][0]) * (p[1] - found[-2][1])
                                      - (found[-1][1] - found[-2][1]) * (p[0] - found[-2][0])) <= 0:
                found.pop()
            found.append(p)
        return found[:-1]
    return half(points) + half(points[::-1])


@lru_cache(maxsize=4096)
def _box_sum(width, height, radius, pen):
    left, bottom, right, top = pen
    if not radius:
        return pya.Polygon(pya.Box(left, bottom, width + right, height + top))
    return pya.Polygon([pya.Point(x + (width + right if x > 0 else left), y + (height + top if y > 0 else bottom))
                        for x, y in _pen(radius, (0, 0, 0, 0))])


def box_sum(box, radius, pen=(0, 0, 0, 0)):
    """The sum of a box, a circle and a second box around the origin."""
    # Layouts repeat few sizes.
    return _box_sum(box.width(), box.height(), radius, tuple(pen)).moved(box.left, box.bottom)


def grown(region, radius, pen=(0, 0, 0, 0)):
    """The sum of a region, a circle and a box, in convex pieces that may overlap."""
    result = pya.Region()
    corners = None
    for poly in region.decompose_trapezoids_to_region().each():
        if poly.is_box():
            result.insert(box_sum(poly.bbox(), radius, pen))
            continue
        corners = corners or _pen(radius, pen)
        result.insert(pya.Polygon([pya.Point(x, y) for x, y in _hull(
            [(p.x + x, p.y + y) for p in poly.each_point_hull() for x, y in corners])]))
    return result
