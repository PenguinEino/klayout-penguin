# SPDX-License-Identifier: GPL-3.0-or-later
"""Show one verification result on the real layout: where it is and what is missing.

The arrows and values are those of dimension.py. This module adds what a
violation while drawing does not need: names of pieces, dashed links between
them and thin frames around the metal that joins two nets. Display only.
Everything lives in one marker list of the dock, so whoever clears that list
also ends the dimming.
"""
import math
import re
from types import SimpleNamespace

from . import dimension, explain, schematic
from .explain_layout import RED
from .tech import pya

DIM = 45  # Percent. The surroundings stay readable.
_ROOM = 12  # A view of this many required distances still shows the arrow large enough to read.
_BRIGHT = 1.5  # Microns that stay bright around a frame or an arrow.
_NEAR = 8.0  # Microns around a contact or a gap.
_DRAWN = {"NW": "WN", "GA": "GC", "DN": "AN", "DP": "AP", "NTAP": "AN", "PTAP": "AP", "MN": "GC", "MP": "GC"}
_AHEAD = 16  # Pixels of a dashed line beyond the side of the device.
_CHOICES = 300  # Parts of one piece to compare when placing its name.


class Dim:
    """The dimming, as a member of the marker list."""

    def __init__(self, spotlight, view, lit):
        self.spotlight, self.view, self.alive = spotlight, view, True
        spotlight.show("result", view, lit, DIM)

    def _destroyed(self):
        return not self.alive

    def _destroy(self):
        if self.alive:
            self.alive = False
            self.spotlight.clear("result")


class Thin(dimension.Figure):
    """The surroundings are dimmed here, so thin lines without a halo are enough and never pile up."""

    EDGE = LINE = 1
    HALO = 0

    def _mark(self, shape, width, *, style=0, fill=False):
        if style != dimension.DASHED:
            return super()._mark(shape, width, style=style, fill=fill)
        # The dashes of the canvas are too sparse for a line of one pixel.
        shape = shape.clipped(self.view.box()) or shape
        length = shape.length()
        step = max(9 * self.pixel, length / 100)
        for k in range(math.ceil(length / step) if length else 0):
            part = shape.d() * (step / length)
            start = shape.p1 + part * k
            super()._mark(pya.DEdge(start, start + part * min(.6, length / step - k)), width)


class Relation(Thin):
    """Named pieces with links to draw between them, or frames around what joins them.

    ``metal`` gives the wiring of all nets in a box. A name beside its piece keeps clear of the others.
    """

    def __init__(self, view, names, links, frames, dbu, metal=None):
        self.names = [(color, text, pya.Region(list(shapes))) for color, text, shapes in names if text]
        self.links = [e.to_dtype(dbu) for e in links]
        self.frames = [pya.Region(s) for s in frames]
        self.dbu, self.metal = dbu, metal
        # The base class keeps the marks at the same size on the screen after every zoom.
        nothing = SimpleNamespace(box=pya.Box(), edges=(), limit=None, rule="", kind="", layer="", nets=())
        super().__init__(view, nothing, lambda shape: shape)

    def _draw(self, *_):
        super()._draw()
        if not self.alive or self.view._destroyed():
            return
        # The place itself has to stay visible, so no name goes on top of it.
        taken = self._frame()
        for edge in self.links:
            self._link(edge)
            taken.append(self._pixels(edge.bbox().enlarged(6 * self.pixel, 6 * self.pixel)))
        window = self.view.box().to_itype(self.dbu)
        seen, metal = pya.Region(window), self.metal(window) if self.metal else pya.Region()
        for color, text, region in self.names:
            self._name(color, text, region & seen, taken, metal - region)

    def _frame(self):
        """Outline the joining metal a little outside of it, where no other line runs."""
        around = pya.Region()
        for shape in self.frames:
            box = shape.bbox().to_dtype(self.dbu)
            gap = max(4 * self.pixel, (dimension._SMALL * self.pixel - max(box.width(), box.height())) / 2)
            around += shape.sized(max(1, round(gap / self.dbu)))
        taken = []
        for shape in around.merged().each():
            shown = shape.to_dtype(self.dbu)
            self._mark(shown, 1)
            taken.append(self._pixels(shown.bbox()))
        return taken

    def _pixels(self, box):
        """The same box in pixels of the canvas widget."""
        shown = box.transformed(self.view.viewport_trans())
        height = self.widget.height if self.widget is not None else 0
        left, top = round(shown.left / self.ratio), round(height - shown.top / self.ratio)
        return pya.QRect(left, top, max(1, round(shown.width() / self.ratio)), max(1, round(shown.height() / self.ratio)))

    def _covered(self, spot, metal):
        """How much of this metal a label here would cover."""
        height, back = self.widget.height, self.view.viewport_trans().inverted()
        box = pya.DBox(spot.x * self.ratio, (height - spot.y - spot.height) * self.ratio,
                       (spot.x + spot.width) * self.ratio, (height - spot.y) * self.ratio)
        return (metal & pya.Region(box.transformed(back).to_itype(self.dbu))).area()

    def _name(self, color, text, region, taken, others):
        """Write the name beside a large visible part of its piece, or on it.

        On the metal of another net it would name the wrong one.
        """
        parts = [part.bbox() for part, _ in
                 zip(region.decompose_trapezoids_to_region().each(), range(_CHOICES))]
        if self.widget is None or not parts:
            return
        parts.sort(key=lambda box: -box.area())
        label = pya.QLabel(text, self.widget)
        label.setAttribute(pya.Qt.WA_TransparentForMouseEvents, True)
        label.styleSheet = (f"background: rgba(12, 18, 28, 225); color: #{color:06x}; font-weight: bold; "
                            f"border: 1px solid #{color:06x}; padding: 1px 4px;")
        label.adjustSize()
        width, height = label.width, label.height
        best = None
        for part in parts[:12]:
            at = self._pixels(part.to_dtype(self.dbu))
            middle, center = at.y + (at.height - height) // 2, at.x + (at.width - width) // 2
            left, right, above, below = at.x - width - 8, at.x + at.width + 8, at.y - height - 6, at.y + at.height + 6
            first, last, top, bottom = at.x, at.x + at.width - width, at.y, at.y + at.height - height
            for x, y in ((right, middle), (center, above), (center, below), (left, middle), (center, middle),
                         *((x, y) for y in (above, below) for x in (first, last)),
                         *((x, y) for x in (right, left) for y in (top, bottom)),
                         (first, middle), (last, middle), (center, top), (center, bottom)):
                spot = pya.QRect(max(0, min(x, self.widget.width - width)), max(0, min(y, self.widget.height - height)),
                                 width, height)
                covered = self._covered(spot, others)
                rank = bool(covered), sum(spot.intersects(other) for other in taken), covered
                if best is None or rank < best[0]:
                    best = rank, spot
                if not any(rank):
                    break
            if not any(best[0]):
                break
        spot = best[1]
        label.move(spot.x, spot.y)
        label.show()
        taken.append(spot)
        self.parts.append(label)

    def _link(self, edge):
        length = edge.length()
        if length < 6 * self.pixel:
            self._mark(self._visible(edge.bbox()), 1)  # Too short for an arrow at this zoom.
            return
        way = edge.d() * (1 / length)
        self._mark(edge, 1, style=dimension.DASHED)
        head = min(1.5 * dimension._HEAD * self.pixel, length / 2)
        side = pya.DVector(-way.y, way.x) * (head * .45)
        for tip, back in ((edge.p1, way * head), (edge.p2, way * -head)):
            self._mark(pya.DPolygon([tip, tip + back + side, tip + back - side]), 1, fill=True)


class Empty(Relation):
    """The place of something that is not there: a dashed frame with its name."""

    def __init__(self, view, text, box, dbu):
        super().__init__(view, [(RED, text, [box])], [], [box], dbu)

    def _frame(self):
        shape, = self.frames
        box = self._visible(shape.bbox().to_dtype(self.dbu))
        for edge in pya.DPolygon(box).each_edge():
            self._mark(edge, 1, style=dimension.DASHED)
        return [self._pixels(box)]


class Sides(Thin):
    """Arrows across a device with the size as drawn, and dashed where the schematic has its edges."""

    def __init__(self, view, sizes, dbu):
        self.sizes = [(s.first.to_dtype(dbu), s.second.to_dtype(dbu), s.now, s.wanted,
                       [g.to_dtype(dbu) for g in s.goals]) for s in sizes]
        nothing = SimpleNamespace(box=pya.Box(), edges=(), limit=None, rule="", kind="", layer="", nets=())
        super().__init__(view, nothing, lambda shape: shape)

    def _draw(self, *_):
        super()._draw()
        if self.alive and not self.view._destroyed():
            for size in self.sizes:
                self._size(*size)

    def _size(self, first, second, now, wanted, goals):
        for edge in (first, second):
            self._mark(edge, self.EDGE)
        p, q = first.p1 + first.d() * .5, second.p1 + second.d() * .5
        gap = q - p
        if gap.length() > self.pixel:
            self._arrow(p, q, gap * (1 / gap.length()))
        self._label(p + gap * .5, now, strong=True, beside=abs(gap.x) / self.pixel if abs(gap.x) > abs(gap.y) else 0)
        for goal in goals:
            # Longer than the gate, or it would hide between its edges.
            ahead = goal.d() * (_AHEAD * self.pixel / goal.length())
            self._mark(pya.DEdge(goal.p1 - ahead, goal.p2 + ahead), self.LINE, style=dimension.DASHED)
        if goals:
            goal = goals[-1]
            self._label(max(goal.p1, goal.p2, key=lambda e: (round(e.x / self.pixel), e.y)), wanted, strong=False)


def rule_layers(text):
    """The drawn layers that an official category names."""
    known = schematic.TECH.layers
    words = (_DRAWN.get(w, w) for w in re.findall(r"[A-Z][A-Z0-9]*", text))
    return [w for w in dict.fromkeys(words) if w in known]


def _shapes(top, layers, box, limit=400):
    """The metal at a place, whole shapes, as merged polygons of each layer."""
    for name in layers:
        number = top.layout().find_layer(*schematic.TECH.layers[name])
        if number is None:
            continue
        found = pya.Region()
        walk, count = top.begin_shapes_rec_touching(number, box), 0
        while not walk.at_end() and count < limit:
            shape = walk.shape()
            if shape.is_box() or shape.is_polygon() or shape.is_path():
                found.insert(shape.polygon.transformed(walk.trans()))
                count += 1
            walk.next()
        yield from found.merged().each()


def _metal(top, box):
    """The wiring in a box, of any net."""
    return pya.Region(list(_shapes(top, schematic.TECH.routing, box, 2000)))


def _box(shapes):
    box = pya.Box()
    for shape in shapes:
        box += shape if isinstance(shape, pya.Box) else shape.bbox()
    return box


def _outline(items, view, shape, color, fill=False):
    marker = pya.Marker(view)
    marker.color, marker.line_width, marker.halo, marker.vertex_size = color, 1, 0, 0
    marker.dither_pattern = 3 if fill else 1
    marker.set(shape)
    items.append(marker)


def _silhouettes(items, view, marks, dbu):
    """One outline for each color. Shapes of one net on several layers share it."""
    colors = {}
    for mark in marks:
        if mark.color:
            colors.setdefault(mark.color, pya.Region()).insert(mark.shape)
    for color, region in colors.items():
        for shape in region.merged().each():
            _outline(items, view, shape.to_dtype(dbu), color)


def show(dock, problem, spot):
    """Move the view to the result and draw it into dock.focus."""
    ed, view, items = dock.ed, dock.ed.view, dock.focus
    dbu = ed.dbu
    if problem.places:
        _violation(dock, items, problem, spot)
        return
    if problem.links:
        problem = explain.linked(problem)
    related = problem.kind in ("open", "short", "miswired")
    place = pya.Box()
    links, frames = [], []
    areas = [m for m in problem.marks if not isinstance(m.shape, pya.Edge)]
    lit = [m.shape for m in areas]
    if related:
        links = [m.shape for m in problem.marks if isinstance(m.shape, pya.Edge)]
        frames = [m.shape for m in areas if m.color == RED]
        # The frame replaces the outline of the same metal.
        areas = [m for m in areas if m.color != RED]
        place = _box([*links, *frames])
    if place.empty():
        place = problem.box
    absent = problem.fix and not problem.marks  # The box is only where it was.
    if (absent or problem.sizes) and not place.empty():
        # The veil also lies over the marks, so they need some bright room around them.
        lit = [place.enlarged(max(round(_BRIGHT / dbu), round(.05 * max(place.width(), place.height()))))]
    if lit:
        items.append(Dim(dock.spotlight, view, [pya.DPolygon(s.to_dtype(dbu)) if isinstance(s, pya.Box)
                                                else s.to_dtype(dbu) for s in lit]))
    if related:
        _silhouettes(items, view, areas, dbu)
    elif not problem.sizes:
        for mark in areas:
            _outline(items, view, mark.shape.to_dtype(dbu), mark.color, mark.fill)
    if place.empty():
        return
    area = place.to_dtype(dbu)
    area = area.enlarged(max(_NEAR, .4 * max(area.width(), area.height())))
    view.zoom_box(area)  # Before the figure, so that it is drawn only once.
    if related:
        names = [(color, text, [m.shape for m in problem.marks if m.color == color and not isinstance(m.shape, pya.Edge)])
                 for color, text in problem.names]
        items.append(Relation(view, names, links, frames, dbu, lambda box: _metal(ed.top, box)))
    elif absent:
        items.append(Empty(view, explain.row(problem), place, dbu))
    elif problem.sizes:
        items.append(Sides(view, problem.sizes, dbu))
    else:
        items.append(Relation(view, [(RED, explain.row(problem), [place])], [], [], dbu))


def _violation(dock, items, problem, spot):
    ed, view, dbu = dock.ed, dock.ed.view, dock.ed.dbu
    if spot.box.empty():
        return
    sign, limit, kind, _ = problem.limit or ("", None, "space", "")
    layers = rule_layers(spot.text or spot.code)
    lit = list(_shapes(ed.top, layers, spot.box.enlarged(1)))
    if lit:
        items.append(Dim(dock.spotlight, view, [p.to_dtype(dbu) for p in lit]))
    area = spot.box.to_dtype(dbu)
    room = _ROOM * (limit or 1)
    # An edge along a whole wire would push the gap itself below one pixel.
    center = area.center()
    width, height = (min(v, room) / 2 + max(4, 3 * (limit or 1)) for v in (area.width(), area.height()))
    area = pya.DBox(center.x - width, center.y - height, center.x + width, center.y + height)
    view.zoom_box(area)
    edges = [m for m in spot.markers if isinstance(m, pya.Edge)]
    if not edges and len(spot.markers) > 1 or len(edges) > 2:
        for shape in spot.markers:
            _outline(items, view, shape.to_dtype(dbu), RED)
        return
    # Some rules limit another length than the distance of the marked edges.
    gauge = len(edges) == 2 and explain.actual(problem, spot) is not None
    items.append(Thin(
        view, SimpleNamespace(box=spot.box, edges=edges, rule=spot.code, kind=kind, layer=layers[0] if layers else "",
                              nets=(), limit=(sign, limit, spot.measure) if gauge else None),
        lambda shape: shape.to_dtype(dbu)))
