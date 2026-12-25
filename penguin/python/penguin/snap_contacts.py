# SPDX-License-Identifier: GPL-3.0-or-later
"""Electrical island identity for drawing corrections."""
from .tech import pya


def contacts(work, layer, region):
    # Equal net names can describe disconnected islands. Include unassigned
    # conductors and anchors on missing metal, just as _check does.
    hits = {(work._cluster(k, poly.point_hull(0)), frozenset(owners))
            for k, poly, owners in work._touches(layer, region)}
    for a in work._missing:
        if a.layer == layer and any(poly.inside(a.point) for poly in region.each()):
            hits.add((None, a.net, a.point.x, a.point.y))
    return hits


def masks(work, regions):
    """The drawn wells, active areas and poly that these shapes join or overlap, one by one."""
    names = [k for k in work.process.contact_masks if k in work._raw]
    hits = set()
    for mine in names:
        region = regions.get(mine)
        if region is None or region.is_empty():
            continue
        for other in names:
            for box in {p.bbox() for p in region.each()}:
                for shape in work._raw[other].each_touching(box):
                    still = pya.Region(shape.polygon)
                    if not (still.interacting(region) if other == mine else still.overlapping(region)).is_empty():
                        hits.add((mine, other, str(shape.polygon)))
    return hits


def preserves(work, layer, before, region, choice=None):
    """Only a direct target on the drawing layer may add its own island."""
    after = contacts(work, layer, region)
    return _allowed(work, layer, before, after, choice)


def _allowed(work, layer, before, after, choice):
    if before == after:
        return True
    if not choice or choice.axis or choice.source != layer or not before < after:
        return False
    target = work._cluster(layer, choice.point)
    return target is not None and all(hit[0] == target for hit in after - before)
