# SPDX-License-Identifier: GPL-3.0-or-later
"""Check child additions in all placements together, without a view transaction."""
from collections import Counter
from itertools import combinations
from typing import NamedTuple

from . import editor, schematic
from .physical import Physical
from .tech import Violation, pya


def _paths(cell, target, callers, path, trans):
    if cell.cell_index() == target:
        yield path, trans
        return
    for inst, label, step in steps(cell, target, callers):
        yield from _paths(inst.cell, target, callers, path + "/" + label, trans * step)


def steps(cell, target=None, callers=()):
    """Enumerate array members separately, with the same labels as extraction."""
    ordinal = {}
    for inst in cell.each_inst():
        if target is not None and inst.cell_index != target and inst.cell_index not in callers:
            continue
        for step in inst.cell_inst.each_cplx_trans():
            name = inst.cell.name
            n = ordinal.get(name, 0)
            ordinal[name] = n + 1
            label = schematic.instance_name(inst) or f"{name}[{n}]"
            yield inst, label, step


def _contacts(region, peer):
    for part in (region & peer).each_merged():
        site = part.bbox()
        if not part.inside(site.center()):
            point = part.point_hull(0)
            site = pya.Box(point, point).enlarged(1)
        yield site
    # Flush edges and corner contacts have no intersection area.
    for edge in region.edges().intersections(peer.edges()).each():
        yield edge.bbox()


def _contact_pair(fault, pieces, span=None):
    """Pick the first touching pair, then the first joining routing layer."""
    for (name, pose, layers), (other, step, shapes) in combinations(pieces, 2):
        relative = pose.inverted() * step
        for layer, region in layers.items():
            peer = shapes.get(layer)
            if peer is None or not region.bbox().touches(relative * peer.bbox()):
                continue
            for site in _contacts(region, peer.transformed(relative)):
                if span is not None and not span.touches(pose * site):
                    continue
                others = [path for path, _, _ in pieces if path not in (name, other)]
                path = " + ".join([f"{name} ↔ {other}", *others])
                local = fault._replace(message=f"Parent {path} · {fault.message}", layer=layer, box=site,
                                       edges=tuple(pose.inverted() * e for e in fault.edges))
                return local, pose, step
    return None


def _joint_contact(fault, pieces, span=None, *, active=None):
    pair = _contact_pair(fault, pieces, span)
    if pair:
        local, pose, peer = pair
        if active is not None and active == peer:
            frame = peer.inverted() * pose
            return local._replace(box=frame * local.box, edges=tuple(frame * e for e in local.edges))
        return local


def _pieces(paths, additions, anchors):
    # Match editor.put's merged polygons. The commit guard already has
    # the individual tagged polygons as actually inserted in the database.
    merged = {k: region.each_merged() for k, region in additions.items() if k in anchors}
    return _placed_pieces(paths, merged, anchors)


def _placed_pieces(paths, additions, anchors):
    polygons = {k: [(p.point_hull(0), p) for p in additions[k]]
                for k in anchors if k in additions}
    for name, pose in paths:
        layers = {}
        for layer, parts in polygons.items():
            pieces = pya.Region()
            for point, poly in parts:
                if pose * point in anchors[layer]:
                    pieces.insert(poly)
            if not pieces.is_empty():
                layers[layer] = pieces
        if layers:
            yield name, pose, layers


class ChildContact(NamedTuple):
    cell_index: int
    local: Violation
    peer: object


def committed_contact(root, previous, current, fault):
    """Recover the caller pair from the guarded transaction, without any preview."""
    anchors = current.short_wire_points([fault]).get(0)
    if not anchors:
        return None  # Already localized against retained metal.

    def tagged(records):
        return Counter((poly, tag) for _, poly, tag in records
                       if isinstance(tag, str) and tag.startswith(editor.PREFIX))

    old, new = previous._wires, current._wires
    for name, (layers, _) in new.cells.items():
        if name == root.name or name not in old.cells:
            continue
        # Compare actual tagged polygons by value: rollback and detached
        # trials need not preserve shape identities or iteration order.
        prior = old.cells[name][0]
        additions = {}
        for layer in anchors:
            added = tagged(layers.get(layer, ())) - tagged(prior.get(layer, ()))
            if added:
                additions[layer] = [poly for poly, _ in added]
        if not additions:
            continue
        cell = root.layout().cell(name)
        paths = _paths(root, cell.cell_index(), set(cell.caller_cells()), root.name, pya.ICplxTrans())
        contact = _contact_pair(fault, list(_placed_pieces(paths, additions, anchors)))
        if contact:
            local, pose, peer = contact
            return local._replace(box=pose * local.box, edges=fault.edges), ChildContact(cell.cell_index(), local, peer)
    return None


def retained_metal(previous, cell_name, layer):
    pieces, _ = previous._wires.cells[cell_name]
    local = pya.Region()
    for _, polygon, _ in pieces.get(layer, ()):
        local.insert(polygon)
    return local


def _peer(fault, area, previous, cell_name, pose):
    # The flattened extraction sees both ends of an untagged bridge.
    # Follow only the added component at the reported join, in the
    # offending caller's frame. Another caller can touch different nets.
    local = retained_metal(previous, cell_name, fault.layer)
    site = pose.inverted() * fault.box
    added = (area - local).interacting(pya.Region(site.enlarged(1)))
    if added.is_empty():
        return None
    local_edge = added.sized(1) & local
    source, peers = set(), []
    for other, poly, owners in previous._touches(fault.layer, added.transformed(pose)):
        if other != fault.layer or not owners.intersection(fault.nets):
            continue
        metal = pya.Region(poly.transformed(pose.inverted()))
        if not (metal & local_edge).is_empty():
            source.update(owners)
        else:
            peers.append((owners, metal))
    if len(source) == 1:
        for owners, metal in peers:
            if source.isdisjoint(owners):
                # Locate the entry edge, independent of how far the
                # user drew inside the parent conductor.
                edges = (added - metal).edges().intersections(metal.edges())
                edge = max(edges.each(), key=lambda e: e.length(), default=None)
                if edge is not None:
                    return edge.bbox()


def _localize(fault, paths, additions, anchors=None, *, retained=None, bounds_only=False):
    # Placement supplies device envelopes to identify the callers, not wire
    # contours. Keep device_guard's exact overlap in the caller's frame.
    if anchors and not bounds_only:
        contact = _joint_contact(fault, list(_pieces(paths, additions, anchors)))
        if contact:
            return contact

    # A spacing marker can extend beyond the candidate. Prefer a placement
    # touching actual metal, even when two route bounding boxes overlap.
    region = additions.get(fault.layer)
    if region is None:
        region = sum(additions.values(), pya.Region())
    bounds = region.bbox()

    def distance(item):
        box = item[1].inverted() * fault.box
        dx = max(0, box.left - bounds.right, bounds.left - box.right)
        dy = max(0, box.bottom - bounds.top, bounds.bottom - box.top)
        if not dx and not dy and not region.interacting(pya.Region(box.enlarged(1))).is_empty():
            return -1
        return dx*dx + dy*dy

    ranked = [(distance(item), *item) for item in paths]
    best, path, trans = min(ranked, key=lambda row: row[0])
    # Coincident additions can both participate in a short. Never silently
    # assign an ambiguous contact to whichever instance was enumerated first.
    box = trans.inverted() * fault.box
    if best == -1:
        hits = [(name, pose) for score, name, pose in ranked if score == best]
        path = " + ".join(name for name, _ in hits)
        if not bounds_only and len(hits) == 1 and retained and fault.rule == "SHORT" and fault.layer in additions:
            box = _peer(fault, region, *retained, trans) or box
        # Other callers (e.g. native edits) may only supply changed contours.
        # Never redirect an already localized retained-metal site in check().
        if (not bounds_only and anchors is None and len(hits) >= 2
                and fault.rule == "SHORT" and fault.layer in additions):
            pieces = [(name, pose, {fault.layer: region}) for name, pose in hits]
            contact = _joint_contact(fault, pieces, fault.box)
            if contact:
                return contact
    return fault._replace(message=f"Parent {path} · {fault.message}", box=box,
                          edges=tuple(trans.inverted() * e for e in fault.edges))


def _trial(ed, additions, drc, net):
    parent = ed.parent
    layout = editor._trial_layout(parent.top)
    root = layout.cell(parent.top.cell_index())
    child = layout.cell(ed.top.cell_index())

    def extract():
        # The candidate never moves devices. Skip capturing placement history.
        return Physical(root, editor.anchors(root, parent.project))

    before = extract() if parent.dirty else parent.base
    editor.put(child, net, additions)
    current = extract()
    faults = current.violations_since(before, drc=drc)

    # Keep the exact pre-edit conductors used for this trial, including
    # after Undo when the dock may still have the previous extraction.
    return faults, current.short_wire_points(faults) if faults else {}, before


def check(ed, additions, drc, net, *, native=False):
    """Return parent faults in the edited definition's DBU coordinate frame."""
    if not additions:
        return []
    root = (ed.parent or ed).top
    try:
        callers = editor.checked_callers(root, ed.top)
    except editor.OutsideScope as exc:
        layer = next(iter(additions))
        return [Violation("UNSUPPORTED", str(exc), layer, additions[layer].bbox())]
    if not ed.parent:
        return []
    try:
        faults, components, before = _trial(ed, additions, drc, net)
    except ValueError as exc:
        # An unreadable parent has no marker in its coordinates.
        layer = next(iter(additions))
        return [Violation("INVALID", f"Parent {root.name} · {exc}", layer, additions[layer].bbox())]
    if not faults:
        return []
    paths = list(_paths(root, ed.top.cell_index(), callers, root.name, pya.ICplxTrans()))
    retained = (before, ed.top.name) if native else None
    return [_localize(fault, paths, additions, components.get(i, {}), retained=retained)
            for i, fault in enumerate(faults)]
