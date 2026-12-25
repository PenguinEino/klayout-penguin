# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay a refused drawing on the complete shapes around it, not on the whole layout.

This can only confirm a violation. Without one, or when any condition below is
not met, the caller has to check the whole layout. So nothing that lies outside
the surroundings can make a drawing pass.

The surroundings are extracted and checked by the same code as the layout. What
they cannot know comes from the extraction of the whole layout: the net of every
conductor. Rules that follow wires out of the surroundings are left out.
"""
from . import stock_candidate
from .physical import Anchor, Physical, _near
from .tech import pya
from .tr1um import TR1UM

LIMIT = 2000  # Polygons. A larger neighborhood costs as much as the layout.
_LAYERS = frozenset(("M1", "V1", "M2", "CO", "GC", "AN", "AP", "WN", "AR", "AC", "GR", "ESD"))


def _whole_layout(ed, layer):
    """The violation may depend on more than the surroundings."""
    base = ed.base
    return (ed.stale or ed.internal or ed.parent or ed.view.is_transacting()
            or ed.top.layout().dbu != base.dbu or base.tech is not TR1UM or layer not in _LAYERS
            # A die or a pad selects rules at any distance, and so does a
            # label or terminal in doubt.
            or base.process._die is not None
            or base.unknown_labels or base.witnesses)


def _surroundings(base, layer, region):
    """Every complete polygon that a rule can combine with the drawing, or None."""
    near = dict(base._drc_context({layer: region}))
    # Diffusion belongs to a net only between its gates, and a well has the
    # rules of the resistor or capacitor inside it. Both can be far away.
    # A drawing that turns a well into another kind brings new rules to all of
    # it, and to everything within the largest spacing of a well.
    turns = layer in ("WN", "AR", "AC")
    inside, reach = (tuple(near), base._u(14)) if turns else (("AR", "AC"), 0)
    for owners, needed in ((("AN", "AP"), ("GC", "WN", "ESD")), (("WN",), inside)):
        margin = reach if owners == ("WN",) else 0
        boxes = [p.bbox().enlarged(margin) for k in owners for p in near[k].each()]
        if boxes:
            for k in needed:
                near[k] = (near[k] + _near(base._raw[k], boxes)).merged()
    if layer in base.process.role_cuts and not (near["AN"] + near["AP"]).interacting(region).is_empty():
        # Each piece of the cut diffusion keeps the net of its own contacts,
        # which can be far away. This can also change a device of the schematic.
        return None
    if layer not in ("M1", "V1", "M2"):
        # One valid resistor activates the contact rules on all others.
        for k in ("AR", "GR"):
            if (layer == k or not near[k].is_empty()) and near[k].count() != base.layers[k].count():
                return None
    if not near["PO"].is_empty() or sum(r.count() for r in near.values()) > LIMIT:
        return None
    return near


def _anchors(base, near):
    """One terminal per owned conductor, or None if the extraction disagrees."""
    conductors = {**{k: near[k] for k in base._conductors if k in near}, **base.process.roles(near)}
    result = []
    for k, region in conductors.items():
        for poly in region.each_merged():
            # A cut diffusion that is not a piece of the layout has unknown ends.
            if not any(s.polygon == poly for s in base._index[k].each_touching(poly.bbox())):
                return None
            point = poly.point_hull(0)
            owners = base.probe(k, point)
            if len(owners) > 1:
                return None
            # The ends of undecided devices are still connected to each other through these.
            group, _, other = base._open.get(base._cluster(k, point), ("", "", ""))
            result.extend(Anchor(net, k, point, f"open{group}.S" if other else "wire", other) for net in owners)
    return result


def _extract(base, near, anchors, layer=None, shapes=()):
    layout = pya.Layout()
    layout.dbu = base.dbu
    top = layout.create_cell("CLICK")
    for k, region in near.items():
        if not region.is_empty():
            top.shapes(layout.layer(*base.tech.layers[k])).insert(region)
    for shape in shapes:
        copy = top.shapes(layout.layer(*base.tech.layers[layer])).insert(shape)
        if stock_candidate.shape_value(copy) != stock_candidate.shape_value(shape):
            raise ValueError("Cannot confirm native draw result")
    state = Physical(top, anchors, base.tech)
    state.bodies = base.bodies
    return state


def faults(ed, layer, shapes):
    """What the commit check will certainly report for these new native shapes.

    An empty list is no permission. Call it after stock_delete.ready().
    """
    try:
        return _faults(ed, layer, shapes)
    except (ValueError, RuntimeError):
        # An unfinished attempt proves nothing. The complete check still runs.
        return []


def _faults(ed, layer, shapes):
    if _whole_layout(ed, layer) or any(s.prop_id for s in shapes):
        return []
    base, region = ed.base, pya.Region()
    for shape in shapes:
        region.insert(shape.polygon)
    region.merge()
    if region.is_empty() or any(a.layer == layer and region.bbox().contains(a.point) for a in base._missing):
        return []
    ed.check_scope()
    near = _surroundings(base, layer, region)
    anchors = None if near is None else _anchors(base, near)
    if anchors is None:
        return []
    before = _extract(base, near, anchors)
    if any(v.blocking for v in before.report()):
        return []
    # Contacts are found in the order of the whole layout. Every polygon that
    # touches the drawing is part of the surroundings.
    before._index = base._index
    current = _extract(base, near, anchors, layer, shapes)
    if before._missing or current._missing:
        return []  # The terminals above are only stand-ins.
    found = current.violations_since(before, drc=ed.stops_drawing)
    if any(v.rule == "DEVICE" for v in found):
        return []  # A repeated edit may change the device. Only the complete check marks it.
    return [v for v in found if v.rule not in base.process.remote_rules]
