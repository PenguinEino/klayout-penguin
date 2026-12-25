# SPDX-License-Identifier: GPL-3.0-or-later
"""DBU proposals for native Partial rectilinear edges.

A Partial drag moves every selected edge by the same local displacement.
A selection of several rectangles, or one rectangle in a shared definition,
therefore has one common shift *s* along a single axis of the edited cell.
Each edge is rotated to the top of its own frame. The physical neighbours
of every caller placement are mapped into that frame, so a rotated or
mirrored placement limits the same local edge as an unrotated one.

A single edge of a top-level polygon, including a hole, uses the same search
with its own contour replacement.
"""
from typing import NamedTuple

from . import alignment, landmarks, native_snap, snap_pick
from .snap_pick import BESIDE, RULE, Place
from .tech import pya


def _frame(old, new, drag):
    # Rotate the moving edge to the top. A native edge selection projects
    # away tangential mouse motion, while a corner can change two sides.
    if old.is_box() and new.is_box():
        for turn in range(4):
            frame = pya.Trans(turn, False, 0, 0)
            a, b = frame * old.bbox(), frame * new.bbox()
            if (a.left == b.left and a.right == b.right and a.bottom == b.bottom
                    and a.top != b.top and b.top - a.top == (frame * drag).y):
                return frame, a, b


def polygon_edge(old, new, drag):
    """Recover one directed edge, including a hole, from the native batch.

    KLayout orders both contours with material on the right. Rotate the
    selected edge to run east so positive local y always adds material.
    """
    if old.holes() != new.holes():
        return
    rings = [list(old.each_point_hull())]
    rings.extend(list(old.each_point_hole(i)) for i in range(old.holes()))
    removed = set(old.each_edge()) - set(new.each_edge())
    # Both incident segments must change, without losing any other edge.
    if len(removed) != 3:
        return
    for ring in rings:
        for i, b in enumerate(ring):
            a = ring[i-1]
            if pya.Edge(a, b) not in removed:
                continue
            turn = (0 if b.x > a.x else 2) if a.y == b.y else (3 if b.y > a.y else 1)
            frame = pya.Trans(turn, False, 0, 0)
            left, right = frame * a, frame * b
            y = left.y + (frame * drag).y
            if y == left.y:
                continue

            def replace(height):
                # Reject touching/crossing a fixed edge anywhere in the
                # swept strip, including either incident edge collapsing.
                strip = pya.Box(left, pya.Point(right.x, height))
                if any(strip.touches((frame * e).bbox()) for e in old.each_edge()
                       if e not in removed):
                    return
                points = ring.copy()
                offset = frame.inverted() * pya.Vector(0, height - left.y)
                points[i-1], points[i] = a + offset, b + offset
                trial = pya.Polygon(points if ring is rings[0] else rings[0])
                for hole in rings[1:]:
                    trial.insert_hole(points if hole is ring else hole)
                return trial

            trial = replace(y)
            if trial is not None and trial == new:
                source = pya.Edge(left, right).bbox()
                return frame, source, source.moved(0, y - left.y), replace


def _wide_metal(ed, layer, trial, gap):
    """The wide metal around this gap after the edit.

    The trial must only add metal, so its union with the extracted layer is
    the edited layer. Fetch whole polygons, since erosion is not local.
    """
    metal = pya.Region(trial)
    for shape in ed.base._raw[layer].each_touching(trial.bbox() + gap):
        metal += shape.polygon
    return ed.base.process.wide_region(layer, metal.merged())


def frames(changes, drag):
    """Return ``{key: (frame, source, box)}`` and the common local axis.

    None unless every change is a rectangle edge moving along one axis.
    """
    result = {}
    for key, poly in changes.items():
        frame = _frame(key[1], poly, drag)
        if not frame:
            return None
        result[key] = frame
    axes = {0 if frame.angle % 2 else 1 for frame, _, _ in result.values()}
    if len(axes) != 1:
        return None
    return result, axes.pop()


class Placement(NamedTuple):
    """One occurrence of the edited cell. ``path`` is empty at the top."""
    path: str
    trans: pya.ICplxTrans
    base: object


class Bound(NamedTuple):
    """A rule limit on the common shift, from one placement and edge."""
    shift: int
    upper: bool
    rule: str
    distance: int
    layer: str
    path: str
    optional: bool = False


def _optional(before, distance, line):
    """Whether staying connected to this metal avoids its clearance.

    The edge started inside unselected metal, so the clearance only counts
    once the edge has left it.
    """
    return distance > 0 and line.p1.y <= before.top


def _allows(bound, shift):
    return shift <= bound.shift if bound.upper else shift >= bound.shift


def _unit(axis):
    return pya.Vector(1, 0) if axis == 0 else pya.Vector(0, 1)


def _sign(frame, axis):
    # The frame maps the local axis to ±y. A mirrored caller is already
    # resolved by the placement transform, never by the frame.
    return (frame * _unit(axis)).y


def _dragged(table, placements):
    """Source edges that move with the edit, by layer, in every occurrence."""
    result = {}
    for placement in placements:
        for key, (frame, source, _) in table.items():
            edge = frame.inverted() * pya.Edge(source.left, source.top, source.right, source.top)
            result.setdefault(key[0], pya.Edges()).insert(edge.transformed(placement.trans))
    return result


def unselected(ed, changes, layer, bounds, gone=()):
    """Records of a layer that stay during the edit, in root coordinates. Those in ``gone`` are redrawn with it."""
    scope = ed.parent or ed
    root = scope.top
    index = root.layout().find_layer(*scope.base.tech.layers[layer])
    if index is None:
        return []
    selected = {key[3] for key in changes if key[0] == layer}
    result = []
    it = root.begin_shapes_rec_touching(index, bounds)
    try:
        it.shape_flags = pya.Shapes.SBoxes | pya.Shapes.SPolygons | pya.Shapes.SPaths
        while not it.at_end():
            shape = it.shape()
            if it.cell() != ed.top or hash(shape) not in selected and shape.polygon not in gone:
                result.append(it.itrans() * shape.polygon)
            it.next()
    finally:
        it._destroy()
    return result


def vacated(ed, changes, layer, sources, gone=()):
    """What the selection leaves behind of its old places. Other shapes under them stay, merged metal hides that."""
    left = pya.Region(sources)
    return left - pya.Region(unselected(ed, changes, layer, left.bbox(), gone)) if sources else left


def _covered(ed, changes, layer, box):
    """Whether unselected metal alone already fills the margin of a rule."""
    return pya.Region(box).inside(pya.Region(unselected(ed, changes, layer, box)).merged()).count() > 0


def _limit_lines(ed, changes, table, placements, limit, faults, shared, extra=()):
    """Yield ``(key, placement, rule, distance, frame line)`` per opposing edge.

    Clearance uses opposing mask edges with a common projection. Use the
    physical index of each scope even when the other mask is off screen.
    The masks are merged, so an unselected shape can continue the metal of
    a selected one. A shared search drops only the dragged edges, never the
    selected area, which would cut that metal and leave a false edge.
    ``extra`` adds limits that the caller filters, in the same format.
    """
    dragged = _dragged(table, placements) if shared else {}
    every = sum(dragged.values(), pya.Edges())
    for key, (frame, before, box) in table.items():
        layer, old = key[:2]
        inverse = frame.inverted()
        for placement in placements:
            to_frame = pya.ICplxTrans(frame) * placement.trans.inverted()
            process = placement.base.process
            source = old.transformed(placement.trans)
            for rule, distance, mask in (*process.partial_limits(layer, source, faults), *extra):
                ref = box.top + distance
                band = pya.Box(box.left, ref - limit, box.right, ref + limit)
                query = (inverse * band).transformed(placement.trans)
                if mask is None:
                    found = pya.Region()
                    for s in placement.base._raw[layer].each_touching(query):
                        found.insert(s.polygon)
                else:
                    found = mask.interacting(pya.Region(query))
                lines = found.edges()
                if shared and distance > 0:
                    # Dragged edges and their copies in other placements move
                    # together. The final replay checks their contact. The
                    # enclosed masks of the negative rules never move.
                    lines -= dragged[layer] if mask is None else every
                for line in lines.each():
                    line = line.transformed(to_frame)
                    if line.dy() or line.dx() * distance >= 0 or not line.bbox().touches(band):
                        continue
                    # The dragged edge started and ends beyond this edge.
                    if distance > 0 and line.p1.y <= min(before.top, box.top):
                        continue
                    if shared and mask is not None:
                        # Other connected metal can already meet this rule.
                        margin = pya.Box(max(line.bbox().left, box.left), line.p1.y - distance,
                                         min(line.bbox().right, box.right), line.p1.y)
                        margin = (inverse * margin).transformed(placement.trans)
                        if _covered(ed, changes, layer, margin):
                            continue
                    yield key, placement, rule, distance, line


def _narrow_lines(ed, changes, table, signs, placements, limit, replace):
    """Yield ``(key, rule, width, frame line)`` per opposite side that is a minimum width away from a place nearby.

    The width is that of all metal together. So the metal has to be too narrow one grid step further in, or another
    shape already fills it. This side of the limit and the other one have the same place.
    """
    for key, (frame, _, box) in table.items():
        layer = key[0]
        if layer not in ed.base.tech.routing:
            continue
        inverse, width = frame.inverted(), ed.base.rules[layer].width
        band = pya.Box(box.left, box.top - width - limit, box.right, box.top - width + limit)
        for placement in placements:
            to_frame = pya.ICplxTrans(frame) * placement.trans.inverted()
            around = (inverse * band.enlarged(0, width)).transformed(placement.trans)
            others = unselected(ed, changes, layer, around)
            sides = pya.Region([*others, *(k[1].transformed(p.trans) for k in table if k[0] == layer for p in placements)])
            done = set()
            for line in sides.merged().edges().each():
                line = line.transformed(to_frame)
                y = line.p1.y + width
                # KLayout keeps the material on the right, here above.
                if (line.dy() or line.dx() >= 0 or y in done or abs(y - box.top) > limit
                        or min(line.p1.x, box.right) <= max(line.p2.x, box.left)):
                    continue
                near = _trial(table, signs, (y - ed.base.grid - box.top) * signs[key], replace)
                if near is None or any(not p.area2() for p in near.values()):
                    continue
                metal = pya.Region([*others, *(p.transformed(at.trans) for k, p in near.items() if k[0] == layer for at in placements)])
                edge = (inverse * pya.Edge(box.left, y - ed.base.grid, box.right, y - ed.base.grid)).transformed(placement.trans)
                if any(edge.contains(e.p1) and edge.contains(e.p2) for pair in metal.merged().width_check(width).each()
                       for e in (pair.first, pair.second)):
                    done.add(y)
                    yield key, ed.base.process.width_code(layer), width, line


def proposals(ed, changes, target, grid, faults=(), placements=None, kept=None):
    """Yield one candidate per nearby common shift, with exact replacements.

    Without ``placements`` the edited cell's own extraction is the only
    scope. Shared callers pass every occurrence and its parent extraction.
    Alignment can also use a disjoint parallel edge, a center or a terminal in
    the visible viewport. ``kept`` holds the displacement of the last one.
    """
    drag = target.to_itype(ed.dbu) - pya.Point()
    shared = placements is not None
    found, replace = frames(changes, drag), None
    if not shared and len(changes) == 1:
        (single, new), = changes.items()
        if not single[1].is_box() and single[0] in ed.base.tech.routing:
            edge = polygon_edge(single[1], new, drag)
            if edge:
                *moving, replace = edge
                found = {single: tuple(moving)}, 0 if moving[0].angle % 2 else 1
    if not found:
        return
    table, axis = found
    if not all(ed.base.process.partial_spacing(key[0]) for key in changes):
        return
    if not shared:
        placements = (Placement("", pya.ICplxTrans(), ed.base),)
    step = (grid.x, grid.y)[axis]
    pitch = round(step / ed.dbu)
    if pitch <= 0 or abs(pitch * ed.dbu - step) > 1e-9:
        return
    px, span = snap_pick.pixel(ed), (drag.x, drag.y)[axis]
    limit = round(snap_pick.SEARCH * px)
    signs = {key: _sign(frame, axis) for key, (frame, _, _) in table.items()}
    # The first key orders ties exactly as the single-edge search did.
    first = next(iter(table))
    places, bounds = [], []

    def admissible(shift):
        if abs(shift) > limit or shift % pitch:
            return False
        for key, (_, source, box) in table.items():
            y = box.top + shift * signs[key]
            if (y % ed.base.grid or (not replace and y <= box.bottom)
                    or (y - source.top) * (box.top - source.top) <= 0):
                return False
        return True

    def add(key, y, edge, label=None, guide=None, room=0):
        shift = (y - table[key][2].top) * signs[key]
        if admissible(shift):
            y0 = table[first][2].top + shift * signs[first]
            places.append(((y0, edge.left, edge.right), Place(span + shift, RULE if label else BESIDE,
                                                              (key, edge, label, guide), room)))

    wide, extra = None, ()
    if replace and single[0] in ed.base.tech.wide:
        wide = single[0] + ".SW"
        extra = (wide, ed.base.clearance(single[0], True), None),
    wide_fault = any(f.rule == wide for f in faults)
    metals = {}  # Many facing edges can share one height.

    def applies(y, line):
        # Legal input has no fault to say that the edge is wide. Test the
        # gap one grid inside the limit, where the rule would be broken.
        if wide_fault:
            return True
        frame, source, box = table[single]
        inverse = frame.inverted()
        near = y + ed.base.grid
        left, right = max(line.left, box.left), min(line.right, box.right)
        if y <= source.top or left >= right:
            return False
        if y not in metals:
            trial = replace(near)
            metals[y] = pya.Region() if trial is None else _wide_metal(
                ed, single[0], trial, inverse * pya.Box(box.left, near, box.right, line.bottom))
        gap = inverse * pya.Box(left, near, right, line.bottom)
        return not metals[y].interacting(pya.Region(gap)).is_empty()

    # Use the physical index even when the other well is outside the view.
    lines = _limit_lines(ed, changes, table, placements, limit, faults, shared or len(changes) > 1, extra)
    for key, placement, rule, distance, line in lines:
        y = line.p1.y - distance
        top = table[key][2].top
        if wide and rule == wide and not (abs(y - top) <= limit and applies(y, line.bbox())):
            continue
        shift = (y - top) * signs[key]
        # Clearance caps the frame height; an enclosure keeps a minimum.
        bounds.append(Bound(shift, (distance > 0) == (signs[key] > 0), rule, distance, key[0],
                            placement.path, _optional(table[key][1], distance, line)))
        label = f"{rule} {abs(distance) * ed.dbu:g} µm"
        if placement.path:
            label += " · " + placement.path
        add(key, y, line.bbox(), label, room=abs(distance))
    for key, rule, width, line in _narrow_lines(ed, changes, table, signs, placements, limit, replace):
        add(key, line.p1.y + width, line.bbox(), f"{rule} {width * ed.dbu:g} µm", room=width)

    selected = {(key[0], key[1]) for key in changes}
    for key, (frame, _, box) in table.items():
        inverse = frame.inverted()
        view = frame * ed.view.box().to_itype(ed.dbu)
        band = pya.Box(view.left, box.top - limit, view.right, box.top + limit)
        edge = inverse * pya.Box(box.left, box.top, box.right, box.top)
        at, extent = alignment._span(edge, axis)[0], alignment._span(edge, 1 - axis)
        for name in ed.base.tech.layers:
            if not ed.base.process.partial_spacing(name):
                continue
            metal = [poly for poly, _, source in alignment.beside(ed, name, axis, [at], extent, skip=selected) if source == name]
            for poly in metal:
                for to, kind, point, line in alignment._features(poly, poly.is_box(), axis, 0):
                    line = frame * (line if kind == "Edge" else pya.Box(point, point))
                    if line.touches(band):
                        guide = alignment.Guide("XY"[axis], to, kind, name, point, poly.bbox())
                        add(key, (frame * point).y, line, guide=guide)
            for a in alignment._pins(ed.base, name, axis, at - limit, at + limit):
                p = frame * a.point
                if band.contains(p) and any(poly.inside(a.point) for poly in metal):
                    site = pya.Box(a.point, a.point).enlarged(4 * ed.base.grid)
                    guide = alignment.Guide("XY"[axis], alignment._coordinate(a.point, axis), "Pin", name, a.point, site)
                    add(key, p.y, pya.Box(p, p), guide=guide)

    # Bound the number of speculative replacements on a dense display.
    # Outside the common range of the known limits no candidate can pass.
    def inside(shift):
        return not shared or all(b.optional or _allows(b, shift) for b in bounds)

    found = [place for _, place in sorted(places, key=lambda item: item[0]) if inside(place.at - span)]
    for place in snap_pick.ranked(found, span, px, (kept or {}).get(axis), pitch // 2)[:4]:
        (source_key, edge, label, line), shift = place.what, place.at - span
        suffix = range_label([b for b in bounds if _allows(b, shift)], axis, ed.dbu, span) if shared else ""
        trial = _trial(table, signs, shift, replace)
        if trial:
            yield _candidate(table, signs, axis, shift, trial, source_key, edge, label, line, suffix, ed.base.tech)

    # With a fine native grid, ordinary drags between landmarks should
    # still land on the manufacturing grid. Keep fixed vertices.
    _, _, box = table[first]
    if box.top % ed.base.grid:
        common_pitch = native_snap.pitches(ed, grid)[axis]
        y = round(box.top / common_pitch) * common_pitch
        shift = (y - box.top) * signs[first]
        if not any(p.at == span + shift for _, p in places) and abs(shift) <= ed.base.grid and admissible(shift):
            trial = _trial(table, signs, shift, replace)
            if trial:
                yield _unit(axis) * shift, trial, "Grid", ()


def _trial(table, signs, shift, replace=None):
    """The replacement shapes, or None when a contour cannot follow."""
    if replace:
        (key, (_, _, box)), = table.items()
        poly = replace(box.top + shift * signs[key])
        return None if poly is None else {key: poly}
    return {key: pya.Polygon(frame.inverted() * pya.Box(box.left, box.bottom, box.right,
                                                         box.top + shift * signs[key]))
            for key, (frame, _, box) in table.items()}


def _candidate(table, signs, axis, shift, trial, source_key, edge, label, line, suffix, tech):
    markers = []
    for key, (frame, _, box) in table.items():
        inverse = frame.inverted()
        y = box.top + shift * signs[key]
        at = inverse * pya.Point(box.center().x, y)
        if key != source_key:
            markers.append(landmarks.Candidate(at, "Shared", inverse * pya.Edge(box.left, y, box.right, y)))
            continue
        guides = ()
        if label is None:
            kind, text = "Edge", "Parallel edge" if line.kind == "Edge" else line.description
            guides = line,
            guide = pya.Edge(min(edge.left, box.left), y, max(edge.right, box.right), y)
        else:
            kind, text = "Clearance", label
            guide = pya.Edge(edge.p1, edge.p2)
            if key[0] not in tech.routing:  # The distances of metal are measured, see snap_marks.
                rule, box = label.split(" ")[0], inverse * edge
                other = next((name for name in rule.split(".") if name != key[0] and name in tech.layers), key[0])
                guides = alignment.Guide("XY"[axis], alignment._coordinate(at, axis), "Limit", other, box.p1, box, rule, key[0]),
        markers.insert(0, landmarks.Candidate(at, kind, inverse * guide, guides=guides))
    if suffix:
        text += " · " + suffix
    return _unit(axis) * shift, trial, text, tuple(markers)


def common(bounds):
    """The binding lower and upper limits of the common shift."""
    low = max((b for b in bounds if not b.upper), key=lambda b: b.shift, default=None)
    high = min((b for b in bounds if b.upper), key=lambda b: b.shift, default=None)
    return low, high


def range_label(bounds, axis, dbu, span):
    """Common range of the known limits, from the original edges in µm.

    Every selected edge has the same displacement along the cell's axis.
    """
    low, high = common(bounds)
    name = f"Common Δ{'xy'[axis]} from original"
    if low and high:
        return f"{name} [{(span + low.shift) * dbu:g}, {(span + high.shift) * dbu:g}] µm"
    if high:
        return f"{name} ≤ {(span + high.shift) * dbu:g} µm"
    if low:
        return f"{name} ≥ {(span + low.shift) * dbu:g} µm"
    return f"{name} unbounded nearby"


def conflict(ed, changes, target, grid, faults, placements):
    """Explain an empty common range: placement, layer and amount.

    Displacements are measured from the original edges, which is common to
    every selected edge. A correction must keep the drag's side, so the
    first grid step beyond the original is an implicit limit as well.
    Return None while the nearby limits still overlap.
    """
    drag = target.to_itype(ed.dbu) - pya.Point()
    found = frames(changes, drag)
    if not found:
        return None
    table, axis = found
    spacings = [ed.base.process.partial_spacing(key[0]) for key in changes]
    if not all(spacings):
        return None
    span = (drag.x, drag.y)[axis]
    step = native_snap.pitches(ed, grid)[axis]
    if not span or step <= 0:
        return None
    # Look one spacing beyond the widest rule on either side of the pointer.
    limit = 2 * max(s[1] for s in spacings) + abs(span)
    signs = {key: _sign(frame, axis) for key, (frame, _, _) in table.items()}
    bounds = []
    for key, placement, rule, distance, line in _limit_lines(ed, changes, table, placements, limit, faults, True):
        if _optional(table[key][1], distance, line):
            continue
        shift = (line.p1.y - distance - table[key][2].top) * signs[key]
        bounds.append(Bound(span + shift, (distance > 0) == (signs[key] > 0), rule, distance, key[0],
                            placement.path))
    side = Bound(step if span > 0 else -step, span < 0, "", 0, "", "")
    low, high = common(bounds + [side])
    if not low or not high or low.shift <= high.shift:
        return None
    name, dbu = "Δ" + "xy"[axis], ed.dbu

    def describe(bound):
        relation = "≤" if bound.upper else "≥"
        if bound is side:
            return f"Drag side needs {name} {relation} {bound.shift * dbu:g} µm"
        where = bound.path or ed.top.name
        return (f"{where} · {bound.layer} {bound.rule} {abs(bound.distance) * dbu:g} µm"
                f" needs {name} {relation} {bound.shift * dbu:g} µm")

    first, second = (high, low) if high is not side else (low, high)
    return (f"No common range from original · {describe(first)} · {describe(second)}"
            f" · short by {(low.shift - high.shift) * dbu:g} µm")
