# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw one violation like a dimension in a technical drawing.

Red are only the two edges at fault, the arrow between them and the dashed line
that the edge has to reach. The metal keeps the color of its layer. Used by the
stock tools, the dock tools and the list of issues. Display only.

The canvas font of KLayout has only ASCII glyphs and draws ≥ as ?, so the values are small Qt
labels on top of the canvas. They follow every zoom and pan.
"""
import math

from .tech import pya

RED = 0xFF495B
_SMALL = 12     # Pixels. A smaller place gets a box of this size instead of arrows.
_HEAD = 8       # Pixels. Length of an arrow head.
_TEXT = 18      # Pixels. A gauge that is narrower and shorter shows no value.
DASHED = 2
_FRAMED = 70    # Of 255. Fills a small or narrow framed place, so it is still found from afar.
_FILLED = 12    # Pixels. A larger one is only an outline.


def number(value):
    return f"{value:.3f}".rstrip("0").rstrip(".")


def places(boxes, dense=.6):
    """One frame for marks that overlap, or a heap of them would look solid.

    Two marks stay apart if their common frame would be empty for the most part.
    """
    def fits(a, b):
        if not a.touches(b):
            return False
        both = a + b
        return a.area() + b.area() - (a & b).area() >= dense * both.area()

    left, found = sorted(boxes, key=lambda b: -b.area()), []
    while left:
        box, rest = left[0], []
        for other in left[1:]:
            if fits(box, other):
                box += other
            else:
                rest.append(other)
        if len(rest) + 1 < len(left):
            left = [box, *rest]  # It has grown and may reach others now.
        else:
            found.append(box)
            left = rest
    return found


_canvas = None


def canvas(view):
    """The visible canvas widget if it shows ``view``."""
    window = pya.MainWindow.instance()
    if window is None or window.current_view() != view:
        return None
    return visible_canvas()


def visible_canvas():
    """The canvas of the current tab."""
    global _canvas
    # Nothing to find, and the search below would start again at every call.
    window = pya.MainWindow.instance()
    if window is None or not window.isVisible() or window.current_view() is None:
        return None
    # Listing all widgets takes 13 ms, too long for every motion. Another tab hides this one.
    if _canvas is None or _canvas._destroyed() or not _canvas.isVisible():
        _canvas = next((w for w in pya.QApplication.instance().allWidgets()
                        if w.objectName == "canvas" and w.isVisible()), None)
    return _canvas


def paper(view):
    """The background of the canvas as 0xRRGGBB."""
    try:
        return int(view.get_config("background-color").lstrip("#"), 16) & 0xffffff
    except ValueError:
        # "auto": KLayout takes the color of the desktop, and black without a window.
        window = pya.MainWindow.instance()
        return window.palette.color(pya.QPalette.Normal, pya.QPalette.Base).rgb & 0xffffff if window else 0


def light(view):
    value = paper(view)
    return (value >> 16) * 3 + (value >> 8 & 255) * 6 + (value & 255) > 1280


def _foot(edge, p):
    """The point of ``edge`` next to ``p``."""
    d = edge.d()
    length = d.sq_length()
    t = max(0.0, min(1.0, (p - edge.p1).sprod(d) / length)) if length else 0.0
    return edge.p1 + d * t


def _facing(a, b):
    """The parts of two parallel edges that face each other, or None."""
    d = a.d()
    length = d.length()
    if not length or not b.d().length() or abs(d.vprod(b.d())) > 1e-6 * length * b.d().length():
        return None
    d = d * (1 / length)
    along = [(p - a.p1).sprod(d) for p in (b.p1, b.p2)]
    low, high = max(0.0, min(along)), min(length, max(along))
    if high - low <= 1e-9:
        return None
    first = pya.DEdge(a.p1 + d * low, a.p1 + d * high)
    shift = b.p1 - a.p1
    shift = shift - d * shift.sprod(d)
    return first, first.moved(shift)


def _outward(edge):
    """Polygons run clockwise, so their outside is on the left of an edge."""
    d = edge.d()
    return pya.DVector(-d.y, d.x) * (1 / d.length()) if d.length() else pya.DVector()


class Figure:
    """One violation on the canvas. Lives in a marker list like a pya.Marker."""

    EDGE, LINE = 2, 1  # Pixels. The edges at fault and everything else.
    HALO = 0

    def __init__(self, view, fault, place, *, color=RED, base=None, others=(), scale=1.0):
        """``place`` takes a shape in database units to microns of the view.

        ``base`` is the layout before the edit. It tells which edge stays.
        """
        self.view, self.fault, self.color, self.line_width = view, fault, color, 3
        self.parts = []
        self.box = place(fault.box) if not fault.box.empty() else None
        self.edges = [place(e) for e in fault.edges if not e.is_degenerate()]
        self.others = [place(f.box).center() for f in others if not f.box.empty()]
        self.gauge = self._sides(fault, place, base, scale) if fault.limit else None
        self.alive = True
        view.on_viewport_changed += self._draw
        self._draw()

    def _sides(self, fault, place, base, scale):
        """The side that stays, the side to move, the measured and the wanted distance."""
        sign, wanted, now = fault.limit
        if len(fault.edges) == 2:
            pair = list(fault.edges)
            if self._swap(fault, pair, base):
                pair.reverse()
            a, b = (place(e) for e in pair)
        elif len(fault.edges) == 1:
            # The length of one edge, such as a channel width.
            edge = self.edges[0] if self.edges else None
            if edge is None:
                return None
            half = _outward(edge) * (edge.length() / 8)
            a, b = (pya.DEdge(p - half, p + half) for p in (edge.p1, edge.p2))
        else:
            box = self.box
            if box is None or not box.width() or not box.height():
                return None
            sides = {"x": box.width() / scale, "y": box.height() / scale}
            if sign == "≤":
                axis = min(sides, key=sides.get)
                if now is not None:
                    # The place is the core of the shape. Show its real sides.
                    more = (now - sides[axis]) * scale / 2
                    box = box.enlarged(more, 0) if axis == "x" else box.enlarged(0, more)
                elif sides[axis] <= wanted:
                    return None  # Too wide around a bend or hole. No single ruler shows that.
            else:
                axis = max(sides, key=lambda k: abs(sides[k] - wanted))
            now = sides[axis] if now is None else now
            if axis == "x":
                a, b = (pya.DEdge(x, box.bottom, x, box.top) for x in (box.left, box.right))
            else:
                a, b = (pya.DEdge(box.left, y, box.right, y) for y in (box.bottom, box.top))
        # Rounded marker points can hide a deficit. Then only the limit is certain.
        shown = number(now) if number(now) != number(wanted) else None
        return a, b, shown, f"{sign} {number(wanted)}", wanted * scale

    @staticmethod
    def _swap(fault, pair, base):
        """The first edge stays, the second one has to move."""
        a, b = pair
        if fault.kind == "enclosure":
            # The inner edge has the other one on its outside.
            gap = b.bbox().center() - a.bbox().center()
            return _outward(a.to_dtype(1)).sprod(gap.to_dtype(1)) < 0
        if base is None or fault.layer not in base.layers:
            return False

        def stays(edge):
            return any(e.contains(edge.p1) and e.contains(edge.p2)
                       for s in base._index[fault.layer].each_touching(edge.bbox())
                       for e in s.polygon.each_edge())

        return not stays(a) and stays(b)

    def _destroyed(self):
        return not self.alive

    def _destroy(self):
        if self.alive:
            self.alive = False
            if not self.view._destroyed():
                self.view.on_viewport_changed -= self._draw
            self._clear()

    def _clear(self):
        while self.parts:
            part = self.parts.pop()
            if not part._destroyed():
                part._destroy()

    def _mark(self, shape, width, *, style=0, fill=False):
        marker = pya.Marker(self.view)
        marker.color, marker.line_width, marker.line_style = self.color, width, style
        marker.halo = self.HALO
        marker.dither_pattern, marker.vertex_size = (0 if fill else 1), 0
        marker.set(shape)
        self.parts.append(marker)
        return marker

    def _draw(self, *_):
        if not self.alive or self.view._destroyed():
            return
        self._clear()
        widget = canvas(self.view)
        trans = self.view.viewport_trans()
        ratio = self.view.viewport_width() / widget.width if widget is not None and widget.width else 1
        self.widget, self.pixel, self.ratio = widget, ratio / trans.mag, ratio
        self.labels = []
        for at in self.others:
            self._mark(pya.DBox(at, at).enlarged(2 * self.pixel, 2 * self.pixel), 1, fill=True)
        if self.gauge:
            self._gauge(*self.gauge)
        elif self.fault.rule == "SHORT" and self.box is not None:
            box = self._visible(self.box)
            self._mark(box, 1)
            if self.fault.nets:
                self._label(pya.DPoint(box.right, box.center().y),
                            " × ".join(self.fault.nets[:2]) + (f"  +{len(self.fault.nets) - 2}" if
                                                               len(self.fault.nets) > 2 else ""), strong=True)
        elif self.edges:
            for edge in self.edges:
                self._mark(self._visible(edge.bbox()) if edge.length() < _SMALL * self.pixel else edge, self.EDGE)
        elif self.box is not None:
            self._mark(self._visible(self.box), self.LINE)

    def _visible(self, box):
        """A point or a line still needs a place that can be seen."""
        least = _SMALL * self.pixel
        return box.enlarged(max(0, least - box.width()) / 2, max(0, least - box.height()) / 2)

    def _gauge(self, a, b, now, least, distance):
        facing = _facing(a, b)
        if facing:
            # A long wire can lie mostly outside of the window. Measure where it is seen.
            shown = a.clipped(self.view.box())
            a, b = shown and shown.length() and _facing(shown, b) or facing
            p, q = a.p1 + a.d() * .5, b.p1 + b.d() * .5
        else:
            p, q = min(((x, _foot(b, x)) for x in (a.p1, a.p2)), key=lambda pair: pair[0].distance(pair[1]))
            r, s = min(((_foot(a, x), x) for x in (b.p1, b.p2)), key=lambda pair: pair[0].distance(pair[1]))
            if r.distance(s) < p.distance(q):
                p, q = r, s
        gap = q - p
        length = gap.length()
        pixel = self.pixel
        if max(length, a.length(), b.length()) < _SMALL * pixel:
            self._mark(self._visible(pya.DBox(p, q) + a.bbox() + b.bbox()), self.LINE)
            return
        for edge in (a, b):
            if edge.length():
                self._mark(edge, self.EDGE)
        if length > pixel:
            self._arrow(p, q, gap * (1 / length))
        # Flush edges have no direction of their own.
        way = gap * (1 / length) if length else _outward(a) * (-1 if self.fault.kind == "width" else 1)
        readable = max(distance, length, a.length()) >= _TEXT * pixel
        if readable and now is not None:
            self._label(p + gap * .5, now, strong=True, beside=abs(gap.x) / pixel if abs(gap.x) > abs(gap.y) else 0,
                        back=way.x > 0)
        if facing:
            goal = a.moved(way * distance)
            ahead = a.d() * (8 * pixel / a.length())
            goal = pya.DEdge(goal.p1 - ahead, goal.p2 + ahead)
            if abs(distance - length) > 2 * pixel:
                self._mark(goal, self.LINE, style=DASHED)
            goal = goal.clipped(self.view.box()) or goal
            at = max(goal.p1, goal.p2, key=lambda e: (round(e.x / pixel), e.y))
        else:
            at = p + gap * .5
        if readable:
            self._label(at, least, strong=False)

    def _arrow(self, p, q, way):
        self._mark(pya.DEdge(p, q), self.LINE)
        head = _HEAD * self.pixel
        if p.distance(q) < 2.5 * head:
            return
        side = pya.DVector(-way.y, way.x) * (head * .45)
        for tip, back in ((p, way * head), (q, way * -head)):
            self._mark(pya.DPolygon([tip, tip + back + side, tip + back - side]), 1, fill=True)

    def _label(self, at, text, *, strong, beside=0, back=True):
        """Put a value next to ``at``, inside of the canvas and clear of the other one.

        ``beside`` is the length in pixels of a horizontal arrow around ``at``. Its
        value goes above the arrow, or outside of the edge that stays if it is short.
        """
        if self.widget is None:
            return
        spot = self.view.viewport_trans() * at
        if not pya.DBox(-1, -1, self.view.viewport_width() + 1, self.view.viewport_height() + 1).contains(spot):
            return  # A value without its place would only confuse.
        label = pya.QLabel(text, self.widget)
        label.setAttribute(pya.Qt.WA_TransparentForMouseEvents, True)
        label.styleSheet = ("background: rgba(160, 32, 48, 215); color: white; padding: 0px 4px;" if strong else
                            "background: rgba(40, 0, 6, 190); color: #ff9aa4; padding: 0px 4px;")
        label.adjustSize()
        x = round(spot.x / self.ratio) + 10
        lift = 0
        if beside > label.width + 8:
            x, lift = x - 10 - label.width // 2, label.height // 2 + 6
        elif beside:
            x += round(beside / 2) * (-1 if back else 1) - (label.width + 20 if back else 0)
        y = self.widget.height - round(spot.y / self.ratio) - label.height // 2 - lift
        if x + label.width > self.widget.width:
            x -= label.width + 20
        x = max(0, min(x, self.widget.width - label.width))
        y = max(0, min(y, self.widget.height - label.height))
        taken = pya.QRect(x, y, label.width, label.height)
        for other in self.labels:
            if other.intersects(taken):
                taken.moveTop(other.bottom + 2 if y >= other.y else other.y - label.height - 2)
        label.move(taken.x, taken.y)
        label.show()
        self.labels.append(taken)
        self.parts.append(label)


class Tint:
    """A faint area in one color. Lives in a marker list like a pya.Marker.

    ``frame`` adds a thin outline and keeps a small box large enough to be found.

    Markers cannot be translucent, so this is a Qt widget on top of the canvas.
    """

    def __init__(self, view, polygon, color, *, frame=False):
        self.view, self.polygon, self.color, self.frame = view, polygon, color, frame
        self.line_width = 0
        self.faint = False
        self.widget = self.place = None
        self.alive = True
        view.on_viewport_changed += self._draw
        self._draw()

    def weaken(self, faint):
        """Step back while a violation is on the canvas."""
        if faint != self.faint:
            self.faint = faint
            self._draw()

    def _destroyed(self):
        return not self.alive

    def _destroy(self):
        if self.alive:
            self.alive = False
            if not self.view._destroyed():
                self.view.on_viewport_changed -= self._draw
            self._clear()

    def _clear(self):
        widget, self.widget, self.place = self.widget, None, None
        if widget is not None and not widget._destroyed():
            widget._destroy()

    def _draw(self, *_):
        if not self.alive or self.view._destroyed():
            return
        self._clear()
        parent = canvas(self.view)
        if parent is None or not parent.width:
            return
        trans = self.view.viewport_trans()
        ratio = self.view.viewport_width() / parent.width
        shape = self.polygon.transformed(trans)
        box = shape.bbox()
        if self.frame:
            least = _SMALL * ratio
            box = box.enlarged(max(0, least - box.width()) / 2, max(0, least - box.height()) / 2)
        # The outline of a clipped side stays outside of the canvas.
        edge = 2 * ratio if self.frame else 0
        seen = box & pya.DBox(-edge, -edge, self.view.viewport_width() + edge, self.view.viewport_height() + edge)
        if seen.empty():
            return
        left, top = math.floor(seen.left / ratio), math.floor(parent.height - seen.top / ratio)
        width = max(1, math.ceil(seen.right / ratio) - left)
        height = max(1, math.ceil(parent.height - seen.bottom / ratio) - top)
        self.widget = widget = pya.QLabel(parent)
        widget.setAttribute(pya.Qt.WA_TransparentForMouseEvents, True)
        red, green, blue = self.color >> 16 & 255, self.color >> 8 & 255, self.color & 255
        rgb = f"{red}, {green}, {blue}"
        filled = _FRAMED if min(box.width(), box.height()) <= _FILLED * ratio else 0
        widget.styleSheet = f"background: rgba({rgb}, {filled if self.frame else 18 if self.faint else 45});" + (
            f"border: 1px solid rgba({rgb}, 230);" if self.frame else "")
        widget.setGeometry(left, top, width, height)
        self.place = left, top, width, height  # In pixels of the canvas widget.
        if not self.frame and not self.polygon.is_box():
            part = pya.Region(pya.Box(0, 0, width, height)) & pya.Region(pya.Polygon(
                [pya.Point(round(p.x / ratio - left), round(parent.height - p.y / ratio - top))
                 for p in shape.each_point_hull()]))
            mask = pya.QRegion()
            for poly in part.each():
                points = [pya.QPoint(p.x, p.y) for p in poly.each_point_hull()]
                mask = mask.united(pya.QRegion(pya.QPolygon(points)))
            widget.setMask(mask)
        widget.show()
        widget.lower()  # Below the values and the coordinate fields.
