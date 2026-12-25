# SPDX-License-Identifier: GPL-3.0-or-later
"""Small, grid-aligned corrections to native drawing candidates.

Geometry references can attract a free point. Correct clearance on an
axial first leg only if its original start stays connected. Check complete
polygons and never use a previous hover. Center, square and Boolean tools
retain their own constraints.
"""
from math import floor, gcd, isqrt

import pya

from . import snap_pick


def polygon_mode(ed):
    """The angles between the points of a drawing, as in the native tools: the setting, or right angles with Shift."""
    return "ortho" if ed.square else ed.view.get_config("edit-connect-angle-mode")


def _direction(before, after, mode):
    # A small attraction must not turn an already constrained leg, even
    # if another allowed direction would also be close to its anchor.
    if mode in ("any", "", "global", "polygon-forward", "polygon-reverse"):
        if before.x and before.y and abs(before.x) != abs(before.y):
            return True
    return (before.x * after.y == before.y * after.x
            and before.x * after.x + before.y * after.y > 0)


def polygon_first(mode, extent, point, q):
    """The native first-edge hook supplies the bounding box and moving end."""
    fixed = pya.Point(extent.left + extent.right - point.x, extent.bottom + extent.top - point.y)
    if fixed == point:
        return q == point
    return q != fixed and _direction(point - fixed, q - fixed, mode)


def _keeps_legs(points, moved, delta, mode):
    # With automatic closure the native tool translates two corners together.
    # Check only legs crossing the moving/fixed boundary. Unrelated edges can
    # have been created under a different connection constraint.
    for i, b in enumerate(points):
        a = points[i - 1]
        if (a in moved) != (b in moved):
            # Free drawing has one working leg. The other side just closes
            # the preview. Older overlays lack click order, so guard both.
            if mode == "polygon-forward" and b not in moved:
                continue
            if mode == "polygon-reverse" and a not in moved:
                continue
            old = b - a
            new = old + delta if b in moved else old - delta
            if not _direction(old, new, mode):
                return False
    return True


def _proposals(tool, shape, point, mode="any"):
    """Yield movable axes, direction away from the anchor, and a DBU builder."""
    if tool == "box" and shape.is_box():
        box = shape.box
        fixed = pya.Point(box.left + box.right - point.x, box.bottom + box.top - point.y)
        if pya.Box(fixed, point) == box:
            for axis, span in enumerate((point.x - fixed.x, point.y - fixed.y)):
                if span:
                    yield axis, span, lambda q: pya.Polygon(pya.Box(fixed, q))
    if tool == "path" and shape.is_path():
        path = shape.path.dup()
        vertices = list(path.each_point())
        if len(vertices) >= 2 and vertices[-1] == point:
            def build(q):
                path.points = vertices[:-1] + [q]
                return path.polygon()
            edge = point - vertices[-2]
            if edge.x and not edge.y:
                yield 0, edge.x, build
            elif edge.y and not edge.x:
                yield 1, edge.y, build
    if tool.startswith("polygon") and shape.is_polygon():
        poly = shape.polygon
        vertices = list(poly.each_point_hull())
        if poly.holes() or len(vertices) < 3 or vertices.count(point) != 1:
            return
        index = vertices.index(point)
        for axis in (0, 1):
            if tool not in ("polygon", "polygon-close-y" if axis else "polygon-close-x"):
                continue
            coord = (lambda p: p.y) if axis else (lambda p: p.x)
            neighbors = [vertices[index - 1], vertices[(index + 1) % len(vertices)]]
            anchors = [p for p in neighbors if coord(p) != coord(point)]
            if not anchors:
                continue
            moved = {point}
            if tool != "polygon":
                # Only the automatic closing vertex is allowed to follow
                # this point. An earlier mouse click is fixed.
                if len(anchors) != 1:
                    continue
                moved.update(neighbors)
                moved.remove(anchors[0])

            def build(q, selected=moved):
                if not _keeps_legs(vertices, selected, q - point, mode):
                    return None
                return pya.Polygon([p + (q - point) if p in selected else p for p in vertices])

            yield axis, max((coord(point) - coord(p) for p in anchors), key=abs), build


def contacts(work, layer, region):
    # Keep distinct landings even when they share an owner or cluster.
    result = {(k, poly.dup()) for k, poly, _ in work._touches(layer, region)}
    result.update((a.layer, a.point, a.net) for a in work.anchors
                  if a.layer == layer and a.label != "wire"
                  and any(poly.inside(a.point) for poly in region.each()))
    return result


def corner_shift(corner, axis, step):
    """First axial grid displacement reaching the circle, with exact DBU ties."""
    along, across = corner[axis], corner[1 - axis]
    square = corner[2] ** 2 - across ** 2
    if square <= along ** 2:
        return 0
    required = isqrt(square - 1) + 1
    return (required - along + step - 1) // step * step


def _axis_candidates(work, layer, faults, axis, span, step, limit, *, derived=False):
    """Include narrow and wide spacing boundaries and the minimum width."""
    rule = work.rules[layer]
    gaps = (rule.width, rule.space, work.clearance(layer, True))
    shifts = set()
    for fault in faults:
        if fault.layer == layer and not fault.box.empty():
            if fault.corner:
                amount = corner_shift(fault.corner, axis, step)
                if amount:
                    shifts.add(amount)
                continue
            gap = fault.box.height() if axis else fault.box.width()
            # A slightly tilted polygon edge may need alignment with its
            # other vertex before a clearance boundary is reachable.
            if 0 < gap <= limit and gap % step == 0:
                shifts.add(gap)
            minimum = work.process.correction_minimum(fault) if derived else None
            for required in (minimum,) if minimum else gaps:
                if 0 < gap < required:
                    shifts.add((required - gap + step - 1) // step * step)
    for amount in sorted(shifts):
        if amount > limit:
            break
        for sign in (-1, 1):
            if sign * amount + abs(span) > 0:
                shift = sign * amount if span > 0 else -sign * amount
                yield pya.Vector(0, shift) if axis else pya.Vector(shift, 0)


def tolerance(ed, layer):
    """Shared correction limit in DBU for edit tools and pending moves."""
    return min(ed.base.rules[layer].space, round(snap_pick.ENTER * snap_pick.pixel(ed)))


def suggestions(ed, work, layer, tool, target, grid, shape, trans, faults, mode="any"):
    if (not faults or any(f.blocking for f in faults) or layer not in work.tech.routing
            or min(grid.x, grid.y) <= 0 or abs(trans.mag - ed.dbu) > 1e-12
            or trans.angle != 0 or trans.is_mirror()):
        return
    origin = trans.inverted() * target
    metal = pya.Region(shape.polygon)
    nets = {n for _, _, owners in work._touches(layer, metal) for n in owners}
    if len(nets) != 1:
        return
    net, = nets
    # Bound the correction in screen pixels and in process units. A distant
    # illegal endpoint stays under the cursor and is rejected at commit.
    limit = tolerance(ed, layer)
    # For equal steps the smaller component increases squared distance
    # less (2 * component * step + step²), independent of view orientation.
    corners = {f.corner for f in faults if f.corner}
    tie = next(iter(corners)) if len(corners) == 1 else (0, 0)
    proposals = []
    for axis, span, build in _proposals(tool, shape, origin, mode):
        pitch = grid.y if axis else grid.x
        units = round(pitch / ed.dbu)
        if not units or abs(units * ed.dbu - pitch) > 1e-9:
            continue
        step = units * work.grid // gcd(units, work.grid)
        for offset in _axis_candidates(work, layer, faults, axis, span, step, limit, derived=True):
            proposals.append((offset, build, tie[axis]))
    for offset, build, _ in sorted(proposals, key=lambda item: (abs(item[0].x) + abs(item[0].y), item[2])):
        trial = build(origin + offset)
        if trial is None or (shape.is_polygon() and trial.num_points_hull() != shape.polygon.num_points_hull()):
            continue
        region = pya.Region(trial)
        if not any(owners == {net} for _, _, owners in work._touches(layer, region)):
            continue
        if ((corners or work.process.needs_snap_replay(layer, metal.bbox() + region.bbox()))
                and contacts(work, layer, metal) != contacts(work, layer, region)):
            continue
        adds = {layer: region}
        if work.check(net, adds):
            continue
        if ed.parent:
            from . import occurrences
            if occurrences.check(ed, adds, True, net=net):
                continue
        yield trans * (origin + offset) - target, trial


def edit_grid(ed):
    spec = ed.view.get_config("edit-grid")
    if spec in ("", "global"):
        spec = ed.view.get_config("grid-micron")
    xy = [float(x) for x in spec.split(",")] if spec not in ("none", "") else [0]
    return xy[0], xy[-1]


def hover_grid(ed, point):
    """Apply lay::snap_xy in microns before DBU conversion, even without Smart snap."""
    sx, sy = edit_grid(ed)
    if min(sx, sy) > 1e-10:
        point = pya.DPoint(floor(point.x / sx + .5 + 1e-10) * sx,
                           floor(point.y / sy + .5 + 1e-10) * sy)
    return point.to_itype(ed.dbu)


def pitches(ed, grid=None):
    """Intersect native and manufacturing grids without changing the user's settings."""
    xy = edit_grid(ed) if grid is None else (grid.x, grid.y)
    g = ed.base.grid
    return tuple(n * g // gcd(n, g) for n in (max(1, round(x / ed.dbu)) for x in xy))


def aligned(point, steps):
    sx, sy = steps
    return pya.Point(round(point.x / sx) * sx, round(point.y / sy) * sy)


def retract(path, point, steps, limit):
    """Shorten only the last diagonal along its ray, within the snap radius."""
    pts = list(path.each_point())
    if len(pts) < 2 or pts[-1] != point or aligned(point, steps) != point:
        return
    d = point - pts[-2]
    if not d.x or abs(d.x) != abs(d.y):
        return
    pitch = steps[0] * steps[1] // gcd(*steps)
    for i in range(1, 13):
        step = i * pitch
        if step >= abs(d.x) or 2 * step**2 > limit**2:
            break
        yield point - pya.Vector(step if d.x > 0 else -step, step if d.y > 0 else -step)


def diagonal_target(path, point, steps, tol):
    """Project a near-diagonal free endpoint onto its original quadrant."""
    pts = list(path.each_point())
    if len(pts) < 2 or pts[-1] != point:
        return None
    anchor = pts[-2]
    if aligned(anchor, steps) != anchor:
        return None
    dx, dy = point.x - anchor.x, point.y - anchor.y
    x, y = abs(dx), abs(dy)
    if x == y or abs(x - y) > min(2 * tol, min(x, y) // 5):
        return None
    pitch = steps[0] * steps[1] // gcd(*steps)
    length = round((x + y) / (2 * pitch)) * pitch
    q = anchor + pya.Vector(length if dx > 0 else -length, length if dy > 0 else -length)
    if length and (x - length)**2 + (y - length)**2 <= tol**2:
        return q
    return None


def start_point(work, layer, point, steps, choices):
    """(point, its choice or None) of the best one that connects to nothing else."""
    # A geometry reference is never authority to change electrical ownership.
    if layer in work.tech.routing:
        def site(p):
            return work._cluster(layer, p)
    else:
        # A cut or a device mask belongs to the conductors it lies on.
        def site(p):
            return [work._cluster(k, p) for k in work._neighbors.get(layer, ())]
    cluster = site(point)
    for c in choices:
        q = c.point
        if q != aligned(q, steps):
            continue
        if site(q) == cluster or (cluster is None and c.source == layer and not c.axis):
            return q, c
    q = aligned(point, steps)
    if site(q) != cluster:
        return point, None
    return q, None


def endpoint(tool, shape, point, q, mode="any", path_outline=None):
    """Construct precisely the free endpoint change supported by the native tool."""
    if shape.is_box() and tool == "box":
        b = shape.box
        a = pya.Point(b.left + b.right - point.x, b.bottom + b.top - point.y)
        if pya.Box(a, point) == b and a.x != q.x and a.y != q.y:
            return pya.Polygon(pya.Box(a, q))
    elif shape.is_path() and tool in ("path", "path-first"):
        path = shape.path.dup()
        pts = list(path.each_point())
        if len(pts) < 2 or pts[-1] != point or pts[-2] == q:
            return None
        d = point - pts[-2]
        if (not d.x and q.x != point.x) or (not d.y and q.y != point.y):
            return None
        if abs(d.x) == abs(d.y) and abs(q.x - pts[-2].x) != abs(q.y - pts[-2].y):
            return None
        path.points = pts[:-1] + [q]
        if path_outline:
            try:
                corrected = path_outline(path)
            except ValueError:
                return None
            if corrected:
                return corrected[0]
        return path.polygon()
    elif shape.is_polygon() and tool == "polygon":
        poly = shape.polygon
        pts = list(poly.each_point_hull())
        if not poly.holes() and pts.count(point) == 1 and q not in pts:
            if not _keeps_legs(pts, {point}, q - point, mode):
                return None
            pts[pts.index(point)] = q
            trial = pya.Polygon(pts)
            if trial.num_points_hull() == len(pts):
                return trial
