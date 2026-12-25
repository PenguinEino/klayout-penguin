# SPDX-License-Identifier: GPL-3.0-or-later
"""How the places look where a Path, Box or Polygon in work cannot go.

The gray itself is a spotlight of the canvas. Lines lie on a transparent sheet
above it, below the open connections and the marks of the pointer.
Display only: it never decides where something goes.

Set LOOK to SOLID, RIM or HATCH to change the appearance.
"""
import math
from typing import NamedTuple

from . import dimension, ratsnest
from .tech import pya


class Look(NamedTuple):
    """Sizes in pixels at every zoom, for a screen of scale 1. Retina has twice as many."""
    veil: int            # Strength of the gray in percent.
    line: int = 0        # Color of the lines,
    paper: int = 0       # and on a light canvas.
    rim: float = 0       # Opacity of the line along the border, 0 for none.
    hatch: float = 0     # Opacity of the diagonal lines, 0 for none.
    pitch: float = 10    # Distance of the diagonal lines along x.


SOLID = Look(42)
RIM = Look(36, 0xD0D0D0, 0x505050, rim=.75)
HATCH = Look(18, 0xB9A6FF, 0x5B45B0, rim=.8, hatch=.4)
LOOK = RIM


def _outline(poly, trans, height, shift):
    """A closed path in pixels. Straight sides lie on whole pixels, as the gray does."""
    result = pya.QPainterPath()
    # Holes too. The path fills by the odd-even rule.
    poly = trans * poly
    for points in [poly.each_point_hull()] + [poly.each_point_hole(i) for i in range(poly.holes())]:
        points = [(p.x, p.y) for p in points]
        placed = []
        (ax, ay), (x, y) = points[-2:]
        for bx, by in points:
            # The ends of an upright or level side.
            u = round(x) if abs(ax - x) < 1e-6 or abs(bx - x) < 1e-6 else x
            v = round(y) if abs(ay - y) < 1e-6 or abs(by - y) < 1e-6 else y
            placed.append(pya.QPointF(u + shift, height - v - shift))
            ax, ay, x, y = x, y, bx, by
        result.addPolygon(pya.QPolygonF(placed))
        result.closeSubpath()
    return result


class _Sheet(ratsnest._Sheet):
    """The lines of one view. Painted once, then copied until the area or the view changes."""

    def __init__(self, view, parent):
        self.borders = self.bodies = ()
        self.key = self.image = None
        super().__init__(view, parent)  # It goes below every other sheet.

    def show_area(self, borders, bodies):
        # The image has the size of the canvas, 11 MB on Retina. Nothing keeps it between two drawings.
        self.borders, self.bodies, self.key, self.image = borders, bodies, None, None
        self.update()

    def _paint(self):
        view = self.view
        if view._destroyed() or not self.borders or not self.width or not (LOOK.rim or LOOK.hatch):
            return
        ratio = view.viewport_width() / self.width
        key = str(view.viewport_trans()), self.width, self.height, ratio, LOOK, dimension.light(view)
        if key != self.key:
            self.image, self.key = self._render(view, ratio, key[-1]), key
        painter = pya.QPainter(self.asQPaintDevice())
        try:
            painter.scale(1 / ratio, 1 / ratio)
            painter.drawImage(pya.QPoint(0, 0), self.image)
        finally:
            painter.end()

    def _render(self, view, ratio, light):
        width, height = round(self.width * ratio), round(self.height * ratio)
        image = pya.QImage(width, height, pya.QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        trans, seen = view.viewport_trans(), pya.DBox(-8, -8, width + 8, height + 8)
        value, thick = LOOK.paper if light else LOOK.line, max(1, round(ratio))

        def pen(opacity):
            result = pya.QPen(pya.QColor(value >> 16 & 255, value >> 8 & 255, value & 255, round(255 * opacity)))
            result.setWidthF(thick)
            return result

        painter = pya.QPainter(image)
        try:
            painter.setRenderHint(pya.QPainter.Antialiasing, True)
            if LOOK.hatch:
                clip = pya.QPainterPath()
                for poly in self.bodies:
                    if (trans * poly.bbox()).touches(seen):
                        clip.addPath(_outline(poly, trans, height, 0))
                painter.setClipPath(clip)
                painter.setPen(pen(LOOK.hatch))
                step = LOOK.pitch * ratio
                # Fixed to the drawing, so that panning does not move the lines over the metal.
                first = (trans.disp.x + trans.disp.y) % step - step
                for k in range(math.ceil((width + height - first) / step) + 1):
                    x = first + k * step
                    painter.drawLine(pya.QPointF(x, height), pya.QPointF(x - height, 0))
                painter.setClipping(False)
            if LOOK.rim:
                painter.setPen(pen(LOOK.rim))
                painter.setBrush(pya.QBrush())
                for poly in self.borders:
                    if (trans * poly.bbox()).touches(seen):
                        painter.drawPath(_outline(poly, trans, height, thick % 2 / 2))
        finally:
            painter.end()
        return image


class Lines:
    """The sheet for the view of the current drawing."""

    def __init__(self):
        self.sheet, self.sheets = None, []

    def show(self, view, area, dbu):
        if not (LOOK.rim or LOOK.hatch):
            self.clear()
            return
        sheet = ratsnest.sheet_of(view, _Sheet, self.sheets)
        if sheet is not self.sheet:
            self.clear()
            self.sheet = sheet
        if sheet is None:
            return
        if not sheet.borders:
            sheet.lower()  # Below the open connections, which can be younger.
        bodies = pya.Region(area.window) - area.lit() if LOOK.hatch else pya.Region()
        sheet.show_area([p.to_dtype(dbu) for p in area.closed.each()], [p.to_dtype(dbu) for p in bodies.each()])

    def clear(self):
        if self.sheet is not None and not self.sheet._destroyed() and self.sheet.borders:
            self.sheet.show_area((), ())
