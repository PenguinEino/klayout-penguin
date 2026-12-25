# SPDX-License-Identifier: GPL-3.0-or-later
"""Bring a new Instance to the places where a Move of the same devices would rest.

It stops where every rule to what is close by holds, and lines up with the devices and
the drawn shapes right beside it, see device_place. Rotation, mirror and arrays come
from the placed geometry itself. A place that the check of the click would refuse is not
used, unless the pointer is at such a place anyway.
"""
from types import SimpleNamespace

from . import alignment, landmarks, schematic, snap_pick, stock_place
from .device_place import Line, New
from .device_snap import Unit
from .tech import pya


class Fresh(New):
    """An Instance, which is not in the layout."""

    def _read(self, ed, units, shapes):
        known, self.ed = self.key, ed
        super()._read(ed, units, shapes)
        if self.key == known:
            return
        layout, (unit,) = ed.top.layout(), units
        master, places = layout.cell(unit.index), list(unit.array.each_cplx_trans())
        names = {k: layout.find_layer(*ed.base.tech.layers[k]) for k in ed.base.process.instance_layers or ed.base.tech.routing}
        local = {k: master.bbox(i) for k, i in names.items() if i is not None and not master.bbox(i).empty()}
        self.sides = {k: sum((trans * box for trans in places), pya.Box()) for k, box in local.items()}
        active = sum((box for k, box in local.items() if k in ("AN", "AP")), pya.Box())
        self.mine = [(trans * (master.bbox() if active.empty() else active), trans * master.bbox()) for trans in places]
        self.bounds = sum((box for box, _ in self.mine), pya.Box())

    def _lines(self, at, axis, pixel):
        return super()._lines(at, axis, pixel) + [
            line for layer, own in self.sides.items() for box in self._drawn(layer, own.moved(at - pya.Point()), axis, pixel)
            for line in self._flush(layer, own, box, axis)]

    def _drawn(self, layer, own, axis, pixel):
        """The boxes of the drawn shapes right beside it on both sides, across the axis on which they can line up."""
        if not any(name == layer for _, name, *_ in landmarks.displays(self.ed, layer)):
            return []
        top, best = self.ed.top, {}
        wide, reach = round(snap_pick.ENTER * pixel), round(snap_pick.REACH * pixel)
        low, high = alignment._span(own, 1 - axis)
        band = own.enlarged(reach, wide) if axis else own.enlarged(wide, reach)
        for s in top.shapes(top.layout().find_layer(*self.ed.base.tech.layers[layer])).each_touching(band):
            if s.is_box() or s.is_polygon() or s.is_path():
                start, end = alignment._span(s.bbox(), 1 - axis)
                for side, gap in ((0, low - end), (1, start - high)):
                    if gap >= 0 and (side not in best or gap < best[side][0]):
                        best[side] = gap, s.bbox()
        return [box for _, box in best.values()]

    def _flush(self, layer, own, box, axis):
        """The displacements that bring two sides, the centers, or a terminal and the center in line."""
        (low, high), (start, end) = (alignment._span(b, axis) for b in (own, box))
        if not (low + high + start + end) % 2:
            yield Line((start + end - low - high) // 2, box, own=own)
        yield Line(start - low, box, own=own)
        yield Line(end - high, box, own=own)
        if not (start + end) % 2:
            for p in self.pins:
                if p.layer == layer:
                    yield Line((start + end) // 2 - alignment._coordinate(p.point, axis), box, p.point)


class Placement:
    """One native placement.

    ``results`` carries the replay of a position from the correction to the
    preview that follows in the same event, never further.
    """

    def __init__(self, ed):
        self.ed = ed
        self.placer = Fresh()
        self.results = {}
        self.scope = None

    def _scope(self):
        """The current extraction. Loading the cell to place marks the editor as changed."""
        ed = self.ed
        binding = schematic.instance_name if ed.project else None
        anchors = ed.anchors()
        for base in (self.scope and self.scope.base, ed.base):
            if base is not None and base.matches(ed.top, anchors, binding):
                break
        else:
            base = ed.read()
        self.scope = SimpleNamespace(view=ed.view, top=ed.top, dbu=ed.dbu, base=base, revision=ed.revision,
                                     project=ed.project, stale=False, outline=ed.outline)
        return self.scope

    def assess(self, array):
        ed = self.ed
        key = str(array)
        if key not in self.results:
            self.results[key] = stock_place.instance(ed, array)
        faults, summary, marks = self.results[key]
        return list(faults), list(summary), list(marks)

    def suggest(self, array, grid):
        ed, zero = self.ed, pya.DVector()
        self.results.clear()
        if ed.view.is_transacting() or not ed.protect:
            self.release()
            return zero
        origin = array.cplx_trans.disp
        base = array.dup()
        base.cplx_trans = pya.ICplxTrans(-origin.x, -origin.y) * base.cplx_trans
        place = self.placer.place(self._scope(), [Unit(base.cell_index, 0, f"new {base}", base)], {},
                                  pya.Vector(origin.x, origin.y), grid)
        shift = place - pya.Vector(origin.x, origin.y)
        if not shift.x and not shift.y:
            return zero
        trial = array.dup()
        trial.cplx_trans = pya.ICplxTrans(shift.x, shift.y) * trial.cplx_trans
        if not ed.free and self.assess(trial)[0] and not self.assess(array)[0]:
            self.release()
            return zero
        return shift.to_dtype(ed.dbu)

    def release(self):
        self.placer.held = None

    def text(self):
        """What holds the Instance, or "" if nothing does."""
        held = self.placer.held
        if held is None:
            return ""
        return " · ".join([f"{limit.rule} {limit.space * self.ed.dbu:g} µm {'XY'[axis]}" for axis, limit in held.rules.items()]
                          + [f"Align {'XY'[axis]}" for axis in held.lines])

    def paint(self, markers):
        """The marks of what holds it, as for a Move."""
        from . import snap_marks
        snap_marks.placed(self.scope, self.placer, markers)
