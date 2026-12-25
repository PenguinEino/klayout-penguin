# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the devices that the drawn shapes form with the schematic.

Transistors are measured directly: a channel exists wherever the layers cross.
The official netlist is no measure for a single device, because the deck merges
parallel and series devices and one wrong net changes what it can merge.
"""
from collections import defaultdict
from typing import NamedTuple

from . import schematic
from .explain_layout import (GOLD, RED, Mark, Problem, Size, enclosing, listing, model_name, undo, words)
from .tech import pya
from .wording import say

_VALUES = {"W": ("幅 W", "width W", "µm"), "L": ("長さ L", "length L", "µm"), "A": ("面積", "area", "µm²")}


class _Found(NamedTuple):
    """One device that the official deck has extracted."""
    model: str
    values: dict
    points: tuple  # Every device that was merged into this one.
    scope: str
    cell: str


def _parameters(device):
    return {p.name.upper(): device.parameter(p.id()) for p in device.device_class().parameter_definitions()}


def _is_mos(d):
    return d.get("kind") in ("nmos", "pmos")


class Channels:
    """Transistors of one cell as its layers form them."""
    def __init__(self, check):
        self.check, self.terminals, self.dbu = check, check.terminals, check.top.layout().dbu
        self.found = []  # (model, polygon)
        self._index = pya.Shapes()
        self._ids = {}
        for model, region in (words().channels(check.layers) if words() else {}).items():
            for polygon in region.each_merged():
                number = pya.Layout.properties_id({1: len(self.found)})
                self._ids[number] = len(self.found)
                self._index.insert(polygon, number)
                self.found.append((model, polygon))
        # Say nothing about reviewed macros and about instances that are already reported.
        # Another size is measured here. Only another number of gates has no counterpart to measure.
        faults = [f for f in self.terminals.faults if not (f.kind == "stale" and f.label in self.terminals.resized)]
        faults.extend(self.terminals.recounted.values())
        broken = {f.label for f in faults}
        self._outside = [scope.trans * scope.cell.bbox() for scope in self.terminals.scopes.values() if scope.fixed]
        self._outside += [f.box for f in faults if not f.kind.startswith("port")]
        self._outside += [self.terminals.boxes[label] for label in broken & self.terminals.boxes.keys()]
        self.devices, self.sites, self.owners = {}, {}, defaultdict(set)
        for label, (d, trans) in self.terminals.placed.items():
            scope = label.rpartition("/")[0]
            if label in broken or any(self.terminals.scopes[s].fixed for s in (*enclosing(scope), "")) or not words():
                continue
            self.devices[label] = d
            self.sites[label] = [trans * pya.DBox(*site).to_itype(self.dbu) for site in words().sites(d)]
            if _is_mos(d):
                for site in self.sites[label]:
                    for i in self._over(site):
                        self.owners[i].add(label)

    def _over(self, box):
        for shape in self._index.each_overlapping(box):
            if not (pya.Region(shape.polygon) & pya.Region(box)).is_empty():
                yield self._ids[shape.prop_id]

    def at(self, label):
        return [self.found[i][1] for i in sorted({i for site in self.sites[label] for i in self._over(site)})]

    def fault(self, label):
        """What is wrong with a placed transistor, independent of its position."""
        d, trans = self.terminals.placed[label]
        channels = [[i for i in self._over(site) if self.found[i][0] == d["model"]] for site in self.sites[label]]
        if not all(channels):
            place = self.sites[label][channels.index([])]
            return "broken", *words().unrecognized(d["model"], place, self.check.layers)
        shared = set().union(*(self.owners[i] for found in channels for i in found))
        if len(shared) > 1:
            return "joined", tuple(sorted(shared))
        shapes = [self.found[i][1].transformed(trans.inverted()) for found in channels for i in found]
        if len(shapes) != len(channels) or not all(p.is_box() for p in shapes):
            return ("shape",)
        lengths = [p.bbox().width() * self.dbu for p in shapes]
        values = dict(W=sum(p.bbox().height() for p in shapes) * self.dbu,
                      L=max(lengths, key=lambda v: abs(v - d["l"])))
        return ("size", *_deviation(d["model"], values, dict(W=d["w"], L=d["l"])))

    def extras(self):
        """Transistors where the schematic has none."""
        for i, (model, polygon) in enumerate(self.found):
            box = polygon.bbox()
            if i not in self.owners and not any(b.touches(box) for b in self._outside):
                yield model, polygon


def _deviation(model, have, want):
    """(name, layout, schematic) of each value that the deck does not accept."""
    found = []
    for name in _VALUES:
        if name in have and want.get(name):
            limit = max(want[name] * words().tolerance(model, name), 1e-6)
            if abs(have[name] - want[name]) > limit:
                found.append((name, round(have[name], 6), round(want[name], 6)))
    return tuple(found)


def _sides(box, axis):
    """The two opposite edges of a box that a size along this axis lies between."""
    if axis == "x":
        return [pya.Edge(x, box.bottom, x, box.top) for x in (box.left, box.right)]
    return [pya.Edge(box.left, y, box.right, y) for y in (box.bottom, box.top)]


def _across(have, want, axis, now, wanted):
    """The arrow across a drawn box, beside the box of the schematic."""
    goals = [goal for edge, goal in zip(_sides(have, axis), _sides(want, axis))
             if (edge.x1 != goal.x1 if axis == "x" else edge.y1 != goal.y1)]
    return Size(*_sides(have, axis), now, wanted, tuple(goals))


def _length(box, axis):
    return box.width() if axis == "x" else box.height()


class Devices:
    def __init__(self, check, database=None, occurrences=None):
        self.check, self.terminals = check, check.terminals
        self.dbu = check.top.layout().dbu
        self.channels = self._channels(check)
        self.faults = {label: fault for label, d in self.channels.devices.items()
                       if _is_mos(d) and (fault := self.channels.fault(label)) != ("size",)}
        self.official = list(self._official(database, occurrences or {})) if database else []

    @staticmethod
    def _channels(check):
        if check.channels is None:
            check.channels = Channels(check)
        return check.channels

    def _official(self, database, occurrences):
        for circuit in database.netlist().each_circuit():
            uses = [u for name, u in occurrences.items() if name.casefold() == circuit.name.casefold()]
            for occ in uses[0] if len(uses) == 1 else ():
                for device in circuit.each_device():
                    base = device.trans
                    parts = [base, *(base * part.trans for part in device.each_combined_abstract())]
                    yield _Found(device.device_class().name, _parameters(device),
                                 tuple(occ.transform * t.disp.to_p().to_itype(self.dbu) for t in parts),
                                 occ.prefix.rstrip("/"), circuit.name)

    def problems(self, wired=True):
        """An unwired design can lack resistors and diodes in the official netlist."""
        done = set()
        for label, fault in self.faults.items():
            if fault in done:
                continue
            if fault[0] == "joined":
                done.add(fault)
            yield self._transistor(label, self.channels.devices[label], fault)
        for label, d in self.channels.devices.items():
            if not _is_mos(d):
                yield from self._passive(label, d, wired)
        yield from self._extra_transistors()
        yield from self._extra_devices()

    def _use(self, label, fault):
        """The innermost block whose own shapes already cause this."""
        for scope in enclosing(label.rpartition("/")[0]):
            prefix = scope + "/"
            here = fault
            if fault[0] == "joined":
                if not all(name.startswith(prefix) for name in fault[1]):
                    continue
                here = "joined", tuple(name[len(prefix):] for name in fault[1])
            block, name = self.check.block(scope), label[len(prefix):]
            channels = self._channels(block)
            if name in channels.devices and channels.fault(name) == here:
                return dict(key=("device", block.top.name, name, here), scopes=(scope,))
        return {}

    # Transistors

    def _transistor(self, label, d, fault):
        kind, *detail = fault
        sites, use = self.channels.sites[label], self._use(label, fault)
        wanted = tuple(Mark(GOLD, site, 3) for site in sites)
        present = tuple(Mark(RED, p, 4, True) for p in self.channels.at(label))
        box = pya.Box()
        for mark in (*wanted, *present):
            box += mark.shape if isinstance(mark.shape, pya.Box) else mark.shape.bbox()
        legend = ((RED, say("いまのトランジスタ", "transistor as drawn")),
                  (GOLD, say("回路図どおりの大きさ", "size in the schematic")))
        shown = dict(box=box, marks=(*present, *wanted), legend=legend, instance=label.split("[")[0], **use)
        if kind == "broken":
            shown.update(marks=tuple(Mark(RED, site, 3) for site in sites), legend=())
            return self._broken(label, d, *detail, shown)
        advice, reason = words().size_advice(d["model"]), ()
        if label in self.terminals.resized:
            advice = say("素子の W と L を、回路図の値に直してください。", "Set W and L of the device to the schematic values.")
        other = next(filter(None, (words().misplaced(d["model"], site, self.check.layers) for site in sites)), None)
        if other:
            reason, advice = other[:1], other[1]
        if kind == "joined":
            names = say(" と ", " and ").join(detail[0])
            return Problem("size", say(f"{names} のトランジスタが 1 つにつながっている",
                                       f"{names} form a single transistor"),
                           (say("別々のトランジスタのはずですが、図形が重なって 1 つになっています。",
                                "They should be separate transistors, but their shapes have merged."),),
                           advice, brief=say("合体した素子", "merged devices") + f" ({', '.join(detail[0])})",
                           target=listing(detail[0]), **shown)
        if kind == "shape":
            return Problem("size", say(f"{label} のトランジスタの形が崩れている", f"The shape of transistor {label} is damaged"),
                           (say("ゲートと拡散が重なる部分は長方形のはずですが、違う形になっています。"
                                "このままでは、幅や長さが回路図と合いません。",
                                "The gate should cross the diffusion in a rectangle, but it does not. "
                                "Its width and length cannot match the schematic."), *reason), advice,
                           brief=say(f"素子の形 ({label})", f"device shape ({label})"), **shown)
        shown.update(legend=(), sizes=tuple(self._gate_side(label, d, *value) for value in detail))
        return self._size(label, d, detail, advice, shown, reason)

    def _gate_side(self, label, d, name, have, want):
        """W or L across the gate that is furthest off. W of the schematic is the sum of all gates."""
        turned = abs((self.terminals.placed[label][1] * pya.Vector(1000, 0)).y) > 500
        axis = "x" if (name == "L") != turned else "y"
        pairs = [(p.bbox(), site) for site in self.channels.sites[label] for p in self.channels.at(label)
                 if p.bbox().overlaps(site)]
        box, site = max(pairs, key=lambda pair: abs(_length(pair[0], axis) - _length(pair[1], axis)))
        if name == "W" and d.get("nf", 1) > 1:
            name = say("1 本の W", "W per gate")
            have, want = _length(box, axis) * self.dbu, _length(site, axis) * self.dbu
        return _across(box, site, axis, *self._values(name, have, want))

    @staticmethod
    def _values(name, have, want):
        return (say(f"{name} 実際 {have:g}", f"{name} actual {have:g}"),
                say(f"{name} 回路図 {want:g}", f"{name} schematic {want:g}"))

    def _drawn_side(self, d, site, name, have, want):
        """The side of a resistor or capacitor with the extracted length, if its layer shows one."""
        drawn = words().drawn(d["model"]) if words() else ()
        if name not in ("W", "L") or not drawn:
            return None
        center = site.center()
        for p in self.check.layers[drawn[0]].each_merged():
            if p.is_box() and p.inside(center):
                box = p.bbox()
                sides = [a for a in "xy" if abs(_length(box, a) * self.dbu - have) <= .01 * have]
                if len(sides) == 1:
                    # A resistor grows from its center.
                    spare = round((want - have) / self.dbu / 2)
                    goal = box.enlarged(spare, 0) if sides[0] == "x" else box.enlarged(0, spare)
                    return _across(box, goal, sides[0], *self._values(name, have, want))
        return None

    @staticmethod
    def _broken(label, d, reason, repair, shown):
        model = model_name(d["model"])
        return Problem("broken", say(f"{label} が素子として認識されない", f"{label} is not recognized as a device"),
                       (say(f"{label}({model})は置かれていますが、検証ツールはここに素子を見つけられません。{reason}",
                            f"{label} ({model}) is placed, but the verifier finds no device here. {reason}"),),
                       repair or undo(), brief=say(f"認識されない素子 ({label})", f"unrecognized device ({label})"), **shown)

    @staticmethod
    def _size(label, d, values, advice, shown, reason=()):
        texts = [(say(*_VALUES[name][:2]), have, want, _VALUES[name][2]) for name, have, want in values]
        title, have, want, unit = texts[0]
        body = [say(f"{t}: レイアウト {h:g} {u}、回路図 {w:g} {u}", f"{t}: layout {h:g} {u}, schematic {w:g} {u}")
                for t, h, w, u in texts]
        if d.get("nf", 1) > 1:
            body.append(say(f"幅 W は、{d['nf']} 本のゲートの合計です。", f"W is the sum of {d['nf']} fingers."))
        gap = " " if title[-1].isascii() else ""
        return Problem("size", say(f"{label} の{title}{gap}が違う: {have:g} {unit} → 正しくは {want:g} {unit}",
                                   f"{label} has the wrong {title}: {have:g} {unit}, should be {want:g} {unit}"),
                       (*body, *reason), advice + say("回路図の値を変えたのなら「Update」を押してください。",
                                                 " If you changed the schematic value, press Update."),
                       brief=say(f"{label} の {values[0][0]}", f"{label} {values[0][0]}") + " (" + ", ".join(
                           (f"{name}: " if k else "") + say(f"回路図 {w:g}、実際 {h:g}", f"schematic {w:g}; actual {h:g}")
                           for k, (name, h, w) in enumerate(values)) + ")", **shown)

    def _extra_transistors(self):
        """Name only transistors that the official deck has found as well."""
        points = pya.Region()
        for found in self.official:
            for p in found.points:
                points.insert(pya.Box(p, p).enlarged(1))
        for model, polygon in self.channels.extras():
            if (points & pya.Region(polygon.bbox())).is_empty():
                continue
            size = polygon.bbox()
            size = f" {size.width() * self.dbu:g} × {size.height() * self.dbu:g} µm" if polygon.is_box() else ""
            yield self._extra(model, size, polygon, self._extra_use(model, polygon))

    def _extra_use(self, model, polygon):
        for scope, use in sorted(self.terminals.scopes.items(), key=lambda item: -item[0].count("/")):
            if not scope or not polygon.bbox().inside(use.trans * use.cell.bbox()):
                continue
            here = polygon.transformed(use.trans.inverted())
            if any((m, p) == (model, here) for m, p in self._channels(self.check.block(scope)).extras()):
                return dict(key=("extra", use.cell.name, model, str(here)), scopes=(scope,))
        return {}

    def _extra(self, model, size, shape, use):
        box = shape if isinstance(shape, pya.Box) else shape.bbox()
        near = sorted((((trans.disp.to_p() - box.center()).length() * self.dbu, label)
                       for label, (_, trans) in self.terminals.placed.items()))
        near = [label for distance, label in near[:3] if distance < 30]
        where = say(f"場所は {listing(near)} の近くです。", f" It is near {listing(near)}.") if near else ""
        name = model_name(model)
        return Problem("extra", say(f"回路図にない素子ができている({name}{size})", f"An extra device has appeared ({name}{size})"),
                       (say(f"検証ツールは、赤い場所を {name} と判断しました。回路図に、この素子はありません。",
                            f"The verifier found a {name} in the red area. The schematic has no such device.") + where,),
                       words().device_advice(model) if words() else say("この素子を作っている図形を消してください。",
                                                                       "Delete the shapes that form this device."),
                       box, (Mark(RED, shape, 4, True),), ((RED, say("余分な素子", "extra device")),),
                       target=name, brief=say(f"余分な素子 ({model})", f"extra device ({model})"), **use)

    # Resistors, capacitors and diodes, only as far as the official netlist is certain

    def _passive(self, label, d, wired):
        site, = self.channels.sites[label]
        found = [f for f in self.official if f.model.casefold() == d["model"].casefold()
                 and any(site.contains(p) for p in f.points)]
        shown = dict(box=site, marks=(Mark(RED, site, 3),), instance=label.split("[")[0])
        if not found:
            if self.official and wired:
                yield self._broken(label, d, say("素子を作る層が欠けているか、形が崩れています。",
                                                 "A layer that forms the device is missing or damaged."), "", shown)
            return
        if len(found) > 1 or len(found[0].points) > 1:
            return  # Merged with others. The values no longer belong to this device.
        have, scope = found[0].values, found[0].scope
        values = _deviation(d["model"], have, dict(W=d["w"], L=d["l"]) if have.get("W") else dict(A=d["w"] * d["l"]))
        if not values:
            return
        if scope and label.startswith(scope + "/"):
            shown.update(key=("size", found[0].cell, label[len(scope) + 1:], values), scopes=(scope,))
        sizes = [self._drawn_side(d, site, *value) for value in values]
        if all(sizes):
            shown.update(sizes=tuple(sizes))
        yield self._size(label, d, values, words().size_advice(d["model"]), shown)

    def _extra_devices(self):
        if any(scope.fixed for scope in self.terminals.scopes.values()):
            return
        placed = [*self.terminals.boxes.values(), *(f.box for f in self.terminals.faults)]
        for found in self.official:
            if found.model in schematic.process.MOS or any(box.contains(p) for box in placed for p in found.points):
                continue
            for p in found.points:
                values = " ".join(f"{k}={found.values[k]:g}" for k in ("W", "L") if found.values.get(k))
                yield self._extra(found.model, f" {values}" if values else "",
                                  pya.Box(p, p).enlarged(round(2 / self.dbu)), {})
