# SPDX-License-Identifier: GPL-3.0-or-later
"""Widen a selection along the wires that are connected to it.

Wires here are whole shapes, not segments. A place where two shapes meet is a
branch when metal leaves it in three or more directions.
"""
from collections import deque

import pya

from . import keys, overlap, schematic
from .wording import pick

LIMIT = 20000  # Shapes on the wiring layers of one cell
RUN, ROUTE, NET = range(1, 4)


def _name(stage):
    return {RUN: pick("分岐か端子までの 1 本", "one run up to a branch or terminal"),
            ROUTE: pick("端子から端子まで", "from terminal to terminal"),
            NET: pick("つながっている配線の全部", "all connected wires")}[stage]


def _is_terminal(anchor):
    return (anchor.label and anchor.label != "wire"
            and not any(part.startswith("label.") for part in anchor.label.split("/")))


def _width(shape):
    if shape.is_path():
        return shape.path_width
    polygon = shape.polygon
    half = polygon.perimeter() / 2
    # Exact for a rectangle and close for a bent wire: area w·l, half perimeter w+l.
    return max(1, round((half - max(0, half * half - 4 * polygon.area()) ** .5) / 2))


class Wires:
    """The wires of one cell. Metal in placed cells, and pads of ports are not included."""

    def __init__(self, ed):
        self.ed, self.base = ed, ed.base
        tech, layout = self.base.tech, ed.top.layout()
        landings = [[name for name, _ in stack] for stack in tech.landings.values()]
        self.metals = set(tech.routing)
        self.cuts = {name for stack in landings for name in stack if name not in self.metals}
        self.stacks = {cut: {name for stack in landings if cut in stack for name in stack} - {cut}
                       for cut in self.cuts}
        self.numbers = {layout.find_layer(*tech.layers[name]): name for name in self.metals | self.cuts}
        self.numbers.pop(None, None)
        self.indices = {name: number for number, name in self.numbers.items()}
        # Poly over diffusion and its contacts belong to a hand-drawn device.
        self.active = pya.Region()
        for name in ("AN", "AP"):
            if name in self.base.layers:
                self.active += self.base.layers[name]
        self.terminals = [a for a in self.base.anchors if _is_terminal(a)]
        self._owned, self._near = {}, {}

    def refusal(self, layer, shape):
        """Why this shape of the cell is not a wire."""
        if layer not in self.metals | self.cuts or not (shape.is_box() or shape.is_path() or shape.is_polygon()):
            return pick("配線とビアだけを広げられます", "Only wires and vias can be widened")
        if shape.property(schematic._ID) is not None:
            return pick("端子のパッドです。つながる配線を選んでください", "This is a port pad. Select the wire on it")
        if (layer in ("GC", "CO") and not self.active.is_empty()
                and not (pya.Region(shape.polygon) & self.active).is_empty()):
            return pick("手描きの素子の一部です。配線を選んでください", "This belongs to a drawn device. Select a wire")
        return ""

    def key(self, layer, shape):
        return layer, shape.polygon.to_s(), shape.prop_id, hash(shape)

    def owned(self, layer, shape):
        key = self.key(layer, shape)
        if key not in self._owned:
            self._owned[key] = not self.refusal(layer, shape)
        return self._owned[key]

    def touching(self, layer, region_box, polygon):
        number = self.indices.get(layer)
        if number is None:
            return
        for shape in self.ed.top.shapes(number).each_touching(region_box):
            if self.owned(layer, shape) and shape.polygon.touches(polygon):
                yield layer, shape

    def cluster(self, layer, shape):
        return self.base._cluster(layer, shape.polygon.point_hull(0))

    def net(self, layer, shape):
        """The single net of a wire, or the reason not to follow it."""
        cluster = self.cluster(layer, shape)
        names = set(self.base._owners.get(cluster, ()))
        unknown = {a.net for a in self.base.unknown_labels if self.base._cluster(a.layer, a.point) == cluster}
        if cluster is None or not names | unknown:
            raise NoNet(pick("どのネットにもつながっていない配線です。広げる先を決められません",
                             "This wire has no net. It is not clear how far to follow it"))
        if len(names | unknown) > 1 or unknown:
            text = ", ".join(sorted(names | unknown))
            raise NoNet(pick(f"短絡しています（{text}）。先に短絡を直してください",
                             f"Shorted: {text}. Repair the short first"))
        return cluster, *names

    def passes(self, layer, one, other):
        """(no terminal here, no branch or via here)"""
        width = max(_width(one), _width(other))
        a, b = pya.Region(one.polygon), pya.Region(other.polygon)
        # Butting ends share an edge, not an area.
        patch = ((a.sized(1) & b) + (b.sized(1) & a)).merged()
        core = patch.sized(width)
        window = pya.Region(core.bbox().enlarged(width))
        # Terminal metal is in another cell and is met where its anchor is.
        for a in self.terminals:
            if a.layer == layer and patch.bbox().enlarged(width).contains(a.point):
                if not core.interacting(pya.Region(pya.Box(a.point, a.point).enlarged(1))).is_empty():
                    return False, False
        arms = 0
        joined = pya.Region()
        near = patch.sized(width // 2)
        for _, shape in self.touching(layer, near.bbox(), pya.Polygon(near.bbox())):
            if not (pya.Region(shape.polygon) & near).is_empty():
                joined.insert(shape.polygon)
        rim = window.edges()
        for piece in ((joined.merged() & window) - core).each_merged():
            piece = pya.Region(piece)
            arms += not piece.interacting(rim).is_empty() and not piece.interacting(core).is_empty()
        for cut in self.cuts:
            if layer in self.stacks[cut] and any(True for _ in self.touching(cut, core.bbox(),
                                                                            pya.Polygon(core.bbox()))):
                arms += 1
        return True, arms <= 2

    def _on_terminal(self, one, other):
        """A via that sits right on a terminal is where the wire of that layer ends."""
        cut, metal = (one, other) if one[0] in self.cuts else (other, one)
        return any(a.layer == metal[0] and cut[1].polygon.inside(a.point) for a in self.terminals)

    def neighbors(self, layer, shape):
        polygon, key = shape.polygon, self.key(layer, shape)
        for item in self.touching(layer, polygon.bbox(), polygon):
            if self.key(*item) != key:
                yield item
        for other in self.stacks[layer] if layer in self.cuts else [c for c in self.cuts if layer in self.stacks[c]]:
            yield from self.touching(other, polygon.bbox(), polygon)

    def expand(self, seeds, stage):
        for layer, shape in seeds:
            if reason := self.refusal(layer, shape):
                raise ValueError(reason)
        clusters = {self.net(*seed)[0] for seed in seeds}
        found = {self.key(*seed): seed for seed in seeds}
        if stage == NET:
            for layer in sorted(self.indices):
                for shape in self.ed.top.shapes(self.indices[layer]).each():
                    if self.owned(layer, shape) and self.cluster(layer, shape) in clusters:
                        found.setdefault(self.key(layer, shape), (layer, shape))
            return found
        queue = deque(seeds)
        while queue:
            layer, shape = queue.popleft()
            for other in self.neighbors(layer, shape):
                key = self.key(*other)
                if key in found:
                    continue
                if other[0] != layer:
                    if stage == RUN or self._on_terminal((layer, shape), other):
                        continue
                elif layer in self.metals:
                    open_end, single = self.passes(layer, shape, other[1])
                    if not open_end or (stage == RUN and not single):
                        continue
                found[key] = other
                queue.append(other)
        return found


class NoNet(ValueError):
    """The metal has no net or several, so nobody can say how far a wire goes."""


class Expander:
    def __init__(self, panel):
        self.panel = panel
        self.last = None  # View, seeds, stage and the selection that resulted
        self.actions = []
        for name, title, key, run in (
                ("penguin_expand", pick("つながる配線へ広げる", "Expand to Connected Wires"), "U", self.widen),
                ("penguin_delete_route", pick("この配線を消す（端子から端子まで）", "Delete Wire Between Terminals"),
                 "Shift+Del", self.delete)):
            action = pya.Action()
            action.title = title
            action.on_triggered = lambda *_, run=run: panel.call(run)
            keys.insert("edit_menu.selection_menu.end", name, action, key)
            self.actions.append(action)

    def _start(self):
        ed = self.panel.require()
        view = ed.view
        if view.is_transacting() or view.mode_name() != "select":
            raise ValueError(pick("Select ツールに切り替えて、配線を選んでください", "Switch to Select and select a wire"))
        ed.fresh()
        if ed.dirty:
            self.panel.refresh(for_display=True)
        if ed.dirty:
            raise ValueError(pick("レイアウトを読み直せません。先に表示中の問題を直してください",
                                  "Repair the layout before following wires"))
        paths = view.object_selection
        if not paths:
            raise ValueError(pick("配線を 1 つ選んでから押してください", "Select a wire first"))
        wires = Wires(ed)
        if sum(ed.top.shapes(i).size() for i in wires.numbers) > LIMIT:
            raise ValueError(pick("配線が多すぎて調べられません", "Too many wires to follow"))
        seeds = []
        for path in paths:
            if (path.is_cell_inst() or path.path_length() or path.top != ed.top.cell_index()
                    or path.cv_index != view.active_cellview_index):
                raise ValueError(pick("素子やセルの中の金属は広げられません。配線を選んでください",
                                      "Metal inside a device or cell cannot be widened. Select a wire"))
            seeds.append((wires.numbers.get(path.layer), path.shape))
        return ed, wires, seeds

    def _select(self, ed, wires, found, text):
        paths = []
        for layer, shape in found.values():
            path = pya.ObjectInstPath()
            path.cv_index, path.top = ed.view.active_cellview_index, ed.top.cell_index()
            path.layer, path.shape = wires.indices[layer], shape
            paths.append(path)
        ed.view.clear_selection()
        ed.view.object_selection = paths
        self.panel.selection_changed()
        shown = overlap.visible_layers(ed.view, ed.view.active_cellview_index)
        count = {}
        for layer, _ in found.values():
            count[layer] = count.get(layer, 0) + 1
        parts = [f"{k} × {n}" + ("" if wires.indices[k] in shown else pick("（非表示）", " (hidden)"))
                 for k, n in sorted(count.items())]
        self.panel.say(f"{text} · " + " · ".join(parts))

    def widen(self):
        ed, wires, seeds = self._start()
        current = {wires.key(*seed) for seed in seeds}
        everything, stage = seeds, 0
        if self.last and self.last[0] == ed.view and self.last[3] == current:
            _, keys, stage, _ = self.last
            # The seeds are part of what is selected now.
            seeds = [seed for seed in seeds if wires.key(*seed) in keys]
        keys = {wires.key(*seed) for seed in seeds}
        names = sorted({wires.net(*seed)[1] for seed in seeds})
        while stage < NET:
            stage += 1
            found = wires.expand(seeds, stage)
            # A press that changes nothing would look like a dead key.
            if found.keys() - current:
                break
        else:
            self.panel.say(", ".join(names) + " · " + pick("これ以上つながる配線はありません", "No more connected wires"))
            return
        self.last = ed.view, keys, stage, set(found) | current
        for seed in everything:
            found.setdefault(wires.key(*seed), seed)
        self._select(ed, wires, found, ", ".join(names) + " · " + _name(stage))

    def delete(self):
        ed, wires, seeds = self._start()
        for seed in seeds:
            if reason := wires.refusal(*seed):
                raise ValueError(reason)
        try:
            title = ", ".join(sorted({wires.net(*seed)[1] for seed in seeds}))
            found, text = wires.expand(seeds, ROUTE), f"{title} · {_name(ROUTE)}"
        except NoNet:
            # Removing one of the wires is how a short is repaired.
            title = text = pick("選んだ配線だけ", "Only the selected wire")
            found = {wires.key(*seed): seed for seed in seeds}
        self._select(ed, wires, found, text)
        self.last = None

        def size():
            return sum(ed.top.shapes(i).size() for i in wires.numbers)

        before = size()
        # The native command keeps its own checks, rejection and undo step.
        self.panel.window.call_menu("cm_delete")
        if size() < before:
            self.panel.say(title + pick(f" · 配線を消しました（図形 {len(found)} 個）· Ctrl+Z で戻せます",
                                                   f" · Deleted {len(found)} wire shapes · Ctrl+Z restores them"))


expander = None


def install(panel):
    global expander
    if expander is None:
        expander = Expander(panel)
