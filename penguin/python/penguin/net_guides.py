# SPDX-License-Identifier: GPL-3.0-or-later
"""Show what the net of a native Path still has to reach.

Display only. The electrical state is the one of the click check. Metal without
a net gives no target: nothing is guessed.
"""
from typing import NamedTuple

from . import air_lines, guidance, ratsnest, ui, wording
from .tech import pya

LIMIT = 400  # Outlines. The nearest ones win, so a supply net stays responsive.
DASHED = 2


class Target(NamedTuple):
    layer: str
    polygon: pya.Polygon
    box: pya.Box


def net_at(state, layer, point):
    """Exactly one known owner of the metal under the start, or nothing."""
    owners = state.probe(layer, point) if layer in state._conductors else ()
    return next(iter(owners)) if len(owners) == 1 else None


def _outline(state, key):
    """All routing metal. What to show is more than where to land."""
    net = state._circuit.net_by_cluster_id(key)
    return [(k, p) for k in state.tech.routing
            for p in state._ext.shapes_of_net(net, state._conductors[k], True).each_merged()] or air_lines.metal(state, key)


def ends(state, name, joined, layer):
    """Where the wire on this layer can finish."""
    result = [Target(k, p, p.bbox()) for key in state._groups.get(name, {})
              if key not in joined and state._owners[key] == {name} for k, p in air_lines.metal(state, key, layer)]
    return result + _bare(state, name)


def _bare(state, name):
    """Terminals without metal."""
    return [Target(a.layer, pya.Polygon(pya.Box(a.point, a.point)), pya.Box(a.point, a.point))
            for a in state._missing if name in (a.net, a.other)]


def metal(state, name, joined, near):
    """Connected and open metal of the net, and terminals without metal."""
    result = [], []
    for key in state._groups.get(name, {}):
        if state._owners[key] == {name}:
            result[key not in joined].extend(Target(k, p, p.bbox()) for k, p in _outline(state, key))
    at = pya.Box(near, near)
    for side in result:
        side.sort(key=lambda t: air_lines.gap(t.box, at))
    result[1].extend(_bare(state, name))
    return result


class NetGuides:
    """Owned by the stock preview."""

    def __init__(self, hooks):
        self.hooks, self.panel = hooks, hooks.panel
        self.marks, self.line = [], []
        self.text = ""
        self.key = self.state = self.name = self.open = self.seen = None
        self.connected = self.joined = self.ends = self.tip = None

    def clear(self):
        self.panel.clear(self.marks)
        self.panel.clear(self.line)
        if self.name is not None:
            self.panel.emphasize()
        self.text = ""
        self.key = self.state = self.name = self.open = self.seen = None
        self.connected = self.joined = self.ends = self.tip = None

    def _state(self):
        ed, work = self.hooks.ed, self.hooks.work
        return work if ed.dirty or work is not None and work.whole is ed.base else ed.base

    def drawing(self, layer, path, polygon):
        """After each native preview of the Path in progress."""
        points = list(path.each_point()) if path is not None else []
        if not points or self.hooks.ed.view.get_config("combine-mode") not in ("", "add"):
            self.clear()
            return
        state, start = self._state(), points[0]
        if state is not self.state or self.key != (layer, start):
            self.clear()
            self.state, self.key = state, (layer, start)
            self.name = net_at(state, layer, start)
            if self.name is not None:
                self.panel.emphasize(state.names or {self.name})
        if self.name is None:
            return
        legs = [] if polygon is None or not polygon.area() else [{layer: pya.Region(polygon)}]
        joined = guidance.reached(state, self.name, (layer, start), legs)
        if joined != self.joined:
            # What the wire touches now can already decide a MOS. The rest follows at once.
            self.joined, seen = joined, state.joined(joined)
            self.seen, net = seen, seen.name or self.name
            self.connected, self.open = metal(seen, net, joined, start)
            self.ends = ends(seen, net, joined, layer)
            self._paint()
        self._guide(points[-1])

    def _paint(self):
        """Details only. Connected: solid blue outline. Open: dashed teal. Thin and empty."""
        self.panel.clear(self.marks)
        if not self.panel.details.checked:
            return
        for target in self.connected[:LIMIT]:
            self._mark(self.marks, target.polygon, ui.BLUE)
        for target in self.open[:LIMIT]:
            shape = target.polygon if target.box.width() and target.box.height() else (
                target.box.enlarged(20 * self.state.grid))
            self._mark(self.marks, shape, ui.TEAL, DASHED)

    def repaint(self):
        if self.joined is not None:
            self._paint()

    def repaint_line(self):
        if self.tip is None or not self.panel.lines_on.checked or self.state is not self._state():
            self.panel.clear(self.line)
        elif not self.line:
            self._guide(self.tip)

    def _guide(self, tip):
        self.tip = tip
        self.panel.clear(self.line)
        state, net = self.seen, self.seen.name or self.name
        name = " / ".join(sorted(state.names)) or net
        details = self.panel.details.checked
        self.text = ""
        if not self.open:
            self.text = details and wording.pick(f"{name} · 未接続の相手なし", f"{name} · nothing open") or ""
            return
        distance, at, target = air_lines.nearest(self.ends, pya.Polygon(pya.Box(tip, tip)))
        layer = target.layer
        if self.panel.lines_on.checked and at != tip:
            at = air_lines.inward(target.polygon, at, tip, air_lines.half(self.state, layer))
            self.line.append(ratsnest.Line(self.hooks.ed.view, pya.Edge(tip, at).to_dtype(self.state.dbu),
                                           ratsnest.GUIDE))
        um = f"{distance * self.state.dbu:.4g} µm"
        if details:
            pieces = state.pieces if state.tied else state._groups.get(net, ())
            parts = len({key for key in pieces if state._owners[key] == {net}} - self.joined) + sum(
                net in (a.net, a.other) for a in state._missing)
            self.text = wording.pick(f"{name} · 未接続 {parts} · 最寄り {layer} {um}",
                                     f"{name} · {parts} open · nearest {layer} {um}")

    def _mark(self, items, shape, color, style=0):
        marker = pya.Marker(self.hooks.ed.view)
        marker.color, marker.line_width, marker.line_style = color, 1, style
        marker.dither_pattern, marker.vertex_size = 1, 0  # Hollow, without corners.
        marker.set(shape.to_dtype(self.state.dbu))
        items.append(marker)
