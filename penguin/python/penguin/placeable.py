# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the next point of a stock drawing can go.

This is a display. Every click is still judged on its own by stock_click and
stock_draw. Two methods give the area:

* Along a fixed direction a drawing only grows, so its reach is one number.
  The check of the click itself finds that number to one grid step.
* A free corner has a two-dimensional area. It is composed from the clearance
  around each conductor, and the check of the click then confirms samples of
  its border. One disagreement withdraws the whole area.

All functions are generators. The caller runs them in small time slices.
"""
from math import cos, floor, hypot, pi, sin
from typing import NamedTuple

from . import stock_click, stock_preview
from .tech import pya

DIAGONAL = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))
ORTHO = DIAGONAL[::2]
LIMIT = 400  # Conductors in the window. Beyond them a smaller window is used.
SAMPLES = 24


class Crowded(ValueError):
    """Too much geometry for the whole window."""


class Unjudged(ValueError):
    """No honest answer. Nothing may look placeable."""


class Limit(NamedTuple):
    """What stops the drawing at a border."""
    point: pya.Point
    rule: str
    peer: object  # The polygon or edges in the way.
    fault: object = None


class Area(NamedTuple):
    lit: pya.Region
    limits: list
    contacts: list = []  # [(edge, net)] where an unconnected drawing first touches a net


class Conductor(NamedTuple):
    layer: str
    nets: frozenset
    polygon: pya.Polygon
    space: int  # Clearance that a separate shape has to keep, or 0.
    loose: bool = False  # Without a net, free to take that of the drawing.


def _circle(radius, count=64):
    return pya.Polygon([pya.Point(round(radius * cos(2 * pi * i / count)), round(radius * sin(2 * pi * i / count)))
                        for i in range(count)])


def _near(work, layer, window, space, wide_space):
    found = []
    wide = work.tech.wide.get(layer)
    for k in work._neighbors[layer]:
        for shape in work._index[k].each_touching(window.enlarged(wide_space)):
            if len(found) == LIMIT:
                raise Crowded("Too many shapes")
            poly = shape.polygon
            gap = space if k == layer else 0
            if gap and wide and not work.process.wide_region(layer, pya.Region(poly)).is_empty():
                gap = wide_space
            at = poly.point_hull(0)
            found.append(Conductor(k, work.probe(k, at), poly, gap, work.loose(k, at)))
    return found


def _grown(item, legal_gap=True):
    """The closed area in which a separate shape is too close to this one."""
    region = pya.Region(item.polygon)
    if item.space and legal_gap:
        return region.minkowski_sum(_circle(item.space))
    return region.sized(1)  # Abutting conductors connect.


def _blocked(items, own, sweep, spacing, final, inside=None):
    """Positions whose swept shape shorts two nets or gets too close.

    A shape without a net takes the net it touches. A final shape must also
    keep its distance to the metal of its own net, unless they join.
    """
    result = pya.Region()
    hits = []
    for item in items:
        if inside is not None and item.polygon == inside:
            continue
        near = sweep(_grown(item, spacing))
        yield
        if own and item.nets and item.nets != own:
            result += near
            continue
        joined = sweep(pya.Region(item.polygon)) if final or not own else None
        if final and item.space and spacing:
            result += near - joined if item.nets or item.loose or not own else near
        if not own and item.nets and not near.is_empty():
            hits.append((item.nets, near, joined))
        yield
    # Which two of them can one shape reach at the same time?
    for i, (nets, near, joined) in enumerate(hits):
        for other, close, touch in hits[:i]:
            if nets != other and near.bbox().touches(close.bbox()):
                result += near & touch
                result += close & joined
                yield
    return result.merged()


def _zones(work, layer, window, spacing):
    """Fixed exclusions of the process, whatever the net."""
    zones = work.process.extra_obstacles(layer, window, 0)
    if spacing:
        for zone in work.process.mask_keepouts(layer, window, 0, work._index[layer]):
            zones += zone
    return zones.merged()


# Sweeps: all positions of the moving point whose shape overlaps a region.

def _corner_sweep(origin, window):
    """The shape is the box between origin and the moving point."""
    size = 2 * max(window.width(), window.height()) + 1
    far = pya.Box(origin, origin).enlarged(size)

    def sweep(region):
        result = pya.Region()
        for box, reach in ((pya.Box(origin, far.p2), pya.Box(0, 0, size, size)),
                           (pya.Box(far.left, origin.y, origin.x, far.top), pya.Box(-size, 0, 0, size)),
                           (pya.Box(far.p1, origin), pya.Box(-size, -size, 0, 0)),
                           (pya.Box(origin.x, far.bottom, far.right, origin.y), pya.Box(0, -size, size, 0))):
            part = region & pya.Region(box)
            if not part.is_empty():
                result += part.minkowski_sum(reach) & pya.Region(box)
        return result & pya.Region(window)
    return sweep


def _fan_sweep(origin, window):
    """The shape is the thin segment from origin to the moving point, in any direction."""
    size = 4 * (max(window.width(), window.height()) + 1)

    def sweep(region):
        result = region.dup()
        for edge in region.edges().each():
            quad = [edge.p1, edge.p2]
            for p in (edge.p2, edge.p1):
                v = p - origin
                length = max(1, hypot(v.x, v.y))
                quad.append(p + pya.Vector(round(v.x * size / length), round(v.y * size / length)))
            result.insert(pya.Polygon(quad))
        return (result & pya.Region(window)).merged()
    return sweep


def _bend_sweep(before, corner, window, half):
    """Orthogonal drawing. It turns at the last corner, then goes along the segment before it."""
    axis = 1 if before.y == corner.y else 0
    size = 2 * max(window.width(), window.height()) + 1
    level = corner.y if axis == 0 else corner.x
    turn = pya.Trans() if axis == 0 else pya.Trans(pya.Trans.M45)  # Work with a horizontal run.
    start = (turn * corner).x
    area = window.transformed(turn).enlarged(size)

    def sweep(region):
        region = region.transformed(turn)
        square = region.minkowski_sum(pya.Box(-half, -half, half, half)) if half else region
        # Open interior: running exactly along the border is legal.
        run = pya.Edges(pya.Edge(area.left, level, area.right, level)) & square.sized(-1)
        result = pya.Region()
        right = [min(e.x1, e.x2) for e in run.each() if max(e.x1, e.x2) > start]
        left = [max(e.x1, e.x2) for e in run.each() if min(e.x1, e.x2) < start]
        if right:
            result.insert(pya.Box(max(start, min(right) - 1), area.bottom, area.right, area.top))
        if left:
            result.insert(pya.Box(area.left, area.bottom, min(start, max(left) + 1), area.top))
        leg = region.minkowski_sum(pya.Edge(-half, 0, half, 0)) if half else region
        for box, reach in ((pya.Box(area.left, level, area.right, area.top), pya.Edge(0, 0, 0, size)),
                           (pya.Box(area.left, area.bottom, area.right, level), pya.Edge(0, 0, 0, -size))):
            part = leg & pya.Region(box)
            if not part.is_empty():
                result += part.minkowski_sum(reach)
        return result.transformed(turn.inverted()) & pya.Region(window)
    return sweep


def _origins(d, grid, half):
    """Every point that starts a stub in direction d covering the reference point."""
    length = hypot(*d)
    ux, uy = d[0] / length, d[1] / length
    side = pya.Vector(round(-uy * half), round(ux * half))
    back = pya.Vector(-d[0] * grid, -d[1] * grid)
    zero = pya.Point()
    return pya.Polygon([zero + side, zero - side, zero - side + back, zero + side + back])


# Areas

def _limits(items, own, lit, spacing, rule, around):
    """The conductors whose clearance forms a border of the lit area."""
    result = []
    edges = lit.edges()
    for item in items:
        if not item.nets or item.nets == own:
            continue
        zone = _grown(item, spacing)
        hits = edges.interacting(zone.sized(2)) if not lit.is_empty() else edges
        if hits.is_empty():
            continue
        yield
        at = min((p for p in item.polygon.each_point_hull()), key=lambda p: p.sq_distance(around))
        result.append((at.sq_distance(around), Limit(at, rule if item.space else "", item)))
    result.sort(key=lambda r: r[0])
    return [limit for _, limit in result[:6]]


def _spaces(work, layer, width=0):
    return work.clearance(layer, work.is_wide(layer, width)), work.clearance(layer, True)


def starting(ed, work, layer, mode, width, window):
    """Where a first point does not already fix a violation in every direction."""
    spacing = ed.stops_drawing
    grid, rule = work.grid, work.rules[layer]
    path = mode == "path"
    half = width // 2 if path else 0
    space, wide = _spaces(work, layer, width if path else 0)
    items = _near(work, layer, window.enlarged(half + grid), space, wide)
    close = []
    # Only a gap between two nets can hold a start that touches one of them.
    reach = 2 * half + wide + 2 * grid
    for item in items:
        box = item.polygon.bbox().enlarged(reach)
        if item.nets and any(o.nets and o.nets != item.nets and box.touches(o.polygon.bbox()) for o in items):
            close.append(item)
        yield
    # The clearance of a fixed zone can still be left. Its inside cannot.
    zones = work.process.forbidden(layer) & pya.Region(window.enlarged(half + grid))
    metal = pya.Region()
    for item in items:
        if item.layer == layer:
            metal.insert(item.polygon)
    everything = pya.Region(window.enlarged(2 * (half + grid)))
    narrow = spacing and path and width < rule.width
    blocked = None
    for d in (DIAGONAL if path else DIAGONAL[1::2]):
        bar = _origins(d, grid, half) if path else pya.Polygon(pya.Box(0, 0, -d[0] * grid, -d[1] * grid))

        def sweep(region):
            return region.minkowski_sum(bar) & pya.Region(window)
        here = yield from _blocked(close, frozenset(), sweep, spacing, False)
        if not zones.is_empty():
            here += sweep(zones)
        if narrow:
            here += sweep(everything - metal)
        blocked = here.merged() if blocked is None else blocked & here
        yield
        if blocked.is_empty():
            break
    lit = pya.Region(window) - blocked
    limits = []
    if not blocked.is_empty() and not narrow:
        limits = yield from _limits(close, frozenset(), blocked, spacing, _rule(work, layer), window.center())
    return Area(lit, limits)


def _rule(work, layer):
    name, space = work.process.partial_spacing(layer)
    return f"{name} >= {space * work.dbu:g} µm"


class Drawing:
    """Judge a hypothetical next point exactly like the click, except its replay."""

    def __init__(self, hooks, tool, points, path):
        self.hooks, self.tool, self.points, self.path = hooks, tool, points, path
        self.bend = None  # The axis of the first leg from the last fixed corner.

    def shape(self, q):
        if self.tool == "box":
            return pya.Box(self.points[0], q)
        path = self.path.dup() if self.path is not None else pya.Path([], 0)
        points = list(self.points)
        if self.bend is not None:
            last = points[-1]
            corner = pya.Point(last.x, q.y) if self.bend else pya.Point(q.x, last.y)
            if corner not in (last, q):
                points.append(corner)
        path.points = [*points, q]
        return path

    def fault(self, q):
        hooks = self.hooks
        if self.tool == "box":
            faults, _ = stock_preview._check(hooks.ed, hooks.work, hooks.layer, pya.Region(self.shape(q)))
            return next((f for f in faults if f.blocking or hooks.ed.stops_drawing and not f.later), None)
        return stock_click.fixed(hooks, self.tool, self.shape(q))


def _reach(drawing, d, step, count, guess):
    """The last legal step in direction d, and the fault behind it."""
    origin = drawing.points[-1]

    def fault(n):
        return drawing.fault(origin + pya.Vector(d[0], d[1]) * (n * step))

    guess = max(1, min(guess, count))
    yield
    last = fault(guess)
    low, high = (0, guess) if last else (guess, count + 1)
    stride = 1
    while high - low > 1:
        # The estimate is nearly always right. Look next to it first.
        if last and not low:
            n = max(1, high - stride)
        elif not last and high > count:
            n = min(count, low + stride)
        else:
            n = (low + high) // 2
        stride *= 4
        yield
        found = fault(n)
        if found:
            high, last = n, found
        else:
            low = n
    return low, last


def rays(drawing, directions, window, step, tolerance, sector):
    """A star of reaches, for a drawing with fixed directions."""
    hooks, origin = drawing.hooks, drawing.points[-1]
    work, layer = hooks.work, hooks.layer
    half = drawing.path.width // 2 if drawing.tool == "path" else 0
    body = pya.Region()
    if len(drawing.points) > 1:
        body.insert(pya.Path(drawing.points, max(2, 2 * half)))
    own = stock_click._nets(work, layer, body) if not body.is_empty() else work.probe(layer, origin)
    space, wide = _spaces(work, layer, 2 * half)
    spacing = hooks.ed.stops_drawing
    items = _near(work, layer, window, space, wide)
    lit, limits, contacts = pya.Region(), [], []
    size = window.width() + window.height()
    zones = [i for i in items if not own or i.nets and i.nets != own]
    for d in directions:
        length = hypot(*d)
        unit = pya.DVector(d[0] / length, d[1] / length)
        # Steps until the end leaves the window.
        room = min([(window.right - origin.x if d[0] > 0 else origin.x - window.left)] * bool(d[0])
                   + [(window.top - origin.y if d[1] > 0 else origin.y - window.bottom)] * bool(d[1]))
        count = max(1, room // step)
        side = pya.DVector(-unit.y, unit.x) * max(half, 1)
        end = origin + pya.Vector(d[0], d[1]) * (count * step)
        lane = pya.Region(pya.Polygon([pya.Point(*map(round, (p.x + s * side.x, p.y + s * side.y)))
                                       for p, s in ((origin, 1), (end, 1), (end, -1), (origin, -1))]))
        guess, first = count, None
        for item in zones:
            grown = lane & (_grown(item, spacing) if own else pya.Region(item.polygon))
            for p in grown.each():
                near = min((v.x - origin.x) * unit.x + (v.y - origin.y) * unit.y for v in p.each_point_hull())
                if own:
                    guess = min(guess, max(1, floor((near + 1) / (length * step))))
                elif item.nets:
                    first = min(first or (size, ""), (near, ", ".join(sorted(item.nets))))
            yield
        steps, fault = yield from _reach(drawing, d, step, count, guess)
        reach = steps * step * length
        if fault is not None:
            stop = origin + pya.Vector(d[0], d[1]) * (steps * step)
            limits.append(Limit(stop, "", None, fault))
        if first and first[0] < reach:
            at = pya.DPoint(origin.x, origin.y) + unit * max(0, first[0])
            across = pya.DVector(-unit.y, unit.x) * max(half, tolerance)
            contacts.append((pya.DEdge(at + across, at - across).to_itype(1), first[1]))
        if not steps:
            continue
        lit.insert(_beam(origin, d, reach, tolerance, sector))
    return Area(lit.merged(), limits, contacts)


def _beam(origin, d, reach, tolerance, sector):
    """The cursor positions that the tool projects onto this direction."""
    length = hypot(*d)
    x, y = d[0] / length, d[1] / length
    if sector:
        wide, near, at = reach * sector, 0, 0
    else:
        # As the projection of a nearly straight segment: a fifth of its length at most.
        near = wide = min(tolerance, reach / 5)
        at = min(reach, 5 * near)
    corners = [(0, 0), (at, -near), (reach, -wide), (reach, wide), (at, near)]
    return pya.Polygon([pya.Point(round(origin.x + a * x - b * y), round(origin.y + a * y + b * x)) for a, b in corners])


def _confirm(drawing, lit, window, step):
    """Withdraw the area if the click would refuse a point just inside its border."""
    origin = drawing.points[-1]
    inner = window.enlarged(-2 * step)
    found = {}
    # Two grid steps inside, against rounding of a circle to whole DBU.
    inside = lit.sized(-step)
    for poly in inside.each_merged():
        for p in poly.each_point_hull():
            q = pya.Point(round(p.x / step) * step, round(p.y / step) * step)
            if inner.contains(q) and poly.inside(q) and q.x != origin.x and q.y != origin.y:
                found[q.x, q.y] = q
    for q in sorted(found.values(), key=lambda q: (q.sq_distance(origin), q.x, q.y))[:SAMPLES]:
        yield
        fault = drawing.fault(q)
        if fault is not None:
            raise Unjudged(f"{fault.rule} ({q.x}, {q.y})")


def box(drawing, window, step):
    """The opposite corners of a legal box."""
    hooks, origin = drawing.hooks, drawing.points[0]
    work, layer, spacing = hooks.work, hooks.layer, hooks.ed.stops_drawing
    space, wide = _spaces(work, layer)
    items = _near(work, layer, window, space, wide)
    own = work.probe(layer, origin)
    inside = next((i.polygon for i in items if i.layer == layer and i.polygon.inside(origin)), None)
    sweep = _corner_sweep(origin, window)
    blocked = yield from _blocked(items, own, sweep, spacing, True, inside)
    zones = _zones(work, layer, window, spacing)
    if not zones.is_empty():
        blocked += sweep(zones)
    if spacing:
        for item in items:
            blocked += _neck(item, inside, origin, work.rules[layer].width) if item.space else pya.Region()
    here = pya.Region(window)
    if spacing:
        # The part outside the metal it starts on needs the minimum width.
        least = work.rules[layer].width - 1
        base = inside.bbox() if inside is not None else pya.Box(origin, origin)
        x, y = pya.Region(pya.Box(origin.x - least, window.bottom, origin.x + least, window.top)), \
            pya.Region(pya.Box(window.left, origin.y - least, window.right, origin.y + least))
        across = pya.Region(pya.Box(base.left, window.bottom, base.right, window.top))
        along = pya.Region(pya.Box(window.left, base.bottom, window.right, base.top))
        blocked += (x - along) + (y - across)
        if layer in work.tech.wide:
            least = work._u(work.tech.wide[layer][0])
            big = here - pya.Region(pya.Box(origin.x - least, window.bottom, origin.x + least, window.top)) \
                - pya.Region(pya.Box(window.left, origin.y - least, window.right, origin.y + least))
            more = yield from _blocked([i._replace(space=wide) if i.space else i for i in items],
                                       own, sweep, True, True, inside)
            blocked += more & big
        most = work.process.max_width(layer)
        if most:
            blocked += here - pya.Region(pya.Box(origin.x - most, window.bottom, origin.x + most, window.top)) \
                - pya.Region(pya.Box(window.left, origin.y - most, window.right, origin.y + most))
    lit = (here - blocked).merged()
    if not own and not lit.is_empty():
        joined = pya.Region()
        for item in items:
            if item.nets:
                joined += sweep(pya.Region(item.polygon))
                yield
        q = _loose(lit - joined, origin, step)
        fault = q and drawing.fault(q)
        if fault and fault.rule == "UNKNOWN":
            lit &= joined
    yield from _confirm(drawing, lit, window, step)
    limits = yield from _limits(items, own, lit, spacing, _rule(work, layer), origin)
    return Area(lit, limits)


def _neck(item, inside, origin, width):
    """Corners of the box that barely overlap a corner of other metal."""
    b = item.polygon.bbox()
    if item.polygon == inside or b.left <= origin.x <= b.right or b.bottom <= origin.y <= b.top:
        return pya.Region()
    corner = pya.Point(b.left if origin.x < b.left else b.right, b.bottom if origin.y < b.bottom else b.top)
    return pya.Region(_circle(width - 1).moved(corner.x, corner.y)) & pya.Region(b)


def _loose(region, origin, step):
    """A grid point well inside the region."""
    for poly in region.sized(-step).each_merged():
        for p in poly.each_point_hull():
            q = pya.Point(round(p.x / step) * step, round(p.y / step) * step)
            if poly.inside(q) and q.x != origin.x and q.y != origin.y:
                return q
    return None


def free(drawing, window, step, sweep, half):
    """The end of a segment that can go anywhere."""
    hooks = drawing.hooks
    work, layer, spacing = hooks.work, hooks.layer, hooks.ed.stops_drawing
    space, wide = _spaces(work, layer, 2 * half)
    items = _near(work, layer, window, space, wide)
    if len(drawing.points) > 1:
        own = frozenset(stock_click._nets(work, layer, pya.Region(pya.Path(drawing.points, max(2, 2 * half)))))
    else:
        own = work.probe(layer, drawing.points[-1])
    blocked = yield from _blocked(items, own, sweep, spacing, False)
    if drawing.tool == "path":
        zones = _zones(work, layer, window, spacing)
        if not zones.is_empty():
            blocked += sweep(zones)
    lit = pya.Region(window) - blocked
    yield from _confirm(drawing, lit, window, step)
    limits = yield from _limits(items, own, lit, spacing, _rule(work, layer), drawing.points[-1])
    return Area(lit, limits)


def around(drawing, window, half, count=720):
    """The end of a wide segment at any angle, where only a short can stop it."""
    hooks, origin = drawing.hooks, drawing.points[-1]
    work, layer = hooks.work, hooks.layer
    items = [i for i in _near(work, layer, window, 0, 0) if i.nets]
    body = pya.Region(pya.Path(drawing.points, 2 * half)) if len(drawing.points) > 1 else pya.Region()
    own = frozenset(stock_click._nets(work, layer, body)) or work.probe(layer, origin)
    edges = [(item.nets, e.x1 - origin.x, e.y1 - origin.y, e.x2 - origin.x, e.y2 - origin.y)
             for item in items if item.nets != own for e in _grown(item).edges().each()]
    size = window.width() + window.height()
    border = []
    for i in range(count):
        if not i % 16:
            yield
        ux, uy = cos(2 * pi * i / count), sin(2 * pi * i / count)
        hits = {}
        for nets, x1, y1, x2, y2 in edges:
            a, b = x1 * ux + y1 * uy, x2 * ux + y2 * uy
            if max(a, b) <= 0:
                continue
            s, t = y1 * ux - x1 * uy, y2 * ux - x2 * uy
            if min(s, t) >= half or max(s, t) <= -half:
                continue
            # The part of the edge inside the lane of the segment.
            near = min(a + (b - a) * min(1, max(0, (v - s) / (t - s))) if t != s else min(a, b)
                       for v in (max(min(s, t), -half), min(max(s, t), half)))
            hits[nets] = min(hits.get(nets, size), max(0, near))
        # A segment without a net can reach the first one.
        reach = sorted(hits.values())
        reach = reach[0 if own else 1] if len(reach) > (0 if own else 1) else size
        border.append(pya.Point(floor(origin.x + ux * reach), floor(origin.y + uy * reach)))
    lit = pya.Region(pya.Polygon(border)) & pya.Region(window)
    limits = yield from _limits(items, own, lit, False, "", origin)
    return Area(lit, limits)


def next_point(drawing, window, step, angle, tolerance):
    """The area for the point after ``drawing.points``."""
    tool, points = drawing.tool, drawing.points
    enforce = drawing.hooks.ed.stops_drawing
    if tool == "box":
        return (yield from box(drawing, window, step))
    half = drawing.path.width // 2 if tool == "path" else 0
    if angle == "ortho":
        if len(points) > 1:
            a, b = points[-2:]
            if (a.x == b.x) == (a.y == b.y):
                raise Unjudged("Mixed directions")
            drawing.bend = int(a.y == b.y)
            return (yield from free(drawing, window, step, _bend_sweep(a, b, window, half), half))
        return (yield from rays(drawing, ORTHO, window, step, 0, 1.0))
    if angle == "diagonal":
        return (yield from rays(drawing, DIAGONAL, window, step, 0, 0.41421356))
    if angle not in ("any", ""):
        raise Unjudged(angle)
    if tool == "path" and enforce:
        # Other directions violate the angle rule.
        return (yield from rays(drawing, DIAGONAL, window, step, tolerance, 0))
    if half:
        return (yield from around(drawing, window, half))
    return (yield from free(drawing, window, step, _fan_sweep(points[-1], window), 0))
