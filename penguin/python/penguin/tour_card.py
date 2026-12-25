# SPDX-License-Identifier: GPL-3.0-or-later
"""How the guide of tour.py looks: a card in a corner of the canvas and a mark on what to touch next (#550).

Drawn like the drawing around it: square corners, thin lines, the colors of the layers. Orange, the
color of KLayout's icons, is only for the progress and for what the hand moves.
Nothing here takes the keyboard. The mouse passes through, but for the two words that can be pressed.
"""
from . import dimension
from .tech import pya

qt = pya.Qt
WIDE, HIGH = 74, 76  # Pixels of a picture.
GAP = 12             # Pixels between the card and the edge of the canvas.
MARK = 36            # Pixels of the mark on the canvas.
STEPS = "place", "stop", "via", "mark", "check"


class Look:
    """The colors for a dark or a white canvas."""
    def __init__(self, light):
        self.light = light
        self.face = "rgba(252, 252, 252, 238)" if light else "rgba(12, 18, 28, 235)"
        self.rim, self.text, self.quiet = (("#8c9096", "#1c1f24", "#5d636b") if light else
                                           ("#6b7480", "#f0f2f5", "#a4acb6"))
        self.accent = "#c96400" if light else "#ff9f3f"
        self.paper, self.ink = ("#ffffff", "#000000") if light else ("#000000", "#ffffff")
        self.near = "#dcdcdc" if light else "#303030"  # Where a wire cannot go.
        self.m1 = "#0064d2" if light else "#0080ff"
        self.m2 = "#6e6e6e" if light else "#c0c0c0"
        self.line = "#0e8f8f" if light else "#36e7e0"
        self.red = "#e02038" if light else "#ff495b"


def _color(value, alpha=255):
    color = pya.QColor(value) if isinstance(value, str) else value
    if alpha != 255:
        color.setAlpha(alpha)
    return color


def _pen(color, width=1.0):
    pen = pya.QPen(pya.QColor(color))
    pen.setWidthF(width)
    pen.setCapStyle(qt.FlatCap)
    pen.setJoinStyle(qt.MiterJoin)
    return pen


def picture(width, height, draw):
    """A pixmap for a label of this size, twice as fine for a Retina display."""
    image = pya.QImage(2 * width, 2 * height, pya.QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = pya.QPainter(image)
    try:
        painter.scale(2, 2)
        painter.setRenderHint(pya.QPainter.Antialiasing, True)
        draw(painter)
    finally:
        painter.end()
    result = pya.QPixmap.fromImage(image)
    result.setDevicePixelRatio(2)
    return result


class _Art:
    """The strokes that the five pictures share."""
    def __init__(self, painter, look):
        self.p, self.look = painter, look

    def shape(self, points, line, fill=None, width=1.0):
        path = pya.QPainterPath()
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        path.closeSubpath()
        self.p.setPen(_pen(line, width))
        self.p.setBrush(pya.QBrush(_color(fill)) if fill else pya.QBrush())
        self.p.drawPath(path)

    def box(self, x, y, w, h, line, fill=None, width=1.0):
        self.shape(((x, y), (x + w, y), (x + w, y + h), (x, y + h)), line, fill, width)

    def metal(self, x, y, w, h, color=None):
        """A piece of a layer, hatched as on the canvas."""
        color = color or self.look.m1
        self.box(x, y, w, h, color, self.look.paper)
        self.p.save()
        self.p.setClipRect(pya.QRectF(x, y, w, h))
        self.p.setPen(_pen(color))
        for k in range(int((x - h) // 7) * 7, int(x + w) + 7, 7):
            self.line(k, y, k + h, y + h)
        self.p.restore()

    def held(self, *points):
        """What the hand moves."""
        self.shape(points, self.look.accent, _color(self.look.accent, 80), 1.2)

    def line(self, x1, y1, x2, y2, color=None, width=1.0):
        if color:
            self.p.setPen(_pen(color, width))
        self.p.drawLine(pya.QPointF(x1, y1), pya.QPointF(x2, y2))

    def cut(self, x, y, size):
        self.box(x, y, size, size, self.look.ink, self.look.paper)
        self.line(x, y, x + size, y + size, self.look.ink)
        self.line(x + size, y, x, y + size, self.look.ink)

    # One picture for each step.

    def place(self):
        """A device on the pointer, with lines to what it connects to."""
        self.metal(-3, 7.5, 24, 13)
        self.metal(53.5, 7.5, 24, 13)
        for x, to in ((26, 14), (48, 60)):
            self.line(x, 53, to, 14, self.look.line, 1.2)
        self.held((14.5, 43.5), (59.5, 43.5), (59.5, 63.5), (14.5, 63.5))
        for x in (31.5, 38.5):
            self.held((x, 37.5), (x + 4, 37.5), (x + 4, 69.5), (x, 69.5))

    def stop(self):
        """A wire that ends at the border around another one."""
        self.p.setPen(_pen("#a0a0a0"))
        self.p.setBrush(pya.QBrush(pya.QColor(self.look.near)))
        self.p.drawRect(pya.QRectF(-2, 40.5, WIDE + 4, 50))
        self.metal(-2, 53.5, WIDE + 4, 13)
        self.held((12.5, -3), (12.5, 24.5), (30.5, 24.5), (30.5, 40.5),
                  (43.5, 40.5), (43.5, 11.5), (25.5, 11.5), (25.5, -3))

    def via(self):
        """The same wire goes on in the layer above, across the other one."""
        self.metal(-2, 46.5, WIDE + 4, 13)
        self.metal(30.5, -3, 13, 30)
        self.held((30.5, 14.5), (43.5, 14.5), (43.5, HIGH + 3), (30.5, HIGH + 3))
        self.cut(33, 17, 8)

    def mark(self):
        """A piece too close to its neighbor, and the frame with its tab."""
        self.metal(-2, 25.5, 32, 34)
        self.held((37.5, 25.5), (WIDE + 3, 25.5), (WIDE + 3, 59.5), (37.5, 59.5))
        self.p.fillRect(pya.QRectF(30, 22, 7.5, 41), _color(self.look.red, 70))
        self.box(27.5, 21.5, 13, 42, self.look.red, None, 1.4)
        self.p.fillRect(pya.QRectF(22, 12, 24, 10), pya.QColor(self.look.red))
        for x in (28, 34, 40):
            self.p.fillRect(pya.QRectF(x - 1.25, 15.75, 2.5, 2.5), pya.QColor("#ffffff"))

    def check(self):
        """A row of the list, and the place that it stands for."""
        self.metal(-2, 11.5, 28, 13)
        self.metal(32.5, 11.5, 46, 13)
        self.box(21.5, 6.5, 15, 23, self.look.red, None, 1.4)
        self.line(0, 40.5, WIDE, 40.5, self.look.rim)
        for k, wide in enumerate((38, 46, 32)):
            y = 46 + 10 * k
            if k == 1:
                self.p.fillRect(pya.QRectF(4, y - 2, WIDE - 9, 9), pya.QColor(self.look.accent))
            self.p.fillRect(pya.QRectF(8, y + 1.5, wide, 2), pya.QColor(self.look.paper if k == 1 else self.look.quiet))
        self.line(29, 54, 29, 34, self.look.accent, 1.4)
        self.held((25.5, 36), (32.5, 36), (29, 30))


def art(step, look):
    def draw(painter):
        painter.fillRect(pya.QRectF(0, 0, WIDE, HIGH), pya.QColor(look.paper))
        getattr(_Art(painter, look), step)()
    return picture(WIDE, HIGH, draw)


def _dots(done, look):
    def draw(painter):
        for k in range(len(STEPS)):
            color = look.accent if k < done else look.quiet
            painter.setPen(_pen(color))
            painter.setBrush(pya.QBrush(pya.QColor(color)) if k < done else pya.QBrush())
            painter.drawRect(pya.QRectF(11 * k + .5, 3.5, 5, 5))
    return picture(60, 12, draw)


def _cross(look):
    def draw(painter):
        painter.setPen(_pen(look.quiet, 1.2))
        painter.drawLine(pya.QPointF(2, 2), pya.QPointF(10, 10))
        painter.drawLine(pya.QPointF(10, 2), pya.QPointF(2, 10))
    return picture(12, 12, draw)


class Card:
    """The card. It lies on the canvas and ends with it."""
    def __init__(self, view, canvas, skip, close, words):
        self.view, self.canvas, self.words = view, canvas, words
        self.shown = self.corner = self.size = None
        self.frame = frame = pya.QFrame(canvas)
        frame.objectName = "penguin_tour"
        row = pya.QHBoxLayout(frame)
        row.setContentsMargins(1, 1, 10, 1)
        row.setSpacing(11)
        self.art = pya.QLabel(frame)
        self.art.objectName = "art"
        self.art.setFixedWidth(WIDE + 1)
        self.art.alignment = pya.Qt.AlignLeft | pya.Qt.AlignVCenter
        row.addWidget(self.art)
        column = pya.QVBoxLayout()
        column.setContentsMargins(0, 7, 0, 7)
        column.setSpacing(4)
        top = pya.QHBoxLayout()
        top.setSpacing(8)
        self.dots = pya.QLabel(frame)
        self.dots.setFixedSize(60, 12)
        self.skip, self.close = self._button(skip), self._button(close)
        self.skip.text = words("skip")
        self.skip.toolButtonStyle = qt.ToolButtonTextOnly
        self.close.toolTip = words("close.tip")
        self.close.setFixedSize(20, 18)
        self.close.iconSize = pya.QSize(12, 12)
        top.addWidget(self.dots)
        top.addStretch(1)
        top.addWidget(self.skip)
        top.addWidget(self.close)
        self.text = pya.QLabel(frame)
        self.text.textFormat = qt.PlainText
        column.addLayout(top)
        column.addWidget(self.text)
        column.addStretch(1)
        row.addLayout(column)
        for widget in (frame, self.art, self.dots, self.text):
            widget.setMouseTracking(True)  # A motion goes on to the canvas below, also without a button.

    def _button(self, run):
        button = pya.QToolButton(self.frame)
        button.focusPolicy = qt.NoFocus  # The keys stay with the canvas.
        button.clicked += lambda *_: run()
        return button

    def show(self, step, done, avoid=(), devices=()):
        """``avoid`` has the places on the canvas that the hand needs, as rectangles in pixels.

        A new step also leaves the ``devices`` free if it can. A zoom or a pan does not ask for that.
        """
        look = Look(dimension.light(self.view))
        state = step, done, look.light
        if state != self.shown:
            self.shown = state
            self.frame.styleSheet = (
                f"QFrame#penguin_tour {{ background: {look.face}; border: 1px solid {look.rim}; }}"
                f"QLabel {{ background: transparent; border: none; color: {look.text}; font-size: 13px; }}"
                f"QLabel#art {{ background: {look.paper}; border-right: 1px solid {look.rim}; }}"
                f"QToolButton {{ background: transparent; border: none; color: {look.quiet}; font-size: 12px; padding: 1px 3px; }}"
                f"QToolButton:hover {{ color: {look.accent}; }}")
            self.art.setPixmap(art(step, look))
            self.dots.setPixmap(_dots(done, look))
            self.close.icon = pya.QIcon(_cross(look))
            sizes = []
            self.text.setMinimumSize(0, 0)  # The hint is never below it.
            for name in STEPS:  # One size for all steps, so that the card and its buttons stay where they are.
                self.text.text = self.words(name)
                self.text.ensurePolished()
                sizes.append(self.text.sizeHint())
            self.text.setFixedSize(max(s.width for s in sizes) + 2, max(s.height for s in sizes))
            self.text.text = self.words(step)
            self.frame.adjustSize()
            self.size = None
        self._settle(avoid, devices)

    def _settle(self, avoid, devices):
        """The corner stays until something needs its place. The lower left one has KLayout's scale, the upper left one its fields."""
        w, h = self.frame.width, self.frame.height
        right, low = self.canvas.width - w - GAP, self.canvas.height - h - GAP
        corners = [(right, low), (right, GAP), (GAP, low - 30)]
        fits = lambda rects: [k for k, (x, y) in enumerate(corners)
                              if not any(pya.QRect(x, y, w, h).intersects(r) for r in rects)]
        free, size = fits(avoid), (self.canvas.width, self.canvas.height)
        if size != self.size or self.corner not in free:
            best = [k for k in fits(list(devices)) if k in free] or free or [self.corner or 0]
            self.corner = self.corner if self.corner in best else best[0]
            self.size = size
        x, y = corners[self.corner]
        if (self.frame.x, self.frame.y) != (x, y):
            self.frame.move(x, y)
        if self.frame.isHidden():
            self.frame.show()
            self.frame.raise_()

    def hide(self):
        self.frame.hide()

    def destroy(self):
        if not self.frame._destroyed():
            self.frame.hide()
            self.frame.deleteLater()


class Mark:
    """The frame around the one thing to touch next: a button, a row of a list, or a spot on the canvas."""
    def __init__(self):
        self.label = self.state = None

    def show(self, parent, x, y, w, h, light, halo=False):
        """In pixels of ``parent``. On the canvas a ``halo`` keeps it visible on every layer."""
        state = parent, w, h, light
        if self.label is None or self.label._destroyed() or state != self.state:
            self.hide()
            self.state, look = state, Look(light)
            self.label = label = pya.QLabel(parent)
            label.objectName = "penguin_tour_mark"
            label.setAttribute(qt.WA_TransparentForMouseEvents, True)
            label.setFixedSize(w, h)

            def draw(painter):
                edge = 2 if halo else 1  # A row of a list has no room for more.
                for color, width in ((look.paper, 4), (look.accent, 2))[not halo:]:
                    painter.setPen(_pen(color, width))
                    painter.drawRect(pya.QRectF(edge, edge, w - 2 * edge, h - 2 * edge))
            label.setPixmap(picture(w, h, draw))
        if (self.label.x, self.label.y) != (x, y):
            self.label.move(x, y)
        if self.label.isHidden():
            self.label.show()
            self.label.raise_()

    def hide(self):
        if self.label is not None and not self.label._destroyed():
            self.label.hide()
            self.label.deleteLater()
        self.label = self.state = None
