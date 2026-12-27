# SPDX-License-Identifier: GPL-3.0-or-later
"""Show on the drawing why the pointer snapped.

Marks, as thin as in a technical drawing:
- a dimension between two sides at the minimum spacing, with its value,
- the old and the new width beside a via for a moment, when another layer has changed the width,
- a circle where points coincide, with a dot inside for centers,
- a circle with a line at 45° where a drawing can turn beside a corner of metal, and that way as a thin dashed line,
- a line through two sides that are flush, or between two centers on one axis.
A wire can also stop short of the minimum spacing, with room for its next bend.
A short hatched line then shows the border that holds it. It never names a distance.

The circle and the line to the partner follow the idea of KiCad 10.0.8, DrawSnapNode in
common/preview_items/snap_indicator.cpp and ViewDraw in common/preview_items/construction_geom.cpp.
Display only: a mark never decides where something goes.

LOOK sets the appearance of all of them at once.
"""
import math
from typing import NamedTuple

from . import centerline, dimension, gap_snap, landmarks, native_snap, partial_snap, ratsnest, round_corner, shared_snap
from .path_keepout import _foot
from .tech import pya


class Look(NamedTuple):
    """Sizes in pixels at every zoom, for a screen of scale 1. Retina has twice as many."""
    line: int       # Color of lines and values,
    paper: int      # and on a light canvas.
    circle: int     # Color of circles. On a light canvas they have the color of the lines.
    opacity: float
    width: float
    radius: float   # Of a circle.
    head: float     # Length of an arrow head.
    text: float     # Height of the value.
    dash: float     # Length of the dashes and of the gaps between them.
    halo: float     # Opacity of the rim in the color of the canvas that sets a mark apart from metal.


LOOK = Look(0xFFE14D, 0x6B4300, 0xFFFFFF, 1.0, 2.0, 6, 9, 15, 4, .85)

ROOM = 1.5  # A gap narrower than this many heights of the value shows none, it would hide the drawing.
_NEAR = 40  # Pixels of a long side of metal that a line shows around the end of a wire.
_BEYOND = 10    # Pixels that a line goes on behind the sides it joins.
_EDGES = 40     # A shape with more is read around the pointer only.


class _Pen:
    """Paints in pixels of the screen, first the rim of everything, then the marks."""

    def __init__(self, painter, view, ratio, height):
        self.painter, self.ratio, self.height = painter, ratio, height
        self.trans, self.look = view.viewport_trans(), LOOK
        self.light = dimension.light(view)
        self.width = max(1, math.floor(self.look.width * ratio + .5))
        self.area = pya.DBox(0, 0, view.viewport_width(), height).enlarged(4000, 4000)
        self.rim = False
        self.shift = 0  # From the lower left corner of a pixel to the middle of a line.
        self.taken = []  # Places of values, so that two never cover each other.

    def at(self, p):
        p = self.trans * p
        return pya.DPoint(round(p.x), round(p.y))

    def color(self, circle=False):
        look = self.look
        value = (0xFFFFFF if self.light else 0) if self.rim else (
            look.paper if self.light else look.circle if circle else look.line)
        opacity = look.halo if self.rim else look.opacity
        return pya.QColor(value >> 16 & 255, value >> 8 & 255, value & 255, round(255 * opacity))

    def pen(self, circle=False, thin=False):
        pen = pya.QPen(self.color(circle))
        width = min(self.width, max(1, round(self.ratio))) if thin else self.width
        # An odd number of pixels has a pixel in the middle, the one that KLayout paints too.
        # The rim adds the same on both sides.
        self.shift = width % 2 / 2
        pen.setWidthF(width + (2 * max(1, round(self.ratio / 2)) if self.rim else 0))
        pen.setCosmetic(True)
        pen.setCapStyle(pya.Qt.FlatCap)
        self.painter.setPen(pen)
        self.painter.setBrush(pya.QBrush())

    def screen(self):
        return pya.DBox(0, 0, self.area.right - 4000, self.height)

    def point(self, p):
        return pya.QPointF(p.x, self.height - p.y)

    def line(self, a, b):
        """Straight lines cover whole pixels, also at their ends. Partly covered ones would look pale."""
        edge = pya.DEdge(a, b).clipped(self.area)
        if edge is None:
            return
        a, b, shift = edge.p1, edge.p2, self.shift
        if abs(a.x - b.x) < 1e-6:
            a, b = (pya.DPoint(round(a.x) + shift, round(p.y)) for p in (a, b))
        elif abs(a.y - b.y) < 1e-6:
            a, b = (pya.DPoint(round(p.x), round(a.y) + shift) for p in (a, b))
        else:
            a, b = (p + pya.DVector(shift, shift) for p in (a, b))
        self.painter.drawLine(self.point(a), self.point(b))

    def fill(self, points, across):
        """An area on both sides of the last line, which goes across this direction."""
        points = [p + across * self.shift for p in points]
        self.painter.setPen(pya.Qt.NoPen)
        self.painter.setBrush(pya.QBrush(self.color()))
        self.painter.drawPolygon(pya.QPolygonF([self.point(p) for p in points]))

    def draw(self, marks):
        for self.rim in (True, False):
            self.taken = []
            for mark in sorted(marks, key=lambda m: m.order):
                mark.draw(self)

    def circle(self, p, dot, way=None):
        self.pen(True)
        p += pya.DVector(self.shift, self.shift)
        r = self.look.radius * self.ratio
        if self.rim:
            self.painter.setBrush(pya.QBrush(self.color()))  # White cuts and wires below would hide a thin circle.
        self.painter.drawEllipse(self.point(p), r, r)
        if way:
            way = way * (r / way.length())
            self.painter.drawLine(self.point(p - way), self.point(p + way))
        if dot and not self.rim:
            self.painter.setPen(pya.Qt.NoPen)
            self.painter.setBrush(pya.QBrush(self.color(True)))
            r = max(1, r / 3)
            self.painter.drawEllipse(self.point(p), r, r)


class _Sheet(ratsnest._Sheet):
    """The marks of one view. The open connections lie below."""

    def __init__(self, view, parent):
        super().__init__(view, parent)
        for sheet in ratsnest._sheets:
            if not sheet._destroyed() and sheet.view == view:
                sheet.lower()

    def _paint(self):
        view = self.view
        if view._destroyed() or not self.lines or not self.width:
            return
        ratio = view.viewport_width() / self.width
        painter = pya.QPainter(self.asQPaintDevice())
        try:
            painter.scale(1 / ratio, 1 / ratio)
            painter.setRenderHint(pya.QPainter.Antialiasing, True)
            _Pen(painter, view, ratio, round(self.height * ratio)).draw(self.lines)
        finally:
            painter.end()


_sheets = []


def _sheet(view):
    return ratsnest.sheet_of(view, _Sheet, _sheets)


class _Mark:
    """Lives in a marker list like a pya.Marker. The view is always the one under the pointer."""
    line_style = 0
    order = 1  # Those with a lower one take their place first.
    color = property(lambda self: LOOK.line)
    line_width = property(lambda self: LOOK.width)

    def __init__(self, view):
        self.view, self.alive, self.sheet = view, True, _sheet(view)
        if self.sheet is not None:
            self.sheet.lines.append(self)
            self.sheet.update()

    def _destroyed(self):
        return not self.alive

    def _destroy(self):
        if self.alive:
            self.alive = False
            if self.sheet is not None and not self.sheet._destroyed():
                self.sheet.lines.remove(self)
                self.sheet.update()


class Gap(_Mark):
    """A dimension along x or y from ``a`` to ``b``, in microns of the view."""

    def __init__(self, view, a, b, value):
        self.a, self.b, self.value = a, b, value
        super().__init__(view)

    def draw(self, pen):
        a, b = pen.at(self.a), pen.at(self.b)
        length = a.distance(b)
        if length < 1:
            return
        along = (b - a) * (1 / length)
        across = pya.DVector(-along.y, along.x)
        if across.x < 0 or across.y < 0:
            across = -across  # Up or right.
        if _arrows(pen, a, b, along, across) and length >= ROOM * pen.look.text * pen.ratio:
            self._value(pen, a + (b - a) * .5, along, across, .7 * pen.look.head * pen.ratio)

    def _value(self, pen, middle, along, across, bar):
        boxes = [_beside(pen, self.value, middle, across * sign, bar) for sign in (1, -1)]
        screen = pen.screen()
        box = next((b for b in boxes if b.inside(screen) and not any(b.touches(t) for t in pen.taken)), boxes[0])
        _write(pen, box, self.value)


def _arrows(pen, a, b, along, across):
    """The lines of a dimension between two pixels. False where there is no room for arrows."""
    length, ratio = a.distance(b), pen.ratio
    head = pen.look.head * ratio
    if length < 3 * head:
        # Beside the gap they would only cover the drawing.
        if length >= 4 * ratio:
            pen.pen(thin=True)
            pen.line(a, b)
            for p in (a, b):
                pen.line(p - across * (.5 * head), p + across * (.5 * head))
        return False
    pen.pen()
    # Short bars on both sides, as at the ends of a dimension.
    bar = across * (.7 * head)
    for p in (a, b):
        pen.line(p - bar, p + bar)
    # The tips stay sharp.
    pen.line(a + along * (head / 2), b - along * (head / 2))
    for tip, way in ((a, along), (b, -along)):
        base = tip + way * head
        pen.fill([tip, base + across * (head / 3), base - across * (head / 3)], across)
    return True


_WIDE = {".": .3, " ": .3, "→": 1, "m": .85}  # Digits are about as wide as half of their height.


def _beside(pen, text, p, way, space):
    """The place of a text on this side of a pixel."""
    size = pen.look.text * pen.ratio
    width, height = size * sum(_WIDE.get(c, .58) for c in text), .75 * size
    p = p + way * (abs(way.x) * width / 2 + abs(way.y) * height / 2 + space + 3 * pen.ratio)
    return pya.DBox(p.x - width / 2, p.y - height / 2, p.x + width / 2, p.y + height / 2)


def _write(pen, box, text):
    pen.taken.append(box)
    font = pya.QFont("Helvetica")
    font.setPixelSize(round(pen.look.text * pen.ratio))
    pen.painter.setFont(font)
    at = pya.DPoint(round(box.left), round(box.bottom))
    offsets = [(0, 0)]
    if pen.rim:
        r = max(1, round(pen.ratio))
        offsets = [(x, y) for x in (-r, 0, r) for y in (-r, 0, r) if x or y]
    pen.painter.setPen(pya.QPen(pen.color()))
    for x, y in offsets:
        pen.painter.drawText(pen.point(at + pya.DVector(x, y)), text)


class Width(_Mark):
    """The change of the width of a wire, beside the place where it changed. It never follows the pointer.

    ``at`` is the via, ``reach`` half the size of what lies there, and ``wire`` the wire that ends there, in microns.
    The corner is chosen once: clear of that wire and of every straight way on, rather behind than ahead.
    """
    order = 0

    def __init__(self, view, at, reach, wire, value):
        self.at, self.reach, self.wire, self.value = at, reach, wire, value
        self.corner = None
        super().__init__(view)

    def _box(self, pen, corner):
        side = _beside(pen, self.value, pen.at(self.at), pya.DVector(0, 0), 0)
        away = self.reach * pen.trans.mag + pen.look.head * pen.ratio
        return side.moved(corner[0] * (away + side.width() / 2), corner[1] * (away + side.height() / 2))

    def _choose(self, pen):
        points = list(self.wire.each_point()) if self.wire else []
        way = next((points[-1] - p for p in reversed(points) if p != points[-1]), pya.DVector())
        metal = pya.Region((pen.trans * self.wire).polygon().to_itype(1)) if points else pya.Region()

        def cost(corner):
            box = self._box(pen, corner)
            covers = not (metal & pya.Region(box.to_itype(1))).is_empty()
            return not box.inside(pen.screen()), covers, way.x * corner[0] + way.y * corner[1] > 0
        # Above comes first. The arrow of the pointer hides what is below to the right.
        return min(((1, 1), (-1, 1), (-1, -1), (1, -1)), key=cost)

    def draw(self, pen):
        self.corner = self.corner or self._choose(pen)
        box, screen = self._box(pen, self.corner), pen.screen()
        if screen.contains(pen.at(self.at)):  # Readable beside a via at the border, too.
            box = box.moved(max(0, screen.left - box.left) - max(0, box.right - screen.right),
                            max(0, screen.bottom - box.bottom) - max(0, box.top - screen.top))
        _write(pen, box, self.value)


class Node(_Mark):
    """Points that coincide. ``way`` is the direction at 45° in which a drawing can turn there."""

    def __init__(self, view, at, center=False, way=None):
        self.at, self.center, self.way = at, center, way
        super().__init__(view)

    def draw(self, pen):
        pen.circle(pen.at(self.at), self.center, self.way)


class Way(_Mark):
    """The way at 45° that a drawing can take from a circle: a thin dashed line, with a gap where a value is."""
    order = 2

    def __init__(self, view, edge):
        self.edge = edge
        super().__init__(view)

    def draw(self, pen):
        a, b = pen.at(self.edge.p1), pen.at(self.edge.p2)
        length, dash = a.distance(b), pen.look.dash * pen.ratio
        if not length:
            return
        along, screen = (b - a) * (1 / length), pen.screen()
        pen.pen(thin=True)
        start = (pen.look.radius + pen.look.width) * pen.ratio  # Outside of the circle.
        # Zoomed in far, only the dashes on the screen count.
        shown = pya.DEdge(a, b).clipped(screen)
        if shown is None:
            return
        first, last = sorted((p - a).sprod(along) for p in (shown.p1, shown.p2))
        start += max(0, math.floor((first - start) / (2 * dash))) * 2 * dash
        while start < last:
            p, q = a + along * start, a + along * min(start + dash, length)
            if not any(pya.DBox(p, q).enlarged(2 * pen.ratio).touches(box) for box in pen.taken):
                pen.line(p, q)
            start += 2 * dash


class Through(_Mark):
    """A thin line through two flush sides, or to the partner on one axis."""

    def __init__(self, view, edge, beyond=True):
        self.edge, self.beyond = edge, beyond
        super().__init__(view)

    def draw(self, pen):
        a, b = pen.at(self.edge.p1), pen.at(self.edge.p2)
        length = a.distance(b)
        if not length:
            return
        more = (b - a) * ((_BEYOND if self.beyond else 0) * pen.ratio / length)
        pen.pen()
        pen.line(a - more, b + more)


class Stop(_Mark):
    """The border that holds the end of a wire, hatched on the side where it cannot go."""

    def __init__(self, view, at, inward, width):
        self.at, self.inward, self.reach = at, inward, width / 2
        super().__init__(view)

    def draw(self, pen):
        at, head = pen.at(self.at), pen.look.head * pen.ratio
        # Seen from far away the border is only a short line.
        reach = self.reach * pen.trans.mag + _BEYOND * pen.ratio
        way = pya.DVector(-self.inward.y, self.inward.x)
        pen.pen()
        pen.line(at - way * reach, at + way * reach)
        pen.pen(thin=True)
        count = math.floor(reach / head)
        for k in range(-count, count + 1):
            p = at + way * (k * head)
            pen.line(p, p + (self.inward + way) * (.6 * head))


# What to show


def _wire_sides(ed, layer, width, p, way, pulled):
    """Lines through the sides of a wire that lie on sides of the metal at its end p. ``way`` is its axis or None.

    Along its axis the end itself has no side. It counts where it has ``pulled``, as it does for the next part.
    """
    metal = next((s.polygon for s in ed.base._index[layer].each_touching(pya.Box(p, p)) if s.polygon.inside(p)), None)
    if metal is None:
        return []
    near, found = round(_NEAR * landmarks.pixel_size(ed) / ed.dbu), {}
    for axis, sign, at, low, high in _sides(_near_edges(metal, pya.Box(p, p).enlarged(width + near))):
        here, across = (p.y, p.x) if axis else (p.x, p.y)
        if (axis != way or axis in pulled) and at == here + sign * (width // 2) and low <= across <= high:
            found.setdefault(axis, []).append((at, max(low, across - near), min(high, across + near)))
    # Both sides at once mean the center of a wire as wide as this one.
    return [pya.Edge(_on(axis, at, low), _on(axis, at, high)) for axis, sides in found.items() if len(sides) == 1
            for at, low, high in sides]


def _on(axis, at, across):
    return pya.Point(across, at) if axis else pya.Point(at, across)


def partner(ed, markers, item, own=None, wire=None):
    """The marks of one landmarks.Candidate. ``own`` is the box of what moves.

    ``wire`` is the layer, width and direction (0, 1 or None) of a Path that ends or starts there.
    """
    unit, seen = ed.dbu, {}

    def node(p, center):
        seen[p.x, p.y] = seen.get((p.x, p.y), False) or center

    for guide in item.guides:
        if guide.rule:
            if own is not None and guide.layer not in ed.base.tech.routing:  # The others are in gaps.
                markers.append(Gap(ed.view, *_held(ed, guide, own)))
            continue
        axis = "XY".index(guide.axis)
        here = guide.end(item.point)
        low, high = ((own.bottom, own.top) if axis else (own.left, own.right)) if own else (None, None)
        flush = guide.at in (low, high) and low != high
        middle = own and own.center()
        if own and not flush and guide.at == (middle.y if axis else middle.x):
            here = middle  # Its own center lies on the line, wherever the other axis has met something.
        span = [here.x if axis else here.y]
        if flush:
            span += [own.left, own.right] if axis else [own.bottom, own.top]
        else:
            node(here, True)
        span.append(guide.point.x if axis else guide.point.y)
        box = guide.box
        if guide.kind in ("Edge", "Corner"):
            if guide.at in ((box.bottom, box.top) if axis else (box.left, box.right)):
                span += [box.left, box.right] if axis else [box.bottom, box.top]
        else:
            node(guide.point, guide.kind in ("Center", "Pin"))
        if min(span) != max(span):
            edge = pya.Edge(_on(axis, guide.at, min(span)), _on(axis, guide.at, max(span)))
            markers.append(Through(ed.view, edge.to_dtype(unit), flush or guide.kind == "Edge"))
    flush = False
    lies = item.edge and (0 if item.edge.x1 == item.edge.x2 else 1 if item.edge.y1 == item.edge.y2 else None)
    if item.edge is not None and (not item.guides or own is not None and lies is not None
                                  and all("XY".index(g.axis) != lies for g in item.guides)):
        e, flush = item.edge, own is not None and item.kind == "Edge" and (item.edge.x1 == item.edge.x2 or item.edge.y1 == item.edge.y2)
        if flush:
            axis = int(e.y1 == e.y2)
            span = (e.x1, e.x2, own.left, own.right) if axis else (e.y1, e.y2, own.bottom, own.top)
            e = pya.Edge(_on(axis, e.y1 if axis else e.x1, min(span)), _on(axis, e.y1 if axis else e.x1, max(span)))
        markers.append(Through(ed.view, e.to_dtype(unit), flush))
    joined = item.kind.startswith(gap_snap.label(True))
    name, _, last = item.kind.rpartition(" ")
    what = name if last in ed.base.tech.layers else item.kind  # Some name their layer.
    flat = wire and (joined or what == centerline.FLUSH)
    lines = _wire_sides(ed, *wire[:2], item.point, wire[2], [axis for axis, _ in item.sites]) if flat else ()
    for e in lines:
        markers.append(Through(ed.view, e.to_dtype(unit)))
    kind = "Corner" if joined else item.kind.partition(" ")[0]  # A joined end counts too.
    if lines:
        pass
    elif what in ("Center", "Pin", "Center line", "End center", centerline.FLUSH):  # Across the wire it is the center.
        node(item.point, True)
    elif kind in ("Corner", "Midpoint", "Intersection", "Ruler", "Edge") and not flush and not (item.guides and kind == "Edge" and own):
        node(item.point, False)
    for (x, y), center in seen.items():
        markers.append(Node(ed.view, pya.Point(x, y).to_dtype(unit), center))


def _held(ed, guide, own):
    """The dimension of a side that rests at a rule: both ends and the text."""
    axis = "XY".index(guide.axis)
    place = guide.point.y if axis else guide.point.x
    mine, theirs = (((b.left, b.right) if axis else (b.bottom, b.top)) for b in (own, guide.box))
    if guide.box.width() == guide.box.height() == 0:  # The width of the shape itself.
        first = last = sum(mine) // 2
    elif mine[1] < theirs[0] or theirs[1] < mine[0]:
        first, last = (mine[1], theirs[0]) if mine[1] < theirs[0] else (mine[0], theirs[1])
        if mine[0] == mine[1]:
            first = last  # Only one corner is known.
    else:
        first = last = (max(mine[0], theirs[0]) + min(mine[1], theirs[1])) // 2
    a, b = _on(axis, guide.at, first), _on(axis, place, last)
    return a.to_dtype(ed.dbu), b.to_dtype(ed.dbu), _named(ed, (guide.layer, guide.source), a.distance(b))


def _sides(edges):
    """(axis, outward sign, position, low, high) of the straight ones. The material is on their right."""
    for e in edges:
        if e.x1 == e.x2 and e.y1 != e.y2:
            yield 0, -1 if e.y2 > e.y1 else 1, e.x1, min(e.y1, e.y2), max(e.y1, e.y2)
        elif e.y1 == e.y2 and e.x1 != e.x2:
            yield 1, 1 if e.x2 > e.x1 else -1, e.y1, min(e.x1, e.x2), max(e.x1, e.x2)


def _near_edges(polygon, box):
    """The edges of a polygon around a box. A supply net can have thousands."""
    if polygon.num_points() <= _EDGES:
        return polygon.each_edge()
    # The box is far larger than any spacing, so its own border never counts.
    return (pya.Region(polygon) & pya.Region(box)).edges().each()


class Around(NamedTuple):
    """The metal that stays and its rules."""
    polygons: object    # (layer, box) -> polygons that touch it
    spaces: object      # layer -> (other layer, spacing)
    wide: dict          # Layer -> spacing of wide metal
    is_wide: object     # (layer, polygon) -> bool
    steps: tuple
    pads: object        # (layer, box) -> (polygon, a clearance larger than the spacing)

    def covers(self, layer, point):
        return any(p.inside(point) for p in self.polygons(layer, pya.Box(point, point)))


def around(base, steps, polygons=None):
    def near(layer, box):
        return [s.polygon for s in base._raw[layer].each_touching(box)]

    def is_wide(layer, polygon):
        limit = base.tech.wide[layer][0] / base.dbu
        box = polygon.bbox()
        return min(box.width(), box.height()) > limit and not base.process.wide_region(layer, pya.Region(polygon)).is_empty()

    def pads(layer, box):
        return [(p.sized(growth), clearance) for p, growth, clearance in base.process.wide_clearances(layer, box)]

    return Around(polygons or near, base.process.spacings,
                  {k: base.clearance(k, True) for k in base.tech.wide}, is_wide, steps, pads)


def gaps(mine, around):
    """At most one (point, point, distance, their layers) per axis that keeps exactly its minimum spacing.

    ``mine`` holds (layer, edges, is wide) of the sides that follow the pointer. The distance may
    exceed the rule by less than one step, where the grid allows nothing closer.
    """
    return _best(_facing(mine, around), around.covers)


def _nearest(mine, around):
    """The two closest points that keep exactly the minimum spacing, for the places where no sides face each other,
    such as a corner. As gaps() with at most one pair."""
    best, step = None, max(around.steps)
    for layer, edges, broad in mine:
        if len(edges) > _EDGES:
            continue
        box, sides = pya.Box(), [(e, e.bbox()) for e in edges]
        for _, extent in sides:
            box += extent
        for other, space in around.spaces(layer) if edges else ():
            more = max(space, around.wide.get(layer, 0)) if other == layer else space
            for polygon in around.polygons(other, box.enlarged(more + step)):
                need = more if more > space and (broad or around.is_wide(layer, polygon)) else space
                found, close = None, box.enlarged(need + step)
                for b in _near_edges(polygon, box.enlarged(4 * more)):
                    if not b.bbox().touches(close):
                        continue  # Too far to count, as most edges of a large net.
                    beside = b.bbox().enlarged(need + step)
                    for a, extent in sides:
                        if not beside.touches(extent):
                            continue
                        for edge, points in ((b, (a.p1, a.p2)), (a, (b.p1, b.p2))):
                            for p in points:
                                x, y = _foot(edge, p)
                                far = math.hypot(x - p.x, y - p.y)
                                if found is None or far < found[0]:
                                    q = pya.Point(round(x), round(y))
                                    found = far, *((p, q) if edge is b else (q, p)), (layer, other)
                if found and need - 1 < found[0] < need + step and (best is None or found[0] < best[0]):
                    middle = found[1] + (found[2] - found[1]) * .5
                    if not around.covers(layer, middle):
                        best = found
    return [(*best[1:3], best[0], best[3])] if best else []


def _facing(mine, around):
    for layer, edges, broad in mine:
        sides = list(_sides(edges))
        for other, space in around.spaces(layer) if sides else ():
            more = max(space, around.wide.get(layer, 0)) if other == layer else space
            for axis, sign, at, low, high in sides:
                step = around.steps[axis]
                area = pya.Box(_on(axis, at, low), _on(axis, at + sign * (more + step), high))
                for polygon in around.polygons(other, area):
                    need = more if more > space and (broad or around.is_wide(layer, polygon)) else space
                    for a, s, place, start, end in _sides(_near_edges(polygon, area.enlarged(4 * more))):
                        gap = (place - at) * sign
                        if a == axis and s == -sign and need <= gap < need + step:
                            yield layer, other, axis, at, place, max(low, start), min(high, end)
        bounds = pya.Box()
        for e in edges:
            bounds += e.bbox()
        for polygon, need in around.pads(layer, bounds) if sides else ():
            for a, s, place, start, end in _sides(polygon.each_edge()):
                for axis, sign, at, low, high in sides:
                    if a == axis and s == -sign and need <= (place - at) * sign < need + around.steps[axis]:
                        yield layer, "", axis, at, place, max(low, start), min(high, end)


def _best(facing, covers, beside=None):
    """The pair of sides to show per axis: the same layer, metal and the longest overlap first.

    The dimension is in the middle of the overlap, or as close as possible to the point ``beside``.
    """
    best = {}
    for layer, other, axis, at, place, first, last in facing:
        if first >= last:
            continue
        rank = other != layer, layer not in ("M1", "M2"), first - last, place, first
        across = (first + last) // 2 if beside is None else min(max(beside.x if axis else beside.y, first), last)
        if (axis not in best or rank < best[axis][0]) and not covers(layer, _on(axis, (at + place) // 2, across)):
            best[axis] = rank, _on(axis, at, across), _on(axis, place, across), abs(place - at), (layer, other or layer)
    return [found[1:] for _, found in sorted(best.items())]


def _with_bars(near, bars, steps):
    """The metal around a wire together with the masks that it cannot cover, see path_keepout.Area."""
    bars = [bar for bar in bars if bar[2] >= steps[0]]
    masks = {mask for mask, *_ in bars}

    def polygons(layer, box):
        if layer not in masks:
            return near.polygons(layer, box)
        return [p for mask, found, _ in bars if mask == layer for p in found if p.bbox().touches(box)]

    return near._replace(polygons=polygons, spaces=lambda layer: (
        *near.spaces(layer), *((mask, gap) for mask, _, gap in bars))) if bars else near


def _touching(ed, markers, edges, bars, steps, half, taken):
    """Lines along the sides where a wire touches a mask that it cannot cover. A distance of zero has no dimension.

    ``taken`` are the axes that have one. At most one line per axis, on a side of the wire if one lies there.
    """
    found, step, box = {}, max(steps), pya.Box()
    for e in edges:
        box += e.bbox()
    box = box.enlarged(step)
    for polygon in (p for _, polygons, gap in bars if gap < steps[0] for p in polygons if p.bbox().touches(box)):
        for axis, sign, place, start, end in _sides(polygon.each_edge()):
            for e in edges if axis not in taken else ():
                flush = e.y1 == e.y2 if axis else e.x1 == e.x2
                for p in (e.p1, e.p2):
                    at, across = (p.y, p.x) if axis else (p.x, p.y)
                    low, high = sorted((e.x1, e.x2) if axis else (e.y1, e.y2)) if flush else (across - half, across + half)
                    if (0 <= (at - place) * sign <= step and (low <= end and start <= high if flush else start <= across <= end)
                            and (axis not in found or flush and not found[axis][0])):
                        found[axis] = flush, at, low, high
    for axis, (_, at, low, high) in found.items():
        markers.append(Through(ed.view, pya.Edge(_on(axis, at, low), _on(axis, at, high)).to_dtype(ed.dbu)))
    return set(found)


def _paint_gaps(ed, markers, found):
    for p, q, gap, layers in found:
        text = _named(ed, layers, gap, 2 if p.x != q.x and p.y != q.y else 3)
        markers.append(Gap(ed.view, p.to_dtype(ed.dbu), q.to_dtype(ed.dbu), text))
    return bool(found)


def _stop(ed, markers, zone, a, b, width):
    """What holds the end b of a wire from a, if it is the border of the area that no wire can enter."""
    while zone and zone.hits(b):
        zone = getattr(zone, "area", None)  # The gap around metal of its own net does not hold the wire.
    if zone is None:
        return False
    way, best = b - a, None
    for s in zone.borders.each_touching(pya.Box(b, b).enlarged(zone.grid)):
        e = s.edge
        d = e.d()
        inward = pya.DVector(d.y, -d.x) * (1 / d.length())  # KLayout keeps the material on the right.
        far = abs((b - e.p1).x * inward.x + (b - e.p1).y * inward.y)
        ahead = (way.x * inward.x + way.y * inward.y) / way.length()
        if far < zone.grid and ahead > .3 and (best is None or -ahead < best[0]):
            best = -ahead, inward
    if best:
        markers.append(Stop(ed.view, b.to_dtype(ed.dbu), best[1], width * ed.dbu))
    return bool(best)


def _corner(ed, markers, area, a, b, width, half):
    """The circle where a drawing turns in front of or behind a corner of metal, and the distance of its side at 45°.

    In front of the corner it shows the way on as well.
    """
    turn, on, node = round_corner.shown(area, a, b, width, half)
    way, end = on or (None, None)
    if on or node:
        markers.append(Node(ed.view, b.to_dtype(ed.dbu), way=way and pya.DVector(way.x, way.y)))
    if end:
        markers.append(Way(ed.view, pya.Edge(b, end).to_dtype(ed.dbu)))
    if turn is None:
        return False
    at, far = turn.corner.at.to_dtype(ed.dbu), (turn.line - half) / 2 * ed.dbu
    side = pya.DVector(turn.corner.x * far, turn.corner.y * far)
    markers.append(Gap(ed.view, at, at + side, dimension.number(round(side.length(), 2))))
    return True


def drawn(ed, base, markers, layer, shape, pointer, steps, zone=None, slant=None, path=None, pads=None):
    """The distances of a Path, Box or Polygon in work, on the sides that follow the pointer.

    ``zone`` holds the places where the end of the Path cannot be. ``slant`` is (area, start and end of the last
    part, width, half) of a drawing that can pass a corner at 45°, see round_corner. ``path`` is what a shape was
    made from that has replaced a wire with a part at 45°. ``pads`` are the {layer: region} of a via at its end.
    """
    if layer not in base.tech.routing:
        return
    if pads and _paint_gaps(ed, markers, _via(base, pads, steps)):
        return  # The via is wider than the wire and has more rules, so it stops first.
    if slant and _corner(ed, markers, *slant):
        return  # Its distance is the only one.
    path = shape.path if shape.is_path() else path
    if path:
        points = list(path.each_point())
        while len(points) > 1 and points[-1] == points[-2]:
            points.pop()
        if len(points) < 2:
            return
        leg = path.dup()
        leg.points = points[-2:]
        a, b = points[-2:]
        if slant and slant[-1] and a.x != b.x and a.y != b.y:
            leg.width = round(slant[-1] * math.sqrt(2))  # As it is drawn, see round_corner.half.
        edges = list(leg.polygon().each_edge())
        way = b - a
        if len(points) < 3:
            # The first click has fixed the line. Only its end moves.
            edges = [e for e in edges if e.d().sprod(way) == 0 and (e.p1 - a).sprod(way) > 0]
        else:
            edges = [e for e in edges if e.d().sprod(way) or (e.p1 - a).sprod(way) > 0]
        # At 45° its box says nothing about its width.
        width = leg.width if way.x and way.y else min(leg.polygon().bbox().width(), leg.polygon().bbox().height())
    else:
        polygon, at = shape.polygon, pointer.to_itype(ed.dbu)
        corner = min(polygon.each_point_hull(), key=lambda p: p.sq_distance(at), default=None)
        edges = [e for e in polygon.each_edge() if corner in (e.p1, e.p2)]
        width = min(polygon.bbox().width(), polygon.bbox().height())
    wide = layer in base.tech.wide and width * base.dbu > base.tech.wide[layer][0] and (
        path or shape.is_box() or not base.process.wide_region(layer, pya.Region(polygon)).is_empty())
    mine, near = [(layer, edges, wide)], around(base, steps)
    wire = getattr(zone, "wire", None)
    if wire:  # Its earlier parts keep the same distance.
        metal = near.polygons
        near = near._replace(polygons=lambda k, box: metal(k, box) + (wire.near(box) if k == layer else []))
    bars = zone.bars if path and zone else ()
    near = _with_bars(near, bars, steps)
    found = gaps(mine, near)
    if not found:
        # A straight wire meets a corner only with its end. Its sides have been there before.
        ends = [e for e in edges if e.d().sprod(way) == 0] if path and not (way.x and way.y) else edges
        found = _nearest([(layer, ends, wide)], near)
    if path and len(points) > 2 and (not way.x or not way.y) and not any(p.y != q.y if way.x else p.x != q.x for p, q, *_ in found):
        # The border leaves room for a bend, so it already holds the wire half a width before the metal begins.
        half = pya.Vector(path.width // 2, path.width // 2)
        room = [e for e in pya.Polygon(pya.Box(b - half, b + half)).each_edge() if not e.d().vprod(way)]
        found += _best(_facing([(layer, room, wide)], near), near.covers, b)
    if not path:
        found += _narrow_corner(base, markers, layer, polygon, corner, native_snap.aligned(at, steps), steps, found)
    _paint_gaps(ed, markers, found)
    held = {axis for p, q, *_ in found for axis, off in enumerate((p.x - q.x, p.y - q.y)) if off}
    if bars:
        held |= _touching(ed, markers, edges, bars, steps, path.width // 2, held)
    if path and not (way.x and 0 in held or way.y and 1 in held):
        if not _stop(ed, markers, zone, a, b, path.width) and not held:
            # Only a corner of the metal is ahead, and no side faces the end.
            _paint_gaps(ed, markers, [item for item in _nearest(mine, near) if (item[1] - item[0]).sprod(way) > 0])


def _narrow_corner(base, markers, layer, polygon, corner, pointer, steps, found):
    """The width that has moved the corner of a Box or Polygon away from the pointer: of itself, or of a neck to other metal."""
    if corner is None:
        return []
    taken = [m.edge.d() for m in markers if type(m) is Through and not m._destroyed()]
    free = [axis for axis, off in enumerate((corner.x - pointer.x, corner.y - pointer.y))
            if off and not any((p.y != q.y) if axis else (p.x != q.x) for p, q, *_ in found)
            and not any(abs(d.x if axis else d.y) > 1e-9 and not (d.y if axis else d.x) for d in taken)]
    if not free:
        return []
    width, step = base.rules[layer].width, max(steps)
    area, best = pya.Box(corner, corner).enlarged(2 * (width + step)), None
    metal = pya.Region(polygon) + pya.Region([s.polygon for s in base._raw[layer].each_touching(area)])
    for pair in (metal.merged() & pya.Region(polygon.bbox() + area)).width_check(width + step).each():
        a, b = pair.first, pair.second
        if not any(e.distance_abs(corner) < 1 and (e.x1 == e.x2 or e.y1 == e.y2) for e in (a, b)):
            continue
        axis = int(a.y1 == a.y2)
        spans = [sorted((e.x1, e.x2) if axis else (e.y1, e.y2)) for e in (a, b)]
        low, high = max(s[0] for s in spans), min(s[1] for s in spans)
        if a.is_parallel(b) and low < high:
            p, q = (_on(axis, e.y1 if axis else e.x1, (low + high) // 2) for e in (a, b))
        else:
            p, q = min(((p, q) for p in (a.p1, a.p2) for q in (b.p1, b.p2)), key=lambda ends: ends[0].sq_distance(ends[1]))
        far = p.distance(q)
        if width - 1 < far < width + step and any((p.y != q.y) if axis else (p.x != q.x) for axis in free) and (
                best is None or far < best[2]):
            best = p, q, far, (layer,)
    return [best] if best else []


def _via(base, pads, steps):
    """The distances of a via from other metal and from other cuts, as gaps() or _nearest()."""
    process, near = base.process, around(base, steps)

    def spaces(layer):
        if layer in base.tech.routing:
            return [*process.spacings(layer), *(bar[::2] for bar in bars.get(layer, ()))]
        return [(other, distance) for _, relation, distance, other in process.snap_limits(layer, pads[layer].bbox())
                if relation == "space" and other in base.tech.layers]

    mine = [(layer, [e for p in region.each_merged() for e in p.each_edge()], False) for layer, region in pads.items()]
    bars = {}
    for layer, region in pads.items():
        # An opening that is not part of a pad, which this metal cannot cover either, see path_keepout.Area.
        width, box = region.bbox().width(), region.bbox()
        for cover in process.covers(layer) if layer in base.tech.routing else ():
            space = max(cover.space, (cover.by or 0) - width)
            found = [p for p in near.polygons(cover.mask, box.enlarged(space + max(steps)))
                     if not any(q.touches(p) for k in cover.known for q in near.polygons(k, p.bbox()))]
            if space and found:
                bars.setdefault(layer, []).append((cover.mask, found, space))
    metal, bare = near.polygons, {bar[0]: bar[1] for found in bars.values() for bar in found}
    near = near._replace(spaces=spaces, polygons=lambda layer, box: bare[layer] if layer in bare else metal(layer, box))
    return gaps(mine, near) or _nearest(mine, near)


def started(ed, base, markers, layer, at, width, steps):
    """The distances to other metal from where a drawing would begin, before its first click.

    ``width`` is the one of a Path. The corner of a Box or Polygon has none.
    """
    near = around(base, steps)
    if near.covers(layer, at):
        return
    if width:
        shift = base.grid // 2 if width % (2 * base.grid) else 0  # As for the area, see path_keepout.
        end = pya.Box(at, at).enlarged(width // 2).moved(shift, shift)
        edges = list(pya.Polygon(end).each_edge())
    else:
        # Its sides are not known yet. So it has one in each direction.
        edges = [pya.Edge(at - d, at + d) for d in (pya.Vector(1, 0), pya.Vector(-1, 0), pya.Vector(0, 1), pya.Vector(0, -1))]
    mine = [(layer, edges, layer in base.tech.wide and width * base.dbu > base.tech.wide[layer][0])]
    _paint_gaps(ed, markers, gaps(mine, near) or _nearest(mine, near))


def lines_of(polygon):
    """(whether it is vertical, position) of all sides along the axes."""
    return {_line(e) for e in polygon.each_edge() if e.x1 == e.x2 or e.y1 == e.y2}


def _line(e):
    return e.x1 == e.x2, e.x1 if e.x1 == e.x2 else e.y1


def _changed(old, new, moved=()):
    """The edges that an edit has moved. Those on the lines ``moved`` have moved before and are back."""
    kept = {(e.x1, e.y1, e.x2, e.y2) for e in old.each_edge() if _line(e) not in moved}
    lines = lines_of(old).difference(moved)
    # A side that only became longer stays on its line.
    return [e for e in new.each_edge() if (e.x1, e.y1, e.x2, e.y2) not in kept and _line(e) not in lines]


def moved(ed, move, markers, steps):
    """The distances and partners of what Move, Partial or Pick up holds."""
    if move.units:
        found = not ed.view.active_cellview().context_path and _devices(ed, move, markers)
    else:
        found = _shapes(ed, move, markers, steps)
    own = pya.Box()
    for polygon in move.final[2].values() if move.final and not move.units else ():
        own += polygon.bbox()
    for item in move.guides:
        if not (found and item.kind in ("Clearance", "Shared")):
            partner(ed, markers, item, None if own.empty() else own)


def pasted(ed, changes, guides, markers, steps):
    """The same for the ghost of a paste, by (layer, ...) of its shapes."""
    base, mine, own = ed.base, [], pya.Box()
    for (layer, *_), polygon in changes.items():
        own += polygon.bbox()
        if layer in base.tech.routing and len(changes) <= 24:
            wide = layer in base.tech.wide and not base.process.wide_region(layer, pya.Region(polygon)).is_empty()
            mine.append((layer, list(polygon.each_edge()), wide))
    near = around(base, steps)
    _paint_gaps(ed, markers, gaps(mine, near) or _nearest(mine, near))
    for item in guides:
        partner(ed, markers, item, own)


def _shapes(ed, move, markers, steps):
    """While drawing, a child snaps to what it has itself. So that comes first, and its parents only at rest.

    Of all placements of an edited child cell, the one that leaves the least room counts.
    """
    changes = {k: p for k, p in move.final[2].items() if k[0] in ed.base.tech.routing} if move.final else {}
    if not changes or len(changes) > 24 or ed.stale or ed.parent and not ed.free and move.limits:
        return False  # Or the placements of a child have no place in common.
    # A Move takes all sides along, also those that stay on their line. Partial only the selected ones.
    whole = {key for key, (_, applied, _) in move.final[3].items() if applied is not None}
    # Only a Move in a cell of its own stops beside a corner. Everything else looks at one side at a time.
    ways = [(ed.alone, find) for find in ((gaps, _nearest) if whole else (gaps,))] if ed.free or not ed.parent else []
    if ed.parent and not (ed.free and (move.waiting or move.deferred)):
        return _paint_gaps(ed, markers, _held_gaps([*ways, (ed, gaps)], move, changes, whole, steps))
    # KLayout sends each place several times per motion.
    key = ed.base, tuple(changes.items()), frozenset(whole), tuple(
        (k, frozenset(move.sides.get(k, ()))) for k in changes), tuple(steps), tuple(
        (e.layer, e.dropped) for e in move.wires.plan.edits) if move.wires else ()
    if key not in move.marked:
        if len(move.marked) >= 4:
            move.marked.clear()
        move.marked[key] = _held_gaps(ways, move, changes, whole, steps)
    return _paint_gaps(ed, markers, move.marked[key])


def _held_gaps(ways, move, changes, whole, steps):
    """What the first of these ways, each a cell and gaps() or _nearest(), finds for the shapes that an edit holds."""
    best = {}
    for ed, find in ways:
        scopes = shared_snap.placements(ed, None, ed.parent and move._caller_base())
        best = {}
        for scope in scopes:
            if scope.trans.mag != 1 or not scope.trans.is_ortho():
                continue
            back, turned = scope.trans.inverted(), scope.trans.angle % 180 != 0
            for p, q, gap, layers in _placed_gaps(ed, find, scope, scopes, changes, whole, move, steps[::-1] if turned else steps):
                p, q = back * p, back * q
                axis = int(p.x == q.x)
                if axis not in best or gap < best[axis][2]:
                    best[axis] = p, q, gap, layers
        if best:
            break
    for axis, *found in _narrow(ed, move, scopes, {k: p for k, p in changes.items() if k not in whole}):
        best.setdefault(axis, found)  # One dimension per axis.
    return [best[axis] for axis in sorted(best)]


def _narrow(ed, move, scopes, changes):
    """Where a side that Partial moves leaves the metal exactly at its minimum width: (axis, a point on each side, width, layer)."""
    trans, found = scopes[0].trans, []
    for layer in sorted({key[0] for key in changes}):
        width, metal, sides = ed.base.rules[layer].width, pya.Region(), pya.Edges()
        for key, polygon in changes.items():
            if key[0] == layer:
                for scope in scopes:
                    metal.insert(polygon.transformed(scope.trans))
                for e in _changed(key[1], polygon, move.sides.get(key, ())):
                    sides.insert(e.transformed(trans))
        metal += pya.Region(partial_snap.unselected(ed, changes, layer, sides.bbox().enlarged(2 * width)))
        for pair in metal.merged().width_check(width + 1).each():
            a, b = pair.first, pair.second
            axis = int(a.y1 == a.y2)
            if any(e.p1.x != e.p2.x and e.p1.y != e.p2.y for e in (a, b)) or abs((b.p1 - a.p1).y if axis else (b.p1 - a.p1).x) != width:
                continue
            # A section that moves as a whole keeps its width anyway.
            if sum(any(e.contains(q.p1) and e.contains(q.p2) for e in sides.each()) for q in (a, b)) != 1:
                continue
            spans = [sorted((e.p1.x, e.p2.x) if axis else (e.p1.y, e.p2.y)) for e in (a, b)]
            low, high = max(s[0] for s in spans), min(s[1] for s in spans)
            if low < high:
                p, q = (_on(axis, e.p1.y if axis else e.p1.x, (low + high) // 2) for e in (a, b))
                p, q = trans.inverted() * p, trans.inverted() * q
                found.append((low - high, int(p.x == q.x), p, q, width, (layer,)))
    return [item[1:] for item in sorted(found, key=lambda item: (item[0], item[1], item[2].x, item[2].y))]


def _placed_gaps(ed, find, scope, scopes, changes, whole, move, steps):
    base, mine, sources = scope.base, [], {}
    for layer, old, *_ in move.final[2]:  # A via moves along with its gate.
        for one in scopes:
            sources.setdefault(layer, []).append(old.transformed(one.trans))
    # The wires that follow a section are at their old places as well.
    follow = {e.layer: [polygon for polygon, _ in e.dropped] for e in move.wires.plan.edits} if move.wires and not ed.parent else {}
    for layer, found in follow.items():
        sources.setdefault(layer, []).extend(found)
    for key, polygon in changes.items():
        layer, old = key[:2]
        old, polygon = old.transformed(scope.trans), polygon.transformed(scope.trans)
        wide = layer in base.tech.wide and not base.process.wide_region(layer, pya.Region(polygon)).is_empty()
        if key in whole:
            edges = list(polygon.each_edge())
        else:
            back = {_line(scope.trans * (pya.Edge(at, 0, at, 1000) if upright else pya.Edge(0, at, 1000, at)))
                    for upright, at in move.sides.get(key, ())}
            edges = _changed(old, polygon, back)
        mine.append((layer, edges, wide))

    def held(layer, polygon):
        return [p for p in sources.get(layer, ()) if p.bbox().touches(polygon.bbox())]

    def polygons(layer, box):
        """Metal around, without what moves. Merged metal can hold both."""
        result = []
        for shape in base._raw[layer].each_touching(box):
            polygon = shape.polygon
            own = held(layer, polygon)
            if own:
                gone = partial_snap.vacated(ed, move.final[2], layer, own, follow.get(layer, ()))
                result += [p for p in (pya.Region(polygon) - gone).each_merged() if p.bbox().touches(box)]
            else:
                result.append(polygon)
        return result

    near = around(base, steps, polygons)
    # The opening of a pad that moves is still at its old place.
    return find(mine, near._replace(pads=lambda layer, box: [
        found for found in near.pads(layer, box) if not held(layer, found[0])]))


def _devices(ed, move, markers):
    """What holds the devices, exactly as device_place has decided it."""
    held = move.devices.held
    if held is None or move.applied != {str(pya.ICplxTrans(held.at))}:
        return False  # Turned, or not at the place of the snap.
    return placed(ed, move.devices, markers)


def placed(ed, devices, markers):
    """The same for a Placer, at the place that it has chosen."""
    held, seen = devices.held, set()
    for axis, limit in held.rules.items():
        a, b = _closest(limit, held.at, axis)
        key = tuple(sorted(((a.x, a.y), (b.x, b.y))))
        if a != b and key not in seen:
            seen.add(key)  # Corner to corner, one distance holds both axes.
            markers.append(Gap(ed.view, a.to_dtype(ed.dbu), b.to_dtype(ed.dbu), _named(ed, limit.layers, a.distance(b))))
    for axis, line in held.lines.items():
        _device_line(ed, devices, markers, held.at, axis, line)
    if held.share:
        point, span = held.share.point, held.share.span
        # Along the gates, which lie across the way between the two devices.
        way = devices.bounds.moved(held.at).center() - span.center()
        axis = int(abs(way.y) > abs(way.x))
        markers.append(Through(ed.view, pya.Edge(*(_on(axis, point.y if axis else point.x, at) for at in (
            (span.left, span.right) if axis else (span.bottom, span.top)))).to_dtype(ed.dbu)))
        markers.append(Node(ed.view, point.to_dtype(ed.dbu), True))
    return bool(held.rules)


def _named(ed, layers, distance, digits=2):
    """The distance, with the layers if they differ."""
    names = sorted({ed.base.process.drawn_layer(k) for k in layers}, key=lambda k: (k != "WN", k))
    value = dimension.number(round(distance * ed.dbu, digits))
    return f"{'–'.join(names)} {value}" if len(names) > 1 else value


def _closest(limit, shift, axis):
    """The two points between which a limit holds, on facing sides if there are any."""
    mine, other = limit.moved.moved(shift), limit.other
    within, best = limit.touch is None, None
    theirs = list(_sides(other.each_edge()))
    for a, sign, at, low, high in _sides(mine.each_edge()):
        for b, way, place, start, end in theirs:
            gap = (place - at) * sign
            first, last = max(low, start), min(high, end)
            if a == b == axis and way == (sign if within else -sign) and first < last and gap >= limit.space - 1:
                rank = gap, first - last, place, first
                if best is None or rank < best[0]:
                    middle = (first + last) // 2
                    best = rank, _on(axis, at, middle), _on(axis, place, middle)
    far = None
    if not within:
        for p, q in ((p, q) for p in mine.each_point_hull() for q in other.each_point_hull()):
            if far is None or p.sq_distance(q) < far[0]:
                far = p.sq_distance(q), p, q
    # Sides that face each other further away do not hold anything.
    if best and (not far or best[0][0] ** 2 <= far[0] or best[0][0] <= limit.space * 1.05):
        return best[1:]
    return far[1:] if far else (pya.Point(), pya.Point())


def _device_line(ed, devices, markers, drag, axis, line):
    """The other device or terminal on the line that holds a device, or its own place at the start."""
    own, box = (line.own or devices.bounds).moved(drag), line.box
    unit = ed.dbu
    if line.pin is None:
        mine, theirs = (((b.bottom, b.top) if axis else (b.left, b.right)) for b in (own, box))
        if sum(mine) != sum(theirs):
            for at in mine:
                if at in theirs and theirs.index(at) == mine.index(at):
                    span = ((own.left, own.right, box.left, box.right) if axis else (own.bottom, own.top, box.bottom, box.top))
                    markers.append(Through(ed.view, pya.Edge(_on(axis, at, min(span)), _on(axis, at, max(span))).to_dtype(unit)))
                    return
        ends = own.center(), box.center()
    else:
        ends = line.pin + drag, box.center()
    if ends[0] != ends[1]:
        markers.append(Through(ed.view, pya.Edge(*ends).to_dtype(unit), False))
    for p in {(p.x, p.y) for p in ends}:
        markers.append(Node(ed.view, pya.Point(*p).to_dtype(unit), True))
