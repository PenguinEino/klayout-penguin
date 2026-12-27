# SPDX-License-Identifier: GPL-3.0-or-later
"""Decide whether a click of a stock drawing tool already fixes a violation.

A drawing only grows. Metal that shorts two nets now, or that is too close to
another net, stays so whatever is drawn next. Everything else can still be
completed by a later point and is only shown. The finished shape gets the
complete check in any case.
"""
from . import budget, click_window, stock_delete, stock_draw, stock_preview, twisted
from .tech import Violation, pya

START_LIMIT = 0.25  # seconds of CPU time for all directions of a first point
DIRECTIONS = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (-1, -1), (1, -1))  # Right angles first


def assess(hooks, tool, shape):
    """The violation that stays with this new point, or None."""
    hooks._prepare()
    points = [shape.box.p1] if shape.is_box() else list(shape.path.each_point())
    hooks.tie([*points, points[-1]], None if len(points) < 2 else shape.path.polygon() if tool == "path" else
              pya.Path(points, 2 * hooks.work.grid).polygon())
    if tool == "path-start":
        return _width(hooks, shape.path) or _path_start(hooks, shape.path)
    if tool == "path":
        return _width(hooks, shape.path) or _path(hooks, shape.path)
    if tool == "polygon":
        return _edges(hooks, shape.path)
    return _corner(hooks, shape.box.p1)


def fixed(hooks, tool, path):
    """The same decision for a hypothetical point, without the replay that confirms it."""
    return (_path if tool == "path" else _edges)(hooks, path, confirm=False)


def _width(hooks, path):
    """An entered width that is off the grid. No wire can have it, so the first click already says so."""
    ed, work = hooks.ed, hooks.work
    if not ed.stops_drawing or not path.width % work.grid or not work.process.grid_rule:
        return None
    at = next(path.each_point())
    text = f"{hooks.layer} width {path.width * ed.dbu:.12g} µm off {work.grid * ed.dbu:g} µm grid"
    return Violation(work.process.grid_rule, text, hooks.layer, pya.Box(at, at).enlarged(path.width // 2))


def _nets(work, layer, region):
    return {net for _, _, owners in work._touches(layer, region) for net in owners}


def _region(shapes):
    region = pya.Region()
    for shape in shapes:
        region.insert(shape)
    return region


def _lasting(hooks, faults, shapes, path=None, gaps=None):
    """The clearest violation that no further point can repair, or None.

    Without a path, the shapes only stand for a part of the final outline.
    Their own dimensions mean nothing then. gaps keeps the answers of _shut()
    for a path that ends at its last point. Others only show a direction.
    """
    ed, work, layer = hooks.ed, hooks.work, hooks.layer
    work = work.whole.joined_by({layer: _region(shapes)})
    own = _nets(work, layer, _region(shapes)) if ed.stops_drawing else ()
    rules = work.rules.get(layer)
    if path is not None:
        *_, last = path.each_point()
        # The next segment covers what is this close to the last point.
        around = pya.Box(last, last).enlarged(path.width // 2 + (max(rules.width, rules.space) if rules else 0))

    def stays(fault):
        if fault.blocking:
            # A later point can still reach a net.
            return fault.rule != "UNKNOWN"
        if not ed.stops_drawing or fault.later or fault.rule in work.process.completion_rules:
            return False
        if work.process.stays_apart(fault, layer):
            return True
        if path is not None and (not fault.box.inside(around)
                                 or fault.kind == "width" and rules and path.width < rules.width):
            return True
        # Filling a gap to another net would short it.
        if own and any(_nets(work, layer, pya.Edges(e).extended(1, 1, 1, 1, False)) - own for e in fault.edges):
            return True
        # Metal that the wire has not reached yet ("space") can still be where it goes.
        if gaps is None or not rules or fault.kind != "notch":
            return False
        key = str(fault.box)
        if key not in gaps:
            gaps[key] = _shut(hooks, fault.box, path)
        return gaps[key]

    # An illegal angle also puts corners off the grid. Those are single points.
    return min(filter(stays, faults), default=None,
               key=lambda f: (not f.blocking, not f.box.width() and not f.box.height()))


def _shut(hooks, gap, path):
    """Whether the wire is back at earlier metal and leaves a gap there that one more straight segment cannot fill.

    A wire that has not arrived anywhere can still turn into the gap.
    """
    ed, work, layer = hooks.ed, hooks.work, hooks.layer
    points, rules = list(path.each_point()), work.rules[layer]
    last, back = points[-1], points[-2] - points[-1]
    if not (len(points) > 3 and pya.Path(points[:-2], path.width).polygon().inside(last) or work.probe(layer, last)):
        return False
    ahead = gap.moved(-last.x, -last.y)
    for x, y in DIRECTIONS[:4]:  # Nobody draws a slope through a loop only to fill it.
        # Past all corners of the gap, and further into the metal behind it.
        way = max(ahead.left * x, ahead.right * x) + max(ahead.bottom * y, ahead.top * y)
        if way <= 0 or x * back.y == y * back.x and x * back.x + y * back.y > 0:
            continue  # Away from the gap, or back over the last segment
        for more in (0, rules.space, rules.space + path.width):
            end = last + pya.Vector(x, y) * -(-(way + more) // work.grid * work.grid)
            if not pya.Path([last, end], path.width).polygon().touches(gap):
                break
            longer = path.dup()
            longer.points = [*points, end]
            # Metal that covers itself counts once. Otherwise only the overlap is reported, and no gap.
            metal = _region(_outline(hooks, longer)).merged()
            faults, _ = stock_preview._check(ed, work, layer, metal, trial=True)
            if not any(f.kind in ("space", "notch") and f.box.touches(gap) for f in faults):
                return False
    return True


def _check(hooks, shapes, path=None, gaps=None):
    faults, _ = stock_preview._check(hooks.ed, hooks.work, hooks.layer, _region(shapes))
    return _lasting(hooks, faults, shapes, path, gaps)


def _confirm(hooks, shapes, path=None, gaps=None):
    """Repeat the check of the finished shape. The preview may be incomplete."""
    ed = hooks.ed
    if not stock_delete.ready(ed):
        return None
    container = pya.Shapes()
    added = [container.insert(shape) for shape in shapes]
    # Shapes around the drawing usually prove the violation. Only they are fast.
    fault = _lasting(hooks, click_window.faults(ed, hooks.layer, added), shapes, path, gaps)
    if fault:
        return fault
    faults, _ = stock_delete.shape_faults(
        ed, lambda top: stock_draw._apply(ed, top, hooks.layer, hooks.draw_index, [], added), preview=False)
    return _lasting(hooks, faults, shapes, path, gaps)


def _every(hooks, alternatives, limit=None):
    """Pairs of (violation, shapes, path), or None as soon as one alternative stays legal."""
    left, found = limit and budget.Budget(limit), []
    for shapes, path in alternatives:
        fault = _check(hooks, shapes, path)
        if fault is None or left and left.spent():
            return None
        found.append((fault, shapes, path))
    return found


# Path

def _outline(hooks, path):
    """The geometry without the cap at the free end. The next segment replaces it."""
    path = path.dup()
    if path.round:
        # The arc covers less than a square cap.
        path.round, path.bgn_ext = False, 0
    whole = path.dup()
    path.end_ext = 0
    if hooks.ed.snaps:
        # A short last segment may have a grid outline only with its cap. That is what would be drawn.
        for candidate in (path, whole):
            try:
                corrected = hooks._path_outline(candidate)
            except (ValueError, RuntimeError):
                continue
            if corrected:
                return [corrected[0]]
            break
    return [path]


def _path(hooks, path, confirm=True):
    if path.num_points() < 2:
        return None
    shapes, gaps = _outline(hooks, path), {}
    fault = _check(hooks, shapes, path, gaps)
    if fault and confirm:
        fault = _confirm(hooks, shapes, path, gaps)
        return fault and _foreign_contact(hooks, fault, shapes, path)
    return fault


def _foreign_contact(hooks, fault, shapes, path):
    """Show a short where the path meets the other net, not its own metal.

    The extraction only knows that both nets are one now. The path has a
    direction, so its first point tells which of them is its own.
    """
    layer, metal = hooks.layer, _region(shapes).merged()
    work = hooks.work.whole.joined_by({layer: metal})
    start = next(path.each_point())
    own = work.probe(layer, start)
    if fault.rule != "SHORT" or len(own) != 1 or not own <= set(fault.nets):
        return fault
    sites = []
    for other, poly, owners in work._touches(layer, metal):
        if other == layer and owners and owners.isdisjoint(own) and owners & set(fault.nets):
            peer = pya.Region(poly)
            entry = (metal - peer).edges().intersections(peer.edges())
            sites.extend((edge.length(), edge.bbox()) for edge in entry.each())
    if not sites:
        return fault
    # A wire can cross the other net more than once. Show the first crossing.
    _, box = max(sites, key=lambda s: (s[0], -s[1].center().distance(start), str(s[1])))
    return fault._replace(layer=layer, box=box, edges=())


def _path_start(hooks, path):
    """A violation of every direction in which the path can leave its first point."""
    rules = hooks.work.rules.get(hooks.layer)
    origin, grid = next(path.each_point()), hooks.work.grid

    def stub(direction, length):
        result = path.dup()
        result.points = [origin, origin + pya.Vector(*direction) * length]
        return _outline(hooks, result), result

    # Any longer segment contains one of these.
    found = _every(hooks, (stub(direction, grid) for direction in DIRECTIONS), START_LIMIT)
    if not found:
        return None
    # Show a real width, not the length of the short segment.
    size = max(path.width, rules.width if rules else 0) if found[0][0].kind == "width" else grid
    return _confirm(hooks, *stub(DIRECTIONS[0], size))


# Box and Polygon

def _corner(hooks, point):
    """A violation on every side of the first corner."""
    grid = hooks.work.grid
    found = _every(hooks, (([pya.Box(point, point + pya.Vector(x, y))], None)
                           for x in (grid, -grid) for y in (grid, -grid)), START_LIMIT)
    return found and _confirm(hooks, found[0][1])


def _edges(hooks, path, confirm=True):
    """A violation of the fixed edges, on whichever side the interior will be."""
    points = list(path.each_point())
    fixed = [pya.Edge(a, b) for a, b in zip(points, points[1:]) if a != b]
    edges = pya.Edges(fixed)
    if edges.is_empty():
        return None
    found = _every(hooks, ((list(side(1).merged().each()), None) for side in (edges.extended_in, edges.extended_out)))

    def gap(item):
        a_b = item[0].edges
        return pya.EdgePair(*a_b).distance() if len(a_b) == 2 else 0

    if found:
        # Keep a proven short or spacing measurement even at a crossing.
        # The side facing away from the other net shows the real distance.
        fault, shapes, _ = max(found, key=gap)
        if confirm:
            fault = _confirm(hooks, shapes)
        if fault:
            return fault
    if hooks.ed.stops_drawing and len(fixed) >= 3:
        # No later click can undo a crossing of two fixed edges. The
        # provisional closing edge is absent, and meeting at a vertex
        # (including a return to the first point) is not a crossing.
        last = fixed[-1]
        for edge in fixed[:-2]:
            if (last.side_of(edge.p1) * last.side_of(edge.p2) < 0
                    and edge.side_of(last.p1) * edge.side_of(last.p2) < 0):
                at = last.crossing_point(edge)
                return twisted.fault(hooks.layer, pya.Box(at, at))
    return None
