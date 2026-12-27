# SPDX-License-Identifier: GPL-3.0-or-later
"""Common axial corrections for one native gesture, in definition DBU."""
from . import air_lines, landmarks, native_snap, occurrences, partial_snap, snap_pick
from .tech import pya


def shorted(ed, changes):
    """Does the selection join two owners at this position?

    A contact can be present both under the pointer and at a landmark.
    Comparing those two sets alone then misses a short. Count the owners
    of each connected group separately, including connections through a
    stationary piece without a net. Never count a vacated source as a peer.
    """
    base, links, moving, owners = ed.base, air_lines.Sets(), {}, {}
    for key, poly in changes.items():
        layer, old = key[:2]
        if layer not in base.tech.routing:
            continue
        metal, bounds = pya.Region(poly), poly.bbox()
        owners[key] = base.probe(layer, old.point_hull(0))
        peers = base._neighbors[layer]
        for previous, other in moving.items():
            if (previous[0] in peers and bounds.touches(other.bbox())
                    and not metal.interacting(other).is_empty()):
                links.join(key, previous)
        moving[key] = metal
        for peer in peers:
            if peer not in base.tech.layers:
                continue
            for part in partial_snap.unselected(ed, changes, peer, bounds):
                if metal.interacting(pya.Region(part)).is_empty():
                    continue
                at = peer, part.point_hull(0)
                cluster = base._cluster(*at)
                if cluster is not None:
                    links.join(key, cluster)
                    owners[cluster] = base.probe(*at)
    groups = {}
    for key, nets in owners.items():
        combined = groups.setdefault(links.find(key), set())
        combined.update(nets)
        if len(combined) > 1:
            return True
    return False


def _contact_change(ed, changes, trial, paths, *, preserve=False, join=False):
    """A correction must neither make nor break a requested contact.

    Compare individual shapes, since a merged component can hide a second
    route. Replace selected records in every placement, including arrays.
    ``join`` lets a single shape touch more of its own net, or metal without a net. Then no place may be a short.
    """
    if not paths:
        return "Missing placement"
    scope = ed.parent or ed
    root = scope.top
    # A derived rule may exist only in the parent. Check the swept
    # bounds of each occurrence, not a child-space lookup in the root.
    strict = any(scope.base.process.needs_snap_replay(
        key[0], trans * (key[1].bbox() + raw.bbox() + trial[key].bbox()))
        for _, trans in paths for key, raw in changes.items())
    if strict and (any(
            trans.mag != 1 or not trans.is_ortho() for _, trans in paths) or any(
            key[0] not in scope.base.tech.routing or not key[1].is_box() or not raw.is_box()
            or not trial[key].is_box() for key, raw in changes.items())):
        return "Derived correction requires static rectangular metal in orthogonal placements"
    pieces = []
    for path, trans in paths:
        for key, raw in changes.items():
            if key[0] in scope.base._neighbors:
                states = (key[1], raw, trial[key]) if strict or preserve else (raw, trial[key])
                pieces.append((path, key[0], [pya.Region(trans * p) for p in states]))

    def reason(path, layer, other, hits):
        if hits[-2] != hits[-1]:
            action = "breaks requested contact" if hits[-2] else "adds unrequested contact"
        elif hits[0] != hits[-1]:
            action = "breaks existing contact" if hits[0] else "adds new contact"
        else:
            return None
        return f"{'Parent ' if ed.parent else ''}{path} · {layer} {action} with {other}"

    def touches(a, b):
        return not a.interacting(b).is_empty()

    base, nets = scope.base, set()
    if join:
        (layer, polygon, *_), = changes
        nets.update(base.probe(layer, polygon.point_hull(0)))
    for i, (path, layer, states) in enumerate(pieces):
        # OPEN is allowed during ordinary editing, so replay alone cannot
        # prove that the original pad contacts survived the adjustment.
        if strict or preserve:
            for anchor in scope.base.anchors:
                if anchor.layer == layer and anchor.label != "wire":
                    hits = [any(p.inside(anchor.point) for p in r.each()) for r in states]
                    if change := reason(path, layer, anchor.net, hits):
                        return change
        # Taps are derived from the active layers, which are neighbors as well.
        peers = [k for k in ed.base._neighbors[layer] if k in ed.base.tech.layers]
        for peer_path, other, previous in pieces[:i]:
            if other in peers:
                hits = [touches(a, b) for a, b in zip(states, previous)]
                if change := reason(path, layer, f"{peer_path} {other}", hits):
                    return change
        bounds = pya.Box()
        for region in states:
            bounds += region.bbox()
        for other in peers:
            for poly in partial_snap.unselected(ed, changes, other, bounds):
                peer = pya.Region(poly)
                hits = [touches(r, peer) for r in states]
                change = reason(path, layer, other, hits)
                if join and hits[-1]:
                    at = other, poly.point_hull(0)
                    found = base.probe(*at)
                    nets.update(found)
                    if len(nets) > 1:
                        return f"{path} · {layer} connects " + " and ".join(sorted(nets))
                    if found or base.loose(*at):
                        continue
                if change:
                    return change
    return None


def placement_paths(ed):
    """Every occurrence of the edited cell below its attached root."""
    root = (ed.parent or ed).top
    return list(occurrences._paths(root, ed.top.cell_index(), set(ed.top.caller_cells()),
                                   root.name, pya.ICplxTrans()))


def placements(ed, paths=None, caller=None):
    """Occurrences with the extraction that holds their neighbours.

    A top-level multiple selection has a single identity placement.
    ``caller`` replaces a stale parent extraction.
    """
    if not ed.parent:
        return (partial_snap.Placement("", pya.ICplxTrans(), ed.base),)
    paths = placement_paths(ed) if paths is None else paths
    base = caller or ed.parent.base
    return tuple(partial_snap.Placement(path, trans, base) for path, trans in paths)


def solve(ed, tool, changes, target, grid, legal):
    """Intersect native and process grids, then test the complete batch.

    Each detached parent replay forwards the *same* local displacement
    through all occurrence transforms. This also handles moving obstacles
    (two facing copies can close a gap at twice the pointer displacement).
    """
    drag = target.to_itype(ed.dbu) - pya.Point()
    frames = {}
    if tool == "partial":
        found = partial_snap.frames(changes, drag)
        if not found:
            return
        frames, axis = found
    else:
        if bool(drag.x) == bool(drag.y) or any(k[1].moved(drag) != p for k, p in changes.items()):
            return
        axis = 0 if drag.x else 1
    span = (drag.x, drag.y)[axis]
    pitch = (grid.x, grid.y)[axis]
    if pitch <= 0 or abs(round(pitch / ed.dbu) * ed.dbu - pitch) > 1e-9:
        return
    step = native_snap.pitches(ed, grid)[axis]
    # Bound speculative extractions even at overview zoom.
    limit = min(8 * step, round(snap_pick.ENTER * snap_pick.pixel(ed)))
    for key in changes:
        spacing = ed.base.process.partial_spacing(key[0])
        if not spacing:
            return
        limit = min(limit, spacing[1])
    paths = placement_paths(ed)
    valid = {}
    first = -limit + (limit - span) % step
    for shift in range(first, limit + 1, step):
        if not shift or (span + shift) * span <= 0:
            continue
        offset = pya.Vector(shift, 0) if not axis else pya.Vector(0, shift)
        trial, guides = {}, []
        for key, poly in changes.items():
            if frames:
                frame, _, box = frames[key]
                y = box.top + (frame * offset).y
                if y <= box.bottom:
                    break
                edge = frame.inverted() * pya.Edge(box.left, y, box.right, y)
                trial[key] = pya.Polygon(frame.inverted() * pya.Box(box.left, box.bottom, box.right, y))
                point = edge.bbox().center()
            else:
                trial[key] = poly.moved(offset)
                point = trial[key].bbox().center()
                edge = None
            guides.append(landmarks.Candidate(point, "Shared", edge, origin=point - offset))
        else:
            if legal(trial, offset, _contact_change(ed, changes, trial, paths)):
                valid[shift] = offset, trial, tuple(guides)
    if not valid:
        return
    best = min(valid, key=lambda s: (abs(s), s * span))
    low = high = best
    while low - step in valid:
        low -= step
    while high + step in valid:
        high += step
    label = (f"Shared Δ{'xy'[axis]} [{low * ed.dbu:g}, {high * ed.dbu:g}] µm"
             f" step {step * ed.dbu:g} µm")
    offset, trial, guides = valid[best]
    # Draw the ends of the verified grid run alongside the selected edge.
    bounds = tuple(landmarks.Candidate(valid[s][2][0].point, "Limit")
                   for s in (low, high) if s != best)
    return offset, trial, guides + bounds, label
