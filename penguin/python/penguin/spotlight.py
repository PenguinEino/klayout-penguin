# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep one area of the canvas bright and dim everything else.

Shared by the placeable area, the net highlight and the selected verification result. It is a state of the
canvas only: no layer property, configuration, layout or undo record changes.
Markers, rulers and rubber bands are painted on top and stay bright.
"""
from . import dimension, wording
from .tech import pya

# The last one that is on wins, so a drawing covers a net highlight and a result.
ORDER = "net", "result", "place"


def available():
    """Older native overlays cannot dim. Outlines still work there."""
    return hasattr(pya.LayoutView, "set_spotlight")


def _veil(view):
    """Blend towards a gray that differs from both the shapes and the background."""
    return 0x000000 if dimension.light(view) else 0x808080


class Spotlight:
    def __init__(self):
        self.areas = {}

    def show(self, name, view, lit, percent):
        """Give ``name`` a bright area as micron polygons."""
        old = self.areas.get(name)
        if old and old[0] != view:
            self.clear(name)
        self.areas[name] = view, lit, percent
        self._apply(view)

    def clear(self, name):
        area = self.areas.pop(name, None)
        if area:
            self._apply(area[0])

    def _apply(self, view):
        if view._destroyed() or not available():
            return
        area = next((self.areas[n] for n in reversed(ORDER)
                     if n in self.areas and self.areas[n][0] == view), None)
        if area:
            view.set_spotlight(area[1], _veil(view), area[2])
        else:
            view.set_spotlight([], 0, 0)


def hint(view):
    return "" if available() else wording.pick("暗くする表示には再ビルドが必要", "Rebuild to dim the canvas")
