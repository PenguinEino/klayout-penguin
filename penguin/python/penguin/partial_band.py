# SPDX-License-Identifier: GPL-3.0-or-later
"""The range in which a native Partial edge can be placed, drawn as a band.

The ends come from the same detached replay that decides the final click, not
from an estimate of the rules. Each search starts from a position known to be
legal and walks outwards over the places where a verdict can change. It then
bisects down to one grid step. The replay runs in small timer slices, so it
never holds up the pointer or a click, and any edit discards the result.
"""
import time
from typing import NamedTuple

from . import dimension, move_window, native_snap, shared_snap, stock_candidate, stock_move, ui, wire_drag, wording
from .tech import pya

_PROBES = 40  # Replays per side. Beyond them the end is reported as open.
_REST = 200  # ms without motion before a slow replay
_SLOW = 0.04  # s that a replay may take while the pointer moves


def _rings(value):
    if isinstance(value, pya.SimplePolygon):
        return [list(value.each_point())]
    return [list(value.each_point_hull())] + [list(value.each_point_hole(i)) for i in range(value.holes())]


class _Motion:
    """One selected shape as a function of a signed shift along one axis."""

    def __init__(self, kind, old, new):
        self.kind, self.old = kind, old
        if kind == "box":
            before, after = [old.p1, old.p2], [new.p1, new.p2]
            # A corner of a box is a coordinate pair of two different sides.
            deltas = [b - a for a, b in zip(before, after)]
            self.moved = tuple((bool(d.x), bool(d.y)) for d in deltas)
        elif kind == "path":
            before, after = list(old.each_point()), list(new.each_point())
            if len(before) != len(after) or old.width != new.width:
                raise ValueError("Changed path")
            deltas = [b - a for a, b in zip(before, after)]
            self.moved = tuple(d != pya.Vector() for d in deltas)
        else:
            # Contours restart at their lowest point, so match by position.
            before = {p for ring in _rings(old) for p in ring}
            after = {p for ring in _rings(new) for p in ring}
            gone, came = sorted(before - after), sorted(after - before)
            if len(gone) != len(came):
                raise ValueError("Changed contour")
            deltas = [b - a for a, b in zip(gone, came)]
            self.moved = frozenset((p.x, p.y) for p in gone)
        steps = {(d.x, d.y) for d in deltas if d != pya.Vector()}
        if len(steps) != 1:
            raise ValueError("Not one displacement")
        (x, y), = steps
        if x and y:
            raise ValueError("Not along one axis")
        self.span = abs(x or y)
        self.unit = pya.Vector((x > 0) - (x < 0), (y > 0) - (y < 0))

    def flip(self):
        self.unit = -self.unit

    @property
    def key(self):
        return self.kind, self.old, self.moved, self.unit.x, self.unit.y

    def value(self, shift):
        """The native shape after this shift, or None when it collapses."""
        d = self.unit * shift
        if self.kind == "box":
            p, q = (point + pya.Vector(d.x if x else 0, d.y if y else 0)
                    for point, (x, y) in zip((self.old.p1, self.old.p2), self.moved))
            return pya.Box(p, q) if p.x < q.x and p.y < q.y else None
        if self.kind == "path":
            path = self.old.dup()
            path.points = [p + d if m else p for p, m in zip(self.old.each_point(), self.moved)]
            return path
        rings = [[p + d if (p.x, p.y) in self.moved else p for p in ring] for ring in _rings(self.old)]
        if self.kind == "simple_polygon":
            return pya.SimplePolygon(rings[0])
        poly = pya.Polygon(rings[0])
        for hole in rings[1:]:
            poly.insert_hole(hole)
        return poly

    def polygon(self, shift):
        value = self.value(shift)
        if value is None or isinstance(value, pya.Polygon):
            return value
        return pya.Polygon(value) if isinstance(value, pya.Box) else (
            value.polygon() if self.kind == "path" else pya.Polygon(list(value.each_point())))

    def edges(self, step):
        """The moving sides at the original position, across the axis."""
        a, b = self.polygon(0), self.polygon(step) or self.polygon(-step)
        if b is None:
            return []
        gone = set(a.each_edge()) - set(b.each_edge())
        return [e for e in gone if (e.dy() == 0 if self.unit.y else e.dx() == 0)]


class End(NamedTuple):
    """The last legal shift, and what refuses the next grid step."""
    shift: int
    fault: object  # None when nothing was found up to here.


class _Search:
    """Find the legal run around ``anchor``. Each step does one replay at most."""

    def __init__(self, gesture, anchor):
        self.gesture, self.anchor = gesture, anchor
        self.low = self.high = None
        self.known = {anchor: None}
        self.failed = False
        self.steps = self._run()

    def covers(self, shift):
        return (self.low is not None and self.high is not None
                and self.low.shift <= shift <= self.high.shift)

    def advance(self):
        """Return False when the search is over."""
        try:
            next(self.steps)
            return True
        except StopIteration:
            return False

    def _run(self):
        if self.anchor:
            del self.known[self.anchor]
            yield
            if self._blocked(self.anchor):
                self.failed = True
                return
        for sign in (1, -1):
            end = yield from self._side(sign)
            if sign > 0:
                self.high = end
            else:
                self.low = end

    def _blocked(self, shift):
        if shift not in self.known:
            self.known[shift] = self.gesture.verdict(shift)
        return self.known[shift]

    def _side(self, sign):
        g, legal, blocked = self.gesture, self.anchor, None
        count = 0
        for shift in g.probes(self.anchor, sign):
            if count == _PROBES:
                return End(legal, None)
            count += 1
            yield
            if self._blocked(shift):
                blocked = shift
                break
            legal = shift
        if blocked is None:
            return End(legal, None)
        while abs(blocked - legal) > g.step:
            middle = legal + sign * (abs(blocked - legal) // g.step // 2) * g.step
            yield
            if self._blocked(middle):
                blocked = middle
            else:
                legal = middle
        return End(legal, self.known[blocked])


class _Gesture:
    """The selected edges, their occurrences and the final check for a shift."""

    def __init__(self, ed, move, context, motions, groups):
        self.ed, self.move, self.context = ed, move, context
        self.motions = motions  # [(definition or None, shape key, motion)]
        self.groups = groups    # {definition or None: [(shape key, original, motion)]}
        first = motions[0][2]
        self.axis = 0 if first.unit.x else 1
        self.step = native_snap.pitches(ed)[self.axis]
        self.edges = [(where, key, m, m.edges(self.step)) for where, key, m in motions]
        if ed.parent:
            self.scopes = {None: shared_snap.placements(ed, None, move._caller_base())}
        else:
            self.scopes = {
                where: [shared_snap.partial_snap.Placement(path, trans, ed.base)
                        for path, trans in stock_candidate.placements(ed.top, where)]
                for where in groups if where is not None}
            self.scopes[None] = shared_snap.placements(ed)
        box = ed.view.box()
        self.reach = 2 * round(max(box.width(), box.height(), 10) / ed.dbu)

    def verdict(self, shift):
        """The fault that would stop the final click at this shift, or None."""
        ed = self.ed
        parts = {}
        for where, items in self.groups.items():
            changes, edits = {}, {}
            for key, original, motion in items:
                value, poly = motion.value(shift), motion.polygon(shift)
                if poly is None or not poly.num_points_hull() or not poly.area2():
                    return stock_move.Violation("EMPTY", "Empty shape", key[0], key[1].bbox())
                changes[key] = poly
                edits[key] = original, None, (motion.kind, value)
            parts[where] = changes, edits
        if list(parts) == [None] and ed.keep_connected:
            # The neighbours of a wire section move too. Check the whole wire.
            wires = self.move.dragger.propose(*parts[None])
            if wires:
                faults, _ = wire_drag.assess(ed, wires, *parts[None], stock_move._ownership, final=True,
                                             matched=None if ed.stale else ed.base)
                return self._first(faults)
        if list(parts) == [None]:
            # The hover check proves when a neighbourhood decides alone. A
            # large layout is then not extracted again for every position.
            changes = parts[None][0]
            window = move_window.isolate(ed, changes)
            if window is not None:
                return self._first(self.move._evaluate_full(changes, window))
        changes, edits = parts.pop(None, ({}, {}))
        try:
            faults, _ = stock_candidate.assess(
                ed, {}, changes, edits, stock_move._ownership, nested=parts, final=True,
                matched=None if ed.dirty else ed.base)
        except stock_move.editor.OutsideScope as exc:
            return stock_move.Violation("UNSUPPORTED", str(exc), "", ed.top.bbox())
        return self._first(faults)

    def slow(self):
        """Will the first replay take long? It then waits for the pointer to rest, like the ones after it.

        A replay of the whole layout extracts it twice and judges both states, for a child its parent as well.
        The neighbourhood of a few shapes is quick in any layout.
        """
        ed = self.ed
        if 3 * (ed.reading + (ed.parent.reading if ed.parent else 0)) <= _SLOW:
            return False
        if list(self.groups) != [None] or ed.keep_connected and self.move.wires:
            return True
        changes = {key: motion.polygon(self.step) for key, _, motion in self.groups[None]}
        return any(poly is None for poly in changes.values()) or move_window.isolate(ed, changes) is None

    def _first(self, faults):
        return next((f for f in faults if f.blocking or self.ed.stops_drawing), None)

    def probes(self, anchor, sign):
        """Shifts just before and after every facing edge, going outwards.

        A clearance, notch or enclosure fails next to the edge that causes
        it, so a gap that closes again behind the edge is not stepped over.
        """
        step = self.step
        done = 0
        size = max(4 * step, 10 * max(r.space for r in self.ed.base.rules.values()))
        yield anchor + sign * step
        last = step
        while done < self.reach:
            until = min(done + size, self.reach)
            for distance in sorted(self._heights(anchor, sign, done, until)):
                for near in ((distance - 1) // step * step, (distance // step + 1) * step):
                    if last < near <= self.reach:
                        last = near
                        yield anchor + sign * near
            done, size = until, 2 * size
        end = self.reach // step * step
        if end > last:
            yield anchor + sign * end

    def _heights(self, anchor, sign, start, end):
        """Distances from the moving sides to vertices ahead of them."""
        result = set()
        for where, _, motion, edges in self.edges:
            axis = motion.unit * sign
            for edge in edges:
                at = edge.moved(motion.unit * anchor)
                strip = at.moved(axis * start).bbox() + at.moved(axis * end).bbox()
                for place in self.scopes[where]:
                    back = place.trans.inverted()
                    query = strip.transformed(place.trans)
                    for shapes in place.base._raw.values():
                        for shape in shapes.each_touching(query):
                            for line in shape.polygon.transformed(back).each_edge():
                                if line.bbox().touches(strip):
                                    for p in (line.p1, line.p2):
                                        d = (p - at.p1).sprod(axis)
                                        if start < d <= end:
                                            result.add(d)
        return result


def _describe(move):
    """Read the last native batch as shifted shapes, or raise ValueError."""
    context, instances, changes, edits = move.final
    batches = {None: (changes, edits)} if changes else {}
    batches.update(move.nested)
    if instances or not batches:
        raise ValueError("Not an edge edit")
    motions, groups = [], {}
    for where, (_, values) in batches.items():
        for key, (original, _, modified) in values.items():
            if modified is None or modified[0] != original[0]:
                raise ValueError("Not an edge edit")
            motion = _Motion(original[0], original[1], modified[1])
            motions.append((where, key, motion))
            groups.setdefault(where, []).append((key, original, motion))
    span, first = motions[0][2].span, motions[0][2].unit
    if any(m.span != span for _, _, m in motions):
        raise ValueError("Different displacements")
    if first.x + first.y < 0:
        span = -span
        for _, _, motion in motions:
            motion.flip()
    for where, key, motion in motions:
        wanted = batches[where][1][key][2][1]
        if motion.value(span) != wanted:
            raise ValueError("Cannot reproduce the native edit")
    return context, span, motions, groups


class Band:
    """Owned by the stock preview. Never supplies geometry to an edit."""

    def __init__(self, panel):
        self.panel = panel
        self.marks = []
        self.timer = pya.QTimer()
        self.timer.singleShot = True
        self.timer.timeout += self._tick
        self.clear()

    def clear(self):
        self.timer.stop()
        self.panel.clear(self.marks)
        self.gesture = self.key = self.search = self.shown = None
        self.shift, self.legal, self.runs, self.refused = None, False, [], set()
        self.text = ""
        self.slow = self.faulty = False

    def _hide(self):
        self.panel.clear(self.marks)
        self.shown, self.text = None, ""

    def repaint(self):
        """After the switch for the details. The search itself also serves the snap."""
        self._hide()
        if self.gesture is not None:
            self._show()

    @property
    def busy(self):
        return self.search is not None

    def update(self, ed, move, faults):
        """Follow one native Partial batch. A failure never stops the edit."""
        try:
            self._follow(ed, move, faults)
        except Exception as exc:
            self._fail(exc)

    @staticmethod
    def _key(ed, context, motions):
        return context, (ed.keep_connected, *((where, *m.key) for where, _, m in motions))

    def _position(self, move):
        """The shift of this batch if the finished search applies to it."""
        try:
            context, shift, motions, _ = _describe(move)
        except ValueError:
            return None
        return shift if self.runs and self.key == self._key(move.ed, context, motions) else None

    def allows(self, move):
        shift = self._position(move)
        return shift is not None and any(run.covers(shift) for run in self.runs)

    def back(self, move):
        """The way back to the nearest legal position, or None."""
        shift = self._position(move)
        if shift is None or shift not in self.refused and self.legal_at(move, shift):
            return None
        end = min((e.shift for run in self.runs for e in (run.low, run.high)), key=lambda s: abs(s - shift))
        return self.gesture.motions[0][2].unit * (end - shift)

    def legal_at(self, move, shift):
        """Another range can begin behind an obstacle."""
        if any(run.covers(shift) for run in self.runs):
            return True
        known = move.drags[1].get(tuple(move.final[2].items())) if move.drags else None
        return known is None or not any(f.blocking or move.ed.stops_drawing for f in known[0])

    def _fail(self, exc):
        self._hide()
        self.search = None
        self.text = (wording.pick("動かせる範囲は未判定", "Range not checked") + f" · {exc}"
                     if self.panel.details.checked else "")
        self._say()

    def _follow(self, ed, move, faults):
        # Search only for a new selection or another legal range.
        if not move.final or ed.internal or ed.parent and (
                not ed.parent.protect or ed.parent.mode != ed.mode):
            self.clear()
            return
        try:
            context, shift, motions, groups = _describe(move)
        except ValueError:
            # Contours can merge vertices for one pointer position, and a
            # diagonal drag has no single range. Keep the finished search.
            shift = self._resume(move)
            if shift is None:
                self._hide()
                return
        else:
            key = self._key(ed, context, motions)
            if self.key != key:
                self.clear()
                self.key, self.gesture = key, _Gesture(ed, move, context, motions, groups)
                self.slow = self.gesture.slow()
                self._start(0)
        self.shift = shift
        self.legal = not any(f.blocking or ed.stops_drawing for f in faults)
        self.faulty = bool(faults)
        if self.search is None:
            self._follow_pointer()
        elif self.slow:
            # One replay takes long here. Wait until the pointer rests.
            self.timer.start(_REST)
        self._show()

    def _follow_pointer(self):
        """Beyond a same-net notch another range can begin."""
        if self.legal and self.shift not in self.refused and not any(r.covers(self.shift) for r in self.runs):
            self._start(self.shift)

    def _resume(self, move):
        """The shift of a batch whose vertices do not match one to one."""
        g = self.gesture
        if g is None or move.final[0] != g.context:
            return None
        batches = {None: move.final[2:], **move.nested}
        where, key, motion = g.motions[0]
        wanted = batches.get(where, ({}, {}))[0].get(key)
        if wanted is None or not g.edges[0][3]:
            return None
        start = g.edges[0][3][0].p1
        for shift in {(p - start).sprod(motion.unit) for ring in _rings(wanted) for p in ring}:
            if all(m.polygon(shift) == batches.get(w, ({}, {}))[0].get(k) for w, k, m in g.motions):
                return shift
        return None

    def _start(self, anchor):
        self.search = _Search(self.gesture, anchor)
        self.timer.start(_REST if self.slow else 30)

    def _reextracted(self):
        """Search again when only the extraction of the same shapes is new.

        The dock extracts shortly after an edit or Undo. The pointer may
        already rest on the next edge, and no further event would restart
        the search. Changed geometry has cleared the band before this.
        """
        g = self.gesture
        context = g.move._context()
        # Positions 0 and 5 hold the extractions of the cell and its parent.
        if len(context) != len(g.context) or any(
                a != b for i, (a, b) in enumerate(zip(g.context, context)) if i not in (0, 5)):
            return False
        shift, legal, slow, key = self.shift, self.legal, self.slow, self.key
        self.clear()
        self.shift, self.legal, self.slow, self.key = shift, legal, slow, (context, key[1])
        self.gesture = _Gesture(g.ed, g.move, context, g.motions, g.groups)
        self._start(0)
        return True

    def _tick(self):
        g, search = self.gesture, self.search
        if g is None or search is None:
            return
        ed = g.ed
        try:
            # Any change since the search began makes its verdicts stale.
            if (ed.view._destroyed() or ed.internal or not ed.protect or ed.view.is_transacting()
                    or g.context != g.move._context() and not self._reextracted()):
                self.clear()
                return
            g, search = self.gesture, self.search
            started = time.monotonic()
            more = search.advance()
            slow = time.monotonic() - started > _SLOW
            if more:
                # The pointer may still move after the first slow replay.
                self.timer.start(_REST if slow and not self.slow else 0)
            self.slow = self.slow or slow
            if more:
                return
            self.search = None
            if search.failed:
                self.refused.add(search.anchor)
            else:
                self.runs.append(search)
            self._follow_pointer()
            self._show()
        except Exception as exc:
            self._fail(exc)

    def _show(self):
        if not self.runs:
            return

        def away(run):
            return max(run.low.shift - self.shift, self.shift - run.high.shift, 0)

        run = min(self.runs, key=away)
        if run is not self.shown:
            self._hide()
            self.shown = run
            self._paint(run)
        for mark in self.marks:
            if isinstance(mark, dimension.Tint):
                mark.weaken(self.faulty)
        self._say()

    def _say(self):
        if self.text:
            self.panel.stock_preview.append(self.text)

    def _paint(self, run):
        g, ed = self.gesture, self.gesture.ed
        dbu, low, high = ed.dbu, run.low, run.high
        stuck = low.shift == high.shift
        for where, _, motion, edges in g.edges:
            for place in g.scopes[where]:
                # A child is drawn in its own frame, a nested shape in the root.
                trans = pya.ICplxTrans() if ed.parent else place.trans
                for edge in edges:
                    a, b = (edge.moved(motion.unit * end.shift).transformed(trans) for end in (low, high))
                    if not stuck:
                        self.marks.append(dimension.Tint(
                            ed.view, pya.Polygon([a.p1, a.p2, b.p2, b.p1]).to_dtype(dbu), ui.GOLD))
                if ed.parent:
                    break
        if not self.panel.details.checked:
            return
        for end in (low, high):
            if end.fault is not None:
                self._limit(end)
        if stuck:
            reasons = dict.fromkeys(wording.limit(e.fault) for e in (low, high) if e.fault is not None)
            self.text = wording.pick("この辺は動かせません", "This edge cannot move") + " · " + " / ".join(reasons)
        else:
            name, parts = "Δ" + "xy"[g.axis], []
            for sign, end in (("≥", low), ("≤", high)):
                parts.append(f"{name} {sign} {end.shift * dbu:+g} µm ({wording.limit(end.fault)})" if end.fault
                             else f"{name} {sign} {end.shift * dbu:+g} µm ("
                             + wording.pick("ここまで限界なし", "no limit up to here") + ")")
            self.text = wording.pick("動かせる範囲", "Movable range") + " " + " · ".join(parts)

    def _limit(self, end):
        """Mark the peer that stops the next step. The dock names its rule."""
        g, ed = self.gesture, self.gesture.ed
        fault, ahead = end.fault, end.shift + (g.step if end is self.shown.high else -g.step)
        moving = [e.moved(m.unit * ahead) for w, _, m, edges in g.edges for e in edges
                  if ed.parent or w is None]
        peers = [e for e in fault.edges if not e.is_degenerate() and not any(
            m.contains(e.p1) and m.contains(e.p2) for m in moving)]
        for edge in peers:
            self._mark(edge.to_dtype(ed.dbu), ui.GOLD, 4)
        if not peers and not fault.box.empty():
            self._mark(fault.box.enlarged(ed.base.grid).to_dtype(ed.dbu), ui.GOLD, 2)

    def _mark(self, shape, color, width, dither=1):
        marker = pya.Marker(self.gesture.ed.view)
        marker.color, marker.line_width, marker.dither_pattern = color, width, dither
        marker.set(shape)
        self.marks.append(marker)
