# SPDX-License-Identifier: GPL-3.0-or-later
"""Bound a stock edit trial to an electrically isolated TR-1um metal neighborhood."""
from collections import Counter

from . import editor
from .tech import pya
from .tr1um import TR1UM


def _tr1um_isolated(base, layer, window):
    """Certify the only TR-1um layers with purely local metal connectivity."""
    if base.tech is not TR1UM or layer not in ("M1", "M2"):
        return False
    # A closed SCRB ring adds a cross-boundary 5 µm spacing check.
    # A detached local trial omits both the ring and distant exterior metal.
    if base.process._die is not None:
        return False
    # Neither layer has a global connection. V1 and CO are the only possible
    # cross-layer paths. A distant pad opening or pad cut can also
    # constrain metal even when the ordinary routing halo is clear.
    for name in ("V1", "CO", "AC", "PTECT", "PO"):
        search = base.process.pad_window(window) if name in ("PO", "V1") else window
        if next(base._raw[name].each_touching(search), None) is not None:
            return False
    return True


def _neighborhood(shapes, bounds, margin):
    # Grow around both footprints, including complete neighbors and their
    # opposite edges. Never crop a conductor, even across a distant branch.
    # Dense or long chains are cheaper to leave to the ordinary extraction.
    for _ in range(8):
        window = bounds.enlarged(margin)
        expanded = bounds.dup()
        pieces = []
        for s in shapes.each_touching(window):
            if len(pieces) >= 128 or not (s.is_box() or s.is_path() or s.is_polygon()):
                return None
            poly = s.polygon
            if not poly.is_rectilinear():
                return None
            expanded += poly.bbox()
            pieces.append((poly, s.prop_id, editor.tag(s, editor.NET)))
        if expanded == bounds:
            return window, pieces
        bounds = expanded
    return None


def _bare_extension(before, layer, old, new):
    """Disjoint additions can still touch one unambiguous opposite wire."""
    owner = before.probe(layer, old.point_hull(0))
    region = pya.Region(new)
    if len(owner) != 1 or not (pya.Region(old) - region).is_empty():
        return False
    peer = False
    for other, poly, names in before._touches(layer, region):
        if other != layer or len(names) != 1:
            return False
        if names != owner:
            if peer or not (region & pya.Region(poly)).is_box():
                return False
            peer = True
    return True


def isolate(ed, changes):
    if len(changes) != 1:
        return None
    (source, new), = changes.items()
    return _isolate(ed, source[0], new, source)


def isolate_addition(ed, layer, new, others=()):
    """A paste leaves its source in place, so only the destination is affected."""
    window = _isolate(ed, layer, new, None, others)
    return window[:2] if window is not None else None


def _isolate(ed, layer, new, original, others=()):
    """Return a detached local trial, or None when independence is unproven.

    M1/M2 have no global connection. Outside the closed neighborhood the
    only shared effect of equal net names can be OPEN, which violations_since
    ignores. Cuts, inherited conductors, pad exceptions and device geometry
    that could change this argument must go through the full check.
    """
    if (ed.stale or ed.internal or ed.parent or ed.view.is_transacting()
            or ed.top.layout().dbu != ed.base.dbu):
        return None
    top, base = ed.top, ed.base
    if (layer not in base.tech.labels or not new.area() or not new.is_rectilinear()
            or not pya.Region(new).strange_polygon_check().is_empty()):
        return None
    index = top.layout().find_layer(*base.tech.layers[layer])
    if index is None:
        return None
    # Cover width, ordinary spacing/notch and the wide-metal spacing rule.
    rule = base.rules[layer]
    margin = max(base._u(base.tech.halo_um), rule.width, rule.space, base.clearance(layer, True))
    bounds = new.bbox()
    for poly in others:
        bounds += poly.bbox()
    if original is not None:
        _, old, prop, key = original
        bounds += old.bbox()
    else:
        # A merged conductor can overlap the destination window by its
        # bounding box even when none of its individual pieces do. Include
        # the whole conductor before growing the neighborhood of raw pieces.
        for neighbor in base._index[layer].each_touching(bounds.enlarged(margin)):
            bounds += neighbor.bbox()
    result = _neighborhood(top.shapes(index), bounds, margin)
    if result is None:
        return None
    window, pieces = result
    if not _tr1um_isolated(base, layer, window) or next(top.each_touching_inst(window), None) is not None:
        return None
    if original is not None and sum(pid == prop and poly.bbox() == old.bbox() for poly, pid, _ in pieces) != 1:
        return None

    trial = pya.Layout()
    trial.dbu = base.dbu
    cell = trial.create_cell("MOVE")
    out = cell.shapes(trial.layer(*base.tech.layers[layer]))
    source = None
    source_net = ""
    for poly, prop_id, net in pieces:
        shape = out.insert(poly)
        if net:
            shape.set_property(editor.NET, editor.PREFIX + net)
        if original is not None and prop_id == prop and poly == old:
            # Property IDs belong to their layout. Translate the source key.
            source = (layer, old, shape.prop_id, key)
            source_net = net
    if original is not None and source is None:
        return None
    before = editor.snapshot(cell, None)
    # Include every local wire anchor, with multiplicity. A label, project
    # terminal or inherited anchor inside this window requires the full DB.
    anchors = Counter(a for a in base.anchors if a.layer == layer and window.contains(a.point))
    if anchors != Counter(before.anchors) or any(v.blocking for v in before.report()):
        return None
    merged = pya.Region()
    for shape in base._index[layer].each_touching(window):
        merged.insert(shape.polygon)
    if not (merged ^ before.layers[layer]).is_empty():
        return None
    # Multiple added islands can tie for a short marker in traversal order.
    if ((pya.Region(new) - before.layers[layer]).count() > 1
            and (original is None or source_net or not _bare_extension(before, layer, old, new))):
        return None
    if any((pya.Region(poly) - before.layers[layer]).count() > 1 for poly in others):
        return None
    # Preserve contact traversal order. All lookups are within the window,
    # and the comparison above included EVERY whole polygon whose bbox hits
    # it, even if the hit is inside a hole. No remote polygon can be returned.
    before._index[layer] = base._index[layer]
    return trial, before, {source: new} if source is not None else {}
