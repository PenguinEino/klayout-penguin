# SPDX-License-Identifier: GPL-3.0-or-later
"""Shift one straight section of a wire sideways with the native Partial.

KLayout changes only the selected shape. With Keep connected the section takes
its neighbours along: other shapes on it grow or shrink, and metal at a cut or
a device keeps its place with one step to the section. wire_follow computes
the metal, and the same guard as for a Move installs and checks it.
"""
from math import gcd

from . import editor, keep_connected, stock_candidate, wire_follow
from .tech import Violation, pya
from .wording import pick

B, P, R = pya.Box, pya.Point, pya.Region
_NONE = pya.Vector()


def _points(value):
    if isinstance(value, pya.Path):
        return list(value.each_point())
    value = wire_follow._polygon(value) if not isinstance(value, pya.SimplePolygon) else pya.Polygon(value)
    return [p for ring in [value.each_point_hull(), *(value.each_point_hole(i) for i in range(value.holes()))]
            for p in ring]


def grabbed(kind, old, new):
    """The straight section that moved as one piece, and its displacement."""
    if kind == "box":
        d = new.p1 - old.p1
        body = old if d == new.p2 - old.p2 else None
    elif kind == "path":
        before, after = _points(old), _points(new)
        if len(before) != len(after) or old.width != new.width:
            return None
        moved = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        if len(moved) != 2 or moved[1] != moved[0] + 1:
            return None
        a, b = (before[i] for i in moved)
        d = after[moved[0]] - a
        if after[moved[1]] - b != d or (a.x != b.x and a.y != b.y):
            return None
        half = old.width // 2
        body = B(a, b).enlarged(half if a.x == b.x else 0, half if a.y == b.y else 0)
        if d.x and a.y == b.y or d.y and a.x == b.x:
            return None
        return (body, d) if bool(d.x) != bool(d.y) else None
    else:
        gone, d = _shift(_points(old), _points(new))
        if not gone:
            return None
        polygon = pya.Polygon(old)
        sides = [e for e in polygon.each_edge() if e.p1 in gone and e.p2 in gone
                 and (e.dy() == 0 if d.y else e.dx() == 0)]
        body = None
        for i, a in enumerate(sides):
            for b in sides[i + 1:]:
                if a.d().sprod_sign(b.d()) > 0:
                    continue
                p, q = a.bbox(), b.bbox()
                if d.y:
                    box = B(max(p.left, q.left), min(p.bottom, q.bottom), min(p.right, q.right), max(p.top, q.top))
                else:
                    box = B(min(p.left, q.left), max(p.bottom, q.bottom), max(p.right, q.right), min(p.top, q.top))
                if (not box.empty() and box.area() and (R(box) - R(polygon)).is_empty()
                        and (body is None or box.area() > body.area())):
                    body = box
    if body is None or d == _NONE or d.x and d.y:
        return None
    across, along = (body.height(), body.width()) if d.y else (body.width(), body.height())
    return (body, d) if along >= across else None


def _shift(old, new):
    """(the corners that moved, their common shift) of a polygon, or no corners."""
    before, after = set(old), set(new)
    gone, came = sorted(before - after), sorted(after - before)
    if gone and len(gone) == len(came):
        d = came[0] - gone[0]
        if all(b - a == d for a, b in zip(gone, came)):
            return gone, d
    if len(old) != len(new):
        return [], _NONE
    # Shifted by its own width, a corner lands on the place of another one. The order tells them apart.
    best = [], _NONE
    for i in range(len(new)):
        pairs = [(a, b) for a, b in zip(old, new[i:] + new[:i]) if a != b]
        if pairs and len({b - a for a, b in pairs}) == 1 and (not best[0] or len(pairs) < len(best[0])):
            best = [a for a, _ in pairs], pairs[0][1] - pairs[0][0]
    return best


def _edges(value):
    if isinstance(value, pya.Path):
        points = _points(value)
        return [pya.Edge(a, b) for a, b in zip(points, points[1:])]
    return list((pya.Polygon(value) if isinstance(value, pya.SimplePolygon) else value).each_edge())


def _angled(edits):
    """Shifted sections of wires with a slanted part. KLayout keeps their angles while it can."""
    result = []
    for key, (old, _, new) in edits.items():
        if old[0] == "box" or new is None or not any(e.dx() and e.dy() for e in _edges(old[1])):
            continue
        after = set(_points(new[1]))
        moved = [e for e in _edges(old[1]) if e.p1 not in after and e.p2 not in after]
        # One side of a polygon alone only changes its width.
        if len(moved) >= (1 if old[0] == "path" else 2):
            result.append((key[0], old[1], new[1]))
    return result


def _bent(old, new, grid):
    """Did the native edit change an angle or leave the manufacturing grid?"""
    if any(p.x % grid or p.y % grid for p in set(_points(new)) - set(_points(old))):
        return True

    def angles(value):
        result = set()
        for e in _edges(value):
            n = gcd(e.dx(), e.dy()) or 1
            result.add((e.dx() // n, e.dy() // n))
        return result

    return len(_edges(old)) != len(_edges(new)) or not angles(new) <= angles(old)


class _Native(keep_connected.Unchecked):
    """KLayout's own edit is kept. It may pass only if nothing opens."""
    replaces = False

    def __init__(self, ed, changes, faults=()):
        super().__init__(ed, {(key[0], key[3]) for key in changes})
        self.plan = wire_follow.Plan((), (), tuple(faults))

    def install(self, top):
        pass

    def explain(self, faults):
        return list(self.plan.faults) + faults


class _Shifted(keep_connected.Proposal):
    """The complete new wire. It replaces what KLayout made of the selection."""
    replaces = True

    def __init__(self, ed, rig, plan, witnesses, changes, edits):
        self.rig, self.plan = rig, plan
        self.cell = ed.top.name
        self.kept = rig.kept(plan)
        dropped = {(e.layer, polygon, prop) for e in plan.edits for polygon, prop in e.dropped}
        self.points = witnesses + [
            (k, wire_follow._polygon(value).point_hull(0)) for k in rig.routing
            for value, prop, _ in rig.shapes[k] if (k, wire_follow._polygon(value), prop) not in dropped]
        self.selected = [(key, changes[key].dup(), edits[key][0]) for key in changes]

    def explain(self, faults):
        return list(self.plan.faults) + super().explain(faults)

    def commit(self, ed):
        """Take KLayout's edit back and draw the checked wire in its place."""
        found = []
        for (layer, old, prop, _), new, original in self.selected:
            shapes = ed.top.shapes(ed.top.layout().find_layer(*ed.base.tech.layers[layer]))
            shape = next((s for s in shapes.each_touching(new.bbox())
                          if s.prop_id == prop and wire_follow._geometry(s) and s.polygon == new), None)
            if shape is None:
                if any(s.prop_id == prop and wire_follow._geometry(s) and s.polygon == old
                       for s in shapes.each_touching(old.bbox())):
                    return False
                raise ValueError(pick("配線の位置が検査した位置と違います。もう一度動かしてください",
                                      "The wire is not where it was checked. Move it again"))
            found.append((shape, original))
        # The native selection refers to the shapes that are redrawn now.
        ed.view.clear_selection()
        for shape, (kind, value) in found:
            setattr(shape, kind, value)
        self.install(ed.top)
        # Every connection is compared by this proposal, not by one moved shape.
        ed.guard.final_context[2].cells = {}
        return True


class Section:
    """One straight run of a wire, read once per gesture."""

    def __init__(self, ed, rig, layer, net, piece, run, trans):
        self.ed, self.rig, self.layer, self.net = ed, rig, layer, net
        self.piece, self.run, self.trans = piece, run, trans

        frame = lambda region: region.transformed(trans)
        old = R(piece)
        self.metal, self.held, self.solid = frame(old), frame(rig.held[layer]), frame(rig.fixed[layer])
        # Metal around a cut or under a label has to stay. A device or a port has its own.
        self.stays = R([p for p in self.held.each() if not (R(p) - self.solid).is_empty()])
        self.own = self.solid.interacting(self.metal)
        self.others = self.solid.not_interacting(self.metal) + frame(R([p for p, _ in rig.pieces[layer]]).not_interacting(old))
        self.taps = self._taps()

    def _taps(self):
        """(metal that stays, where the run meets it) for each cut, terminal and label on the run."""
        result = []
        for p in self.held.interacting(self.metal & R(self.run)).each():
            for part in (R(p) & R(self.run)).each_merged():
                if part.bbox().width() and part.bbox().height():
                    result.append((p, part.bbox()))
        return result

    def _steps(self, tap, patch, across):
        """Places for one plain piece from the run to metal that stays, the best first."""
        run, width = self.run, self.run.height()
        last = run.right - width
        rest = self.metal - R(run)
        places = [b.left for y in (run.top, run.bottom - 1) for b in wire_follow._side(rest, B(run.left, y, run.right, y + 1))
                  if b.width() == width]  # In line with a neighbour
        places += [max(run.left, min(last, x)) for x in (
            wire_follow._span(tap.bbox().center().x, width, self.rig.grid)[0],
            wire_follow._span(patch.center().x, width, self.rig.grid)[0], run.left, last)]
        low, high = min(run.bottom, run.bottom + across), max(run.top, run.top + across)
        result = []
        for x in places:
            step = B(x, low, x + width, high)
            meets = min(step.right, patch.right) - max(step.left, patch.left)
            if meets >= min(width, patch.width()) and step not in result:
                result.append(step)
        if not result and width <= run.width():  # The metal lies on an end of the run.
            result = [B(x, low, x + width, high) for x in (run.left, last)
                      if min(x + width, patch.right) > max(x, patch.left)]
        if patch.width() > width:
            result.append(B(patch.left, low, patch.right, high))
        return result

    def _slid(self, d, links):
        return wire_follow.slide(self.metal, self.held, self.run, [self.run], d, self.rig.grid, hold=True,
                                 links=(links, self.stays))

    def _joined(self, found, tap, patch):
        """Does the new wire still meet this metal?"""
        body = R(found.new)
        whole = (found.metal + self.own).merged().interacting(body)
        return not (whole & R(patch) & R(tap)).is_empty() and (R(patch) & self.stays - whole).is_empty()

    def _bad(self, found, area):
        """How much metal in this area is too close or too narrow. None for a short."""
        if not (found.metal & self.others).is_empty():
            return None
        rules = self.rig.base.rules[self.layer]
        near = R(area.enlarged(2 * rules.space))
        whole = ((found.metal + self.own + self.others) & R(area.enlarged(4 * rules.space))).merged()
        pairs = whole.space_check(rules.space).polygons() + whole.notch_check(rules.space).polygons()
        return (pairs & near).merged().area() + (found.metal.width_check(rules.width).polygons() & near).merged().area()

    def _links(self, d):
        """The run at its new place with one plain piece to each metal that stays, or None if a piece would not be clean."""
        found, links = self._slid(d, []), []
        for tap, patch in self.taps:
            if found is None:
                return None
            steps, options = self._steps(tap, patch, d.y), []
            if self._joined(found, tap, patch):
                bad = self._bad(found, patch + patch.moved(0, d.y))
                if not bad:
                    continue
                options.append((bad, 0, found, None))
            for step in steps:
                option = self._slid(d, [*links, step])
                if option is None or not self._joined(option, tap, patch):
                    continue
                area = patch + patch.moved(0, d.y)
                base, bad = self._bad(found, area), self._bad(option, area)
                if bad is not None and (base is None or bad <= base):
                    options.append((bad, len(options), option, step))
            if not options:
                return None
            _, _, found, step = min(options, key=lambda o: o[:2])
            if step is not None:
                links.append(step)
        return found

    def plan(self, d):
        rig, layer = self.rig, self.layer
        trans = self.trans
        found = self._links(trans * d)
        if found is None:
            fault = rig._fault(layer, self.net, (trans.inverted() * self.run).moved(d))
            return wire_follow.Plan((), (), (fault,)), []
        found = wire_follow._back(found, trans)
        entries = [[found.metal, self.net, [found], self.piece]]
        edit, lines = rig._write(layer, entries, tidy=True)
        still = [(layer, rig._inside(p)) for p in (found.metal & R(self.piece)).each_merged()]
        return wire_follow.Plan((edit,) if edit else (), tuple(lines or ()), ()), still

    def propose(self, d, changes, edits):
        plan, still = self.plan(d)
        return _Shifted(self.ed, self.rig, plan, still, changes, edits)


def _run(rig, layer, piece, body, trans, own):
    """The straight run that the grabbed body belongs to, in a frame with a vertical shift.

    Own is the metal of the grabbed shapes.
    """
    metal = R(piece).transformed(trans)
    body = trans * body
    beside = R()
    for y in (body.bottom - 1, body.top):
        beside += metal & R(B(body.left, y, body.right, y + 1))
    left, spans = body.left, []
    for box in sorted((p.bbox() for p in beside.each_merged()), key=lambda b: b.left):
        spans.append((left, box.left))
        left = max(left, box.right)
    spans.append((left, body.right))
    a, b = max(spans, key=lambda s: s[1] - s[0])
    covered = b - a < 2  # Another shape lies along the whole body.
    at = body.center().x if covered else (a + b) // 2
    run = wire_follow._run(metal, P(at, body.center().y), metal.bbox())
    if run is None:
        return None
    if covered:
        # Shapes that overlap with a small offset are one wire. A plate is not.
        if run.bottom > body.bottom or run.top < body.top or run.height() >= 2 * body.height():
            return None
    elif (run.bottom, run.top) != (body.bottom, body.top):
        return None
    # A cut or terminal beyond the grabbed part ends the run.
    width = run.height()
    left, right = run.left, run.right
    least, reach = width + rig.base.rules[layer].space, (own & R(run)).bbox()
    for p in (rig.held[layer].transformed(trans) & R(run)).each_merged():
        u, v = wire_follow._span(p.bbox().center().x, width, rig.grid)
        # A short end of the grabbed wire goes along. It would be left behind as a small step.
        if u + width / 2 >= body.right - width:
            v = max(v, body.right if v > body.right - width else v)
            right = min(right, v if run.right - v >= least else max(v, reach.right))
        elif u + width / 2 <= body.left + width:
            left = max(left, u if u - run.left >= least else min(u, reach.left))
    return B(left, run.bottom, right, run.top)


class Dragger:
    """Proposes the wire for each position of a native Partial."""

    def __init__(self, ed):
        self.ed = ed
        self.clear()

    def clear(self):
        self.base = self.rig = None
        self.section = self.key = None

    def _section(self, changes, edits):
        """The run under the selection, None to leave it to KLayout, or a reason."""
        ed, bodies = self.ed, []
        for key, (old, applied, new) in edits.items():
            if applied is not None or new is None or old[0] != new[0] or key[0] not in ed.base.tech.routing:
                return None, None
            found = grabbed(old[0], old[1], new[1])
            if found is None:
                return None, None
            bodies.append((key, *found))
        key, body, d = bodies[0]
        layer = key[0]
        if any(k[0] != layer or other != d for k, _, other in bodies):
            return None, None
        picked = tuple((k, b) for k, b, _ in bodies)
        axis = bool(d.y)
        if self.key == (picked, axis):
            return self.section, d
        self.key, self.section = (picked, axis), None
        if self.rig is None:
            self.rig = wire_follow.Rig(ed, (), frozenset(), self.base[2])
        rig = self.rig
        trans = pya.Trans() if axis else wire_follow._SWAP
        piece = next((p for p, _ in rig.pieces[layer] if (R(body) - R(p)).is_empty()), None)
        if piece is None:
            return None, None
        body = max((b for _, b, _ in bodies), key=lambda b: b.area())
        polygons = {k[1] for k, _, _ in bodies}
        run = _run(rig, layer, piece, body, trans, R(list(polygons)).transformed(trans))
        if run is None or any(not run.touches(trans * b) for _, b, _ in bodies):
            return None, None
        back = trans.inverted() * run
        around = R(piece) & R(back.enlarged(rig.grid))
        if any(not p.is_rectilinear() for p in around.each_merged()):
            return None, None
        state = self.base[2]
        owners = state.probe(layer, back.center()) or ({""} if state.loose(layer, back.center()) else ())
        if len(owners) != 1:
            return None, None  # Plain metal without a net is one wire as well.
        others = R([wire_follow._polygon(v) for v, _, _ in rig.shapes[layer]
                    if wire_follow._polygon(v) not in polygons])
        if others.interacting(R(back)).is_empty() and rig.held[layer].interacting(R(back)).is_empty():
            return None, None  # Only its own shape is attached.
        net, = owners
        self.section = Section(ed, rig, layer, net, piece, run, trans)
        return self.section, d

    def propose(self, changes, edits, *, fresh=False):
        """The checked replacement, a check only, or None for an ordinary edit."""
        ed = self.ed
        if not changes:
            return None
        if fresh or self.base is None or self.base[:2] != (ed.base, ed.geometry_generation):
            state = ed.read() if ed.stale else ed.base
            self.clear()
            self.base = ed.base, ed.geometry_generation, state
        slanted = _angled(edits)
        if slanted:
            faults = []
            for layer, old, new in slanted:
                if _bent(old, new, ed.base.grid):
                    faults.append(Violation("KEEP", pick(
                        "45° の角度と製造グリッドを保てません", "Cannot keep the 45° angle on the manufacturing grid"),
                        layer, new.bbox()))
            return _Native(ed, changes, faults)
        section, d = self._section(changes, edits)
        return section.propose(d, changes, edits) if section else None


def assess(ed, wires, changes, edits, ownership, *, final=False, matched=None):
    """Check the wire that would be drawn instead of the native result."""
    if wires.plan.faults:
        return list(wires.plan.faults), 0
    if wires.replaces:
        changes, edits = {}, {}
    return stock_candidate.assess(ed, {}, changes, edits, ownership, final=final, matched=matched, wires=wires)
