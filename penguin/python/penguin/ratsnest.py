#  This file follows parts of KiCad, a free EDA CAD application.
#
#  Copyright (C) 2013 CERN (ratsnest_view_item.cpp)
#  Copyright (C) 2013-2016 CERN (pns_kicad_iface.cpp, kicad_vert.glsl)
#  Copyright The KiCad Developers, see AUTHORS.txt for contributors.
#  @author Maciej Suminski <maciej.suminski@cern.ch>
#  @author Tomasz Wlostowski <tomasz.wlostowski@cern.ch>
#
#  This program is free software: you can redistribute it and/or modify it
#  under the terms of the GNU General Public License as published by the
#  Free Software Foundation, either version 3 of the License, or (at your
#  option) any later version.
#
#  This program is distributed in the hope that it will be useful, but
#  WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
#  General Public License for more details.
#
#  You should have received a copy of the GNU General Public License along
#  with this program.  If not, see <http://www.gnu.org/licenses/>.
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  Modified for the Penguin KLayout fork, 2026-12-24 and 2026-12-25.
#  KiCad 10.0.8, https://gitlab.com/kicad/code/kicad
#  commit e432beac2668303194ba2040274f9e5efe773fc0
#  Adapted from ViewDraw in pcbnew/ratsnest/ratsnest_view_item.cpp and
#  computeLineCoords in common/gal/shaders/kicad_vert.glsl, both version 2 or
#  later, and DisplayRatline in pcbnew/router/pns_kicad_iface.cpp, version 3 or
#  later. Only the choice of color, opacity, brightness and line width.
#  Rewritten in Python for a Qt widget over the canvas of KLayout, with higher
#  opacities and twice the width.
"""Draw open connections like KiCad does: thin, sharp and translucent.

A pya.Marker is opaque, so a heap of lines hides the layout. The lines are painted on one
transparent widget on top of the canvas instead. Colors and levels follow KiCad 10.0.8, ViewDraw in
pcbnew/ratsnest/ratsnest_view_item.cpp and DisplayRatline in pcbnew/router/pns_kicad_iface.cpp.
The width follows computeLineCoords in common/gal/shaders/kicad_vert.glsl: whole pixels of the
screen, at least one, and ends on the pixel grid. Smoothing would only blur the sides. The width is
twice that of KiCad, chosen by the owner on a Retina screen. Display only.
"""
import math
import traceback

from . import dimension
from .dimension import canvas
from .tech import pya

COLOR = 0x00F8FF
WIDTH = 1.0     # At every zoom, for a screen of scale 1. That is 2 pixels on Retina. KiCad has 0.5.
_FRAME = 4      # Pixels from the center. A frame for a line that is too short to be seen, at least this large.
# Opacity and how far the color goes towards white on a dark canvas, or black on a light one.
# KiCad has the opacities in brackets. Such a line is lost between the grid and the patterns
# of KLayout, so they are higher here.
REST = 0.7, 0.0         # (0.35)
GUIDE = 1.0, 0.5        # (0.75) From the end of the wire in work to its target.
ACTIVE = 0.9, 0.5       # (0.65) Lines of the metal that is moving.
LIT = 0.9, 0.8          # (0.575) Other lines of the net in work, and of highlighted nets.
BACK = 0.35, 0.0        # (0.175) All others in the meantime. Half of REST, like there.
_LEVELS = BACK, REST, LIT, ACTIVE, GUIDE    # The brightest is painted last.


class _Sheet(pya.QWidget):
    """The lines of one view."""

    def __init__(self, view, parent):
        super().__init__(parent)
        self.view, self.canvas, self.lines = view, parent, []
        self.failed = False
        self.setAttribute(pya.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(pya.Qt.WA_NoSystemBackground, True)
        view.on_viewport_changed += self.follow
        self.follow()
        self.show()
        self.lower()  # Below the values and the coordinate fields.

    def follow(self, *_):
        if not self._destroyed():
            self.setGeometry(0, 0, self.canvas.width, self.canvas.height)
            self.update()

    def paintEvent(self, event):
        # An exception that leaves a virtual function of Qt ends KLayout.
        try:
            self._paint()
        except Exception:
            if not self.failed:
                self.failed = True
                traceback.print_exc()

    def _paint(self):
        view = self.view
        if view._destroyed() or not self.lines or not self.width:
            return
        light = dimension.light(view)
        # Everything below is in pixels of the screen, not in the larger units of Qt.
        ratio = view.viewport_width() / self.width
        height = round(self.height * ratio)
        frame = view.viewport_trans(), ratio, self.width, height
        # Cut far outside, so that rounding the cut end does not turn the visible part.
        area = pya.DBox(0, 0, self.width * ratio, height).enlarged(4000, 4000)
        painter = pya.QPainter(self.asQPaintDevice())
        try:
            painter.scale(1 / ratio, 1 / ratio)
            strokes = {level: [] for level in _LEVELS}
            for line in self.lines:
                strokes[line.level].extend(line.pixels(frame, area))
            for level, points in strokes.items():
                for color, mode in _passes(level, light) if points else ():
                    pen = pya.QPen(color)
                    pen.setWidthF(max(1, math.floor(WIDTH * ratio + 0.5)))
                    pen.setCosmetic(True)
                    painter.setPen(pen)
                    painter.setCompositionMode(mode)
                    painter.drawLines(points)
        finally:
            painter.end()


def _passes(level, light):
    """What to paint for one line.

    KiCad draws the lines on an empty transparent layer first. This squares their opacity, so
    the shapes below lose only opacity² of their light and the line adds its own. On a light
    canvas such a line would vanish, there it covers in the common way.
    """
    opacity, shift = level
    goal = 0 if light else 255
    color = [c + (goal - c) * shift for c in (COLOR >> 16 & 255, COLOR >> 8 & 255, COLOR & 255)]
    if light:
        return (pya.QColor(*map(round, color), round(255 * opacity)), pya.QPainter.CompositionMode_SourceOver),
    return ((pya.QColor(0, 0, 0, round(255 * opacity ** 2)), pya.QPainter.CompositionMode_SourceOver),
            (pya.QColor(*[round(c * opacity) for c in color]), pya.QPainter.CompositionMode_Plus))


_sheets = []
_waiting = []   # Lines of a view in a hidden tab, whose canvas cannot be found yet.


def _attach(*_):
    for line in list(_waiting):
        line._attach()


def _wait(line):
    window = pya.MainWindow.instance()
    if not _waiting and window is not None:  # None while KLayout ends.
        window.on_current_view_changed += _attach
    _waiting.append(line)
    line.view.on_viewport_changed += line._attach


def _ready(line):
    _waiting.remove(line)
    window = pya.MainWindow.instance()
    if not _waiting and window is not None:
        window.on_current_view_changed -= _attach
    if not line.view._destroyed():
        line.view.on_viewport_changed -= line._attach


def sheet_of(view, kind, sheets):
    """The one sheet of this kind in a view, or None while the view is hidden.

    Never make one per drawing or tab change. The canvas owns its sheets, and PYA keeps the Python
    side of an owned widget with everything it holds, even after _destroy(). Only the end of the view frees it.
    """
    sheets[:] = [s for s in sheets if not s._destroyed() and not s.view._destroyed()]
    found = next((s for s in sheets if s.view == view), None)
    if found is None:
        parent = canvas(view)
        if parent is None:
            return None
        found = kind(view, parent)
        sheets.append(found)
    return found


def _sheet(view):
    return sheet_of(view, _Sheet, _sheets)


class Line:
    """One open connection. Lives in a marker list like a pya.Marker."""
    color = COLOR
    line_style = 0
    line_width = WIDTH

    def __init__(self, view, shape, level=REST):
        # An edge, or a box around a place that lacks only a via.
        self.view, self.shape, self._level = view, shape, level
        self._frame = None
        self.alive = True
        self.sheet = None
        self._attach()
        if self.sheet is None:
            _wait(self)

    def _attach(self, *_):
        if self.view._destroyed():
            return
        self.sheet = _sheet(self.view)
        if self.sheet is not None:
            if self in _waiting:
                _ready(self)
            self.sheet.lines.append(self)
            self.sheet.update()

    @property
    def level(self):
        return self._level

    @level.setter
    def level(self, level):
        if level != self._level:
            self._level = level
            self._update()

    def _update(self):
        self._frame = None
        if self.sheet is not None and not self.sheet._destroyed():
            self.sheet.update()

    def pixels(self, frame, area):
        """Keep screen endpoints for the lines that stay put while another line moves."""
        if self._frame != frame:
            trans, ratio, _, height = frame
            points = []
            for edge in self.strokes(trans, ratio):
                e = edge.clipped(area)
                if e is not None:
                    points.append(pya.QPointF(round(e.x1), height - round(e.y1)))
                    points.append(pya.QPointF(round(e.x2), height - round(e.y2)))
            self._frame, self._points = frame, points
        return self._points

    def strokes(self, trans, ratio=1):
        shape = self.shape.transformed(trans)
        box = shape if isinstance(shape, pya.DBox) else shape.bbox()
        if shape is not box and shape.length() >= ratio:
            return shape,
        c, r = box.center(), _FRAME * ratio
        box += pya.DBox(c.x - r, c.y - r, c.x + r, c.y + r)
        return tuple(pya.DPolygon(box).each_edge())

    def _destroyed(self):
        return not self.alive

    def _destroy(self):
        if self.alive:
            self.alive = False
            if self.sheet is None:
                _ready(self)
            elif not self.sheet._destroyed():
                self.sheet.lines.remove(self)
                self.sheet.update()


def show(lines, view, wanted):
    """Make ``lines`` show the (shape, level) of ``wanted``. Most lines stay where they are at a motion."""
    if any(line._destroyed() or line.view != view for line in lines):
        for line in lines:
            line._destroy()
        lines.clear()
    while len(lines) > len(wanted):
        lines.pop()._destroy()
    for line, (shape, level) in zip(lines, wanted):
        if type(line.shape) is not type(shape) or line.shape != shape:
            line.shape = shape
            line._update()
        line.level = level
    lines += [Line(view, *item) for item in wanted[len(lines):]]
