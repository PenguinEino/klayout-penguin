# SPDX-License-Identifier: GPL-3.0-or-later
"""Outlines that cross or cover themselves. The deck reports them as ERR02, whatever the merged metal looks like."""
from .tech import Violation, pya

RULE = "ERR02"
_KINDS = pya.Shapes.SPaths | pya.Shapes.SPolygons  # A box cannot.


def fault(layer, box):
    return Violation(RULE, f"{layer} outline crosses itself. Draw it without the overlap", layer, box)


def faults(layer, region):
    """One violation per outline. ``region`` has raw shapes, not merged ones."""
    found = region.strange_polygon_check()
    return [fault(layer, p.bbox()) for p in found.merged().each()] if not found.is_empty() else []


def untwisted(polygon):
    """The same metal as one clean outline, which may have holes. None if that is not possible."""
    raw = pya.Region(polygon)
    if raw.strange_polygon_check().is_empty():
        return None
    parts = list(raw.merged().each())
    return parts[0] if len(parts) == 1 and pya.Region(parts[0]).strange_polygon_check().is_empty() else None


def listing(ed):
    """Every one in the layout."""
    layout, found = ed.top.layout(), []
    for layer, spec in ed.base.tech.layers.items():
        index = layout.find_layer(*spec)
        if index is None or ed.top.bbox_per_layer(index).empty():
            continue
        shapes = pya.RecursiveShapeIterator(layout, ed.top, index)
        shapes.shape_flags = _KINDS
        region = pya.Region(shapes)
        region.merged_semantics = False
        found += faults(layer, region)
    return found
