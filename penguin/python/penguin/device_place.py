# SPDX-License-Identifier: GPL-3.0-or-later
"""Where a Move of devices comes to rest, and what holds it there (#404).

Three things attract, along x and y on their own. Outside of the places that break a
rule, the closest one wins:
- the border where the largest rule to a neighbor just holds,
- the row and column of the start, and the terminals, centers and active areas of the
  devices right beside it. Those further away do not count,
- on top of another device, the point where terminals of one net can share their diffusion.
Everything else is free. Deep inside a gap that is too small nothing attracts.

Only shapes that are drawn count. What this returns is also what the marks show.
"""
from types import SimpleNamespace
from typing import NamedTuple

from . import alignment, landmarks, native_snap, staging, stock_place
from .device_snap import Devices, _inside, _together, decides, ways_out
from .move_snap import Spacing
from .snap_pick import APART, ENTER, LEAVE, REACH, SWITCH
from .tech import pya

ACTIVE = "AN", "AP"
TERMINALS = 16  # Of something new.
TRIES = 8  # Places to look at if the closest one spoils a connection.


class Line(NamedTuple):
    at: int             # The displacement
    box: object         # The other device, or a point for a terminal
    pin: object = None  # The own terminal before the Move
    own: object = None  # What lines up, if it is not the active areas of all devices.


class Share(NamedTuple):
    at: object     # The displacement
    point: object  # The common center
    span: object   # The active area of the other device


class Held(NamedTuple):
    """What holds a selection at a displacement."""
    at: object
    rules: dict           # Axis -> Limit
    lines: dict           # Axis -> Line
    share: object = None


class _Choice(NamedTuple):
    rank: float  # The distance, less for the current place.
    kind: str
    to: int
    what: object = None


class Placer(Devices):
    straight = True  # It moves from a place, whose row and column count, and a direction along an axis stays.

    def __init__(self):
        super().__init__()
        self.held, self.refused = None, frozenset()

    def _read(self, ed, units, shapes):
        known = self.key
        super()._read(ed, units, shapes)
        if self.key == known:
            return
        self.held, self.beside = None, {}
        layout, view, tech = ed.top.layout(), ed.view.box().to_itype(ed.dbu), ed.base.tech
        layers = [i for i in (layout.find_layer(*tech.layers[k]) for k in ACTIVE) if i is not None]

        def outline(inst):
            box = pya.Box()
            for i in layers:
                box += inst.bbox(i)
            return inst.bbox() if box.empty() else box

        self.mine, self.others = [], []
        for inst, moves in self._parted(ed.top.each_inst()):
            if moves or inst.bbox().touches(view) and not staging.staged(inst):
                (self.mine if moves else self.others).append((outline(inst), inst.bbox()))
        self.bounds = sum((box for box, _ in self.mine), pya.Box())
        self.pins, self.targets, bounds = [], [], {layer: region.bbox() for layer, region in self.moved.items()}
        for a in () if ed.stale else ed.base.anchors:
            if a.label == "wire" or a.layer not in self.moved:
                continue
            if bounds[a.layer].contains(a.point) and any(p.inside(a.point) for p in self.moved[a.layer].each()):
                self.pins.append(a)
            elif view.contains(a.point):
                self.targets.append(a)
        self.shares = None

    # The devices right beside it

    def _neighbors(self, at, axis, reach):
        """The closest devices on both sides, across the axis on which they can line up."""
        own = self.bounds.moved(at - pya.Point())
        low, high = alignment._span(own, axis)
        left, right = alignment._span(own, 1 - axis)
        best = {}
        for i, (box, _) in enumerate(self.others):
            start, end = alignment._span(box, axis)
            if start >= high or end <= low:
                continue
            start, end = alignment._span(box, 1 - axis)
            for side, gap in ((0, left - end), (1, start - right)):
                if 0 <= gap <= reach and (side not in best or gap <= best[side][0]):
                    if side not in best or gap < best[side][0]:
                        best[side] = gap, []
                    best[side][1].append(i)
        return [i for _, found in best.values() for i in found]

    def _lines_to(self, i, axis):
        """The displacements that line the selection up with another device."""
        if (i, axis) not in self.beside:
            b, whole = self.others[i]
            found = []
            for a, _ in self.mine:
                low, high = alignment._span(a, axis)
                start, end = alignment._span(b, axis)
                if not (low + high + start + end) % 2:
                    found.append(Line((start + end - low - high) // 2, b))
                found += [Line(start - low, b), Line(end - high, b)]
            for q in self.targets:
                if whole.contains(q.point):
                    found += [Line(alignment._coordinate(q.point, axis) - alignment._coordinate(p.point, axis),
                                   pya.Box(q.point, q.point), p.point) for p in self.pins if p.layer == q.layer]
            self.beside[i, axis] = found
        return self.beside[i, axis]

    def _lines(self, at, axis, pixel):
        """All lines of what is right beside it."""
        return [line for i in self._neighbors(at, axis, REACH * pixel) for line in self._lines_to(i, axis)]

    def _line(self, axis, at, drag, step, pixel, rule=None):
        """The best line for one axis, or None. Right beside the border ``rule`` there is none."""
        here, moved = alignment._coordinate(at, axis), alignment._coordinate(drag, axis)
        lines = self._lines(at, axis, pixel)
        left = abs(alignment._coordinate(drag, 1 - axis)) > 2 * ENTER * pixel
        if self.straight and left:
            lines.append(Line(0, self.bounds))  # Its own row or column, once the device has clearly left along it.
        choices = []
        for n, line in enumerate(lines):
            if line.at % step or self.straight and (line.at * moved < 0 or not line.at and not left):
                continue
            if rule and abs(rule.to - line.at) < APART * pixel:
                continue
            choice = self._choice("line", axis, line.at, abs(line.at - here), pixel, ENTER * pixel, line)
            if choice:
                choices.append((choice.rank, n, choice))
        return min(choices)[2] if choices else None

    def _choice(self, kind, axis, to, far, pixel, pull, what=None):
        """A candidate that is near enough. The current one holds on longer."""
        if (axis, to) in self.refused:
            return None
        kept = False
        if self.previous:
            if kind == "line":
                kept = axis in self.previous.lines and self.previous.lines[axis].at == to
            elif kind == "rule":
                kept = axis in self.previous.rules and abs(alignment._coordinate(self.previous.at, axis) - to) <= APART * pixel
        if far <= pull * (LEAVE / ENTER if kept else 1):
            return _Choice(far - (SWITCH * pixel if kept else 0), kind, to, what)

    # Shared diffusion

    def _share(self, ed, at, drag, steps, pixel):
        """The closest place where a terminal lies on one of the same net, and both on one active area."""
        if self.shares is None:
            nets = [[(a, ed.base.choices(a.layer, a.point)) for a in found if a.layer in ed.base.tech.labels]
                    for found in (self.pins, self.targets)]
            self.shares = [(q.point - p.point, q.point) for p, mine in nets[0] for q, theirs in nets[1]
                           if p.layer == q.layer and not mine.isdisjoint(theirs)]
            self.fits = {}
        best = None
        for d, point in self.shares:
            far = max(abs(d.x - drag.x), abs(d.y - drag.y))
            kept = bool(self.previous and self.previous.share and self.previous.share.at == d)
            if (far > (LEAVE if kept else ENTER) * pixel or d.x % steps[0] or d.y % steps[1]
                    or not drag.x and d.x or not drag.y and d.y or not d.x and not d.y):
                continue
            rank = (pya.Point() + d).distance(at) - (SWITCH * pixel if kept else 0), d.x, d.y
            if best and best[0] <= rank:
                continue
            span = self._shared(ed, d, point)
            if span:
                best = rank, Share(d, point, span)
        return best

    def _shared(self, ed, d, point):
        """The active area below a common terminal, if the contacts of both coincide and nothing else touches."""
        key = d.x, d.y, point.x, point.y
        if key not in self.fits:
            self.fits[key] = None
            home = point - d
            for layer in ACTIVE:
                mine = next((p for p in self.moved.get(layer, pya.Region()).each() if p.inside(home)), None)
                if mine is None:
                    continue
                area = mine.moved(d)
                other = next((p for p in self._still(ed, layer, pya.Box(point, point)).each() if p.inside(point)), None)
                if other is None:
                    continue
                cuts = self.read("CO").moved(d)
                theirs = self._still(ed, "CO", area.bbox() + other.bbox())
                both = cuts + theirs
                same = (cuts.interacting(theirs) ^ theirs.interacting(cuts)).is_empty()
                if same and not theirs.interacting(cuts).is_empty() and both.merged().space_check(ed.base.rules["CO"].space).is_empty():
                    self.fits[key] = other.bbox()
        span = self.fits[key]
        p = pya.Point() + d
        met = [limit for limit in self.tile[1] if span and limit.touch is not None and _inside(limit.touch, p)
               and limit.layers not in ((k, k) for k in ACTIVE)]
        if not all(self._joins(ed, limit) for limit in met) or not _together(ed, met):
            return None  # Metal of another net, for example.
        return span

    # The place

    def place(self, ed, units, shapes, drag, grid):
        """Return the displacement to use. ``held`` tells what holds it there, or is None."""
        self._read(ed, units, shapes)
        self.previous, self.held = self.held, None
        if self.straight and (not drag.x and not drag.y or drag.x and abs(drag.x) == abs(drag.y) and alignment._diagonal(ed)):
            return drag
        way = drag if self.straight else pya.Vector(1, 1)  # It can go along each axis that is not zero.
        at, steps, pixel = pya.Point() + drag, native_snap.pitches(ed, grid), landmarks.pixel_size(ed) / ed.dbu
        free = self.free(ed, at, round((LEAVE if self.previous and self.previous.rules else ENTER) * pixel))
        found = free and self._connected(ed, free, at, way, steps, pixel)
        share = self._share(ed, at, drag, steps, pixel)
        if share and not self._clear(ed, drag, share[1].at):
            share = None
        if not found and not share and self.previous and self.previous.rules:
            found = self._passing(at, steps, pixel)
            if found and not self._clear(ed, drag, found.at):
                found = None
        if share and not (found and found.rules and pya.Point(found.at.x, found.at.y).distance(at) < share[0][0]):
            found = Held(share[1].at, {}, {}, share[1])
        if not found or self.straight and not found.at.x and not found.at.y:
            return drag
        if found.rules or found.lines or found.share:
            self.held = found
        return found.at

    def _connected(self, ed, free, at, drag, steps, pixel):
        """The best place that keeps the device whole with the wires that lie on its terminals.

        Beside its column a gate wire makes a neck or a second gate. The rules to the neighbors do not see that.
        """
        first, waiting = None, [frozenset()]
        for _ in range(TRIES):
            if not waiting:
                break
            self.refused = waiting.pop(0)
            found = self._settle(free, at, drag, steps, pixel)
            if not found:
                continue
            if self._clear(ed, at - pya.Point(), found.at):
                if self.whole(ed, free, pya.Point(found.at.x, found.at.y)):
                    self.refused = frozenset()
                    return found
                first = first or found
            axes = sorted({*found.rules, *found.lines}, key=lambda a: -abs(alignment._coordinate(found.at, a) - alignment._coordinate(at, a)))
            waiting += [self.refused | {(axis, alignment._coordinate(found.at, axis))} for axis in axes]
        self.refused = frozenset()
        # Where the pointer is, they may not fit either. Then the closest place is as good as before.
        return first if first and not self.whole(ed, free, native_snap.aligned(at, steps)) else None

    def _clear(self, ed, drag, to):
        """Does a snap from one displacement to another keep away from the parent that is outlined around a child?"""
        return not ed.outline or ed.outline.allows(
            [(layer, lambda layer=layer, p=polygon: self._nets(ed, layer, p), polygon.moved(drag), polygon.moved(to))
             for layer, region in self.moved.items() if layer in ed.base.tech.layers for polygon in region.each()])

    def _nets(self, ed, layer, polygon):
        return ed.base.probe(layer, polygon.point_hull(0))

    def _settle(self, free, at, drag, steps, pixel):
        level = native_snap.aligned(at, steps)
        blocked = not free.fits(at) or not free.fits(level)
        for p in ways_out(free, at, drag, steps, round(LEAVE * pixel)) if blocked else [level]:
            found = self._from(free, p, level, at, drag, steps, pixel)
            if found:
                return found
        return None

    def _passing(self, at, steps, pixel):
        """The borders that still hold it while it passes over something that it cannot join.

        A rule is broken there wherever this axis is. Nothing new attracts, but what it keeps from the others stays right.
        """
        axes = [axis for axis in self.previous.rules]
        while axes:
            q = native_snap.aligned(at, steps)
            for axis in axes:
                q = _with(q, axis, alignment._coordinate(self.previous.at, axis))
            free = self._kept(q)
            rules = {axis: decides(free, q, axis, steps[axis]) for axis in axes}
            left = [axis for axis, limit in rules.items() if limit and abs(alignment._coordinate(q - at, axis))
                    <= min(ENTER * pixel, limit.space / 2) * LEAVE / ENTER]
            if left == axes:
                return Held(q - pya.Point(), rules, {})
            axes = left
        return None

    def _rule(self, free, p, axis, here, step, pixel, stays=False):
        """The best border on both sides of p along an axis, or the one at p itself if it ``stays`` there."""
        found = []
        for sign in (1,) if stays else (1, -1):
            to = alignment._coordinate(p, axis) if stays else free.zone.pull(p, p, axis, round(LEAVE * pixel), step, (sign,))
            limit = decides(free, _with(p, axis, to), axis, step) if to is not None else None
            if limit:
                # Half of the spacing at most, or a small gap would attract from the far side of a wire.
                found.append(self._choice("rule", axis, to, abs(to - here), pixel, min(ENTER * pixel, limit.space / 2)))
        return min(filter(None, found), key=lambda c: c.rank, default=None)

    def _from(self, free, p, level, at, drag, steps, pixel):
        """The best choice for each axis around a place without a broken rule."""
        chosen, forced = {}, set()
        for axis in (0, 1):
            here, start = alignment._coordinate(at, axis), alignment._coordinate(p, axis)
            if start != alignment._coordinate(level, axis):
                forced.add(axis)  # The only way out of a broken rule.
            # A straight drag does not change the other axis. The border at which the selection rests there still holds it.
            stays = axis in forced or not alignment._coordinate(drag, axis)
            rule = self._rule(free, p, axis, here, steps[axis], pixel, stays)
            if axis in forced:
                if not rule or rule.to != start:
                    if abs(start - here) > steps[axis]:
                        return None
                else:
                    chosen[axis] = rule
                continue
            line = None if stays else self._line(axis, at, drag, steps[axis], pixel, rule)
            choice = min((c for c in (rule, line) if c), key=lambda c: c.rank, default=None)
            if choice:
                chosen[axis] = choice
        again = len(chosen) == 2 and not forced and [axis for axis, c in chosen.items() if c.kind == "rule"]
        while True:
            q = p
            for axis, choice in chosen.items():
                q = _with(q, axis, choice.to)
            rules = {axis: decides(free, q, axis, steps[axis]) for axis, c in chosen.items() if c.kind == "rule"}
            lost = [axis for axis, limit in rules.items() if limit is None]
            if free.fits(q) and not lost:
                return Held(q - pya.Point(), rules, {axis: c.what for axis, c in chosen.items() if c.kind == "line"})
            if again and len(again) == 1:
                # On the line of the other axis the border can be elsewhere, e.g. around a corner.
                (axis,), again = again, None
                base = _with(p, 1 - axis, chosen[1 - axis].to)
                out = Spacing._out(free.zone, base, pya.Vector(1 - axis, axis), steps, round(LEAVE * pixel))
                rule = out and alignment._coordinate(drag, axis) and self._rule(
                    free, out[0], axis, alignment._coordinate(at, axis), steps[axis], pixel, out[0] != base)
                if rule:
                    chosen[axis] = rule
                    continue
            # Without the one that is further away from the pointer.
            loose = [axis for axis in lost or chosen if axis not in forced]
            if not loose:
                if lost and free.fits(q):
                    for axis in lost:
                        del chosen[axis]
                    continue
                return None
            del chosen[max(loose, key=lambda axis: abs(chosen[axis].to - alignment._coordinate(at, axis)))]


class New(Placer):
    """Devices that are in no place yet: an Instance, or a copy on its way.

    Nothing holds them to where they come from, and whatever lies there is not their own.
    Their nets are not known, so they share no diffusion.
    """
    straight = False

    def _read(self, ed, units, shapes):
        known = self.key
        super()._read(ed, units, shapes)
        if self.key != known:
            self.targets += self.pins
            self.pins = [SimpleNamespace(layer=layer, point=trans * p, net="") for u in units
                         for trans in list(u.array.each_cplx_trans())[:TERMINALS]
                         for _, layer, p in stock_place.pins(ed, ed.top.layout().cell(u.index))[:TERMINALS]][:TERMINALS]

    def _share(self, *_):
        return None

    def _nets(self, *_):
        return ()


def _with(p, axis, value):
    return pya.Point(p.x, value) if axis else pya.Point(value, p.y)
