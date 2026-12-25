# SPDX-License-Identifier: GPL-3.0-or-later
"""Lead the stock Path around obstacles with the router of the dock.

A straight or 45° segment that is already legal stays with the native
correction. Everything else becomes a Manhattan route to the pointer. One
click fixes all of its bends.
"""
from . import budget, landmarks, native_snap, router, snap_pick, stock_click, stock_delete, stock_draw, wording
from .tech import Violation, pya

LOOSE = "\0unassigned"  # No real net can have this name.
TRIALS = 6
TRIAL_LIMIT = 0.04  # seconds of CPU time before no further snap target is tried


class _Result:
    def __init__(self, path, polygon, faults, summary, fault):
        self.path, self.polygon, self.faults, self.summary = path, polygon, faults, summary
        self.fault = fault  # Why a click cannot take this path.
        self.choice = None  # The landmark that its end goes to.


def _failure(fault):
    text = wording.pick("よけて通れる経路が見つかりません", "No way around found")
    detail = fault.message if fault.blocking or fault.rule in fault.message else f"{fault.rule} · {fault.message}"
    return Violation(*fault)._replace(message=f"{detail} · {text}")


class Walk(pya.QObject):
    def __init__(self, hooks):
        super().__init__()
        self.hooks, self.panel = hooks, hooks.panel
        self.vertical = False
        self.key = self.result = self.canvas = self.work = None
        self.marks = []  # What the wire on display has snapped to, see _mark.
        self.panel.detour.toggled += lambda *_: self.panel.tracking.refresh()

    def drawing(self):
        ed = self.hooks.ed
        return (self.panel.detour.checked and self.hooks._active(ed) and self.hooks.move is None
                and ed.view.mode_name() == "path")

    # Keys

    def _listen(self):
        canvas = self.panel.tracking._canvas()
        if canvas is not None and canvas != self.canvas:
            self.canvas = canvas
            canvas.installEventFilter(self)

    def eventFilter(self, obj, event):
        # No Python exception may cross the native Qt event dispatcher.
        try:
            return self._handle(event)
        except Exception as exc:
            self.panel.say(f"Walk around keys unavailable · {exc}", True)
            return False

    def _handle(self, event):
        ev, qt = pya.QEvent, pya.Qt
        kind = event.type()
        if kind not in (ev.ShortcutOverride, ev.KeyPress) or event.key() != ord("/"):
            return False
        # Some keyboards need Shift for a slash.
        other = qt.ControlModifier, qt.AltModifier, qt.MetaModifier
        if any(event.modifiers.testFlag(m) for m in other) or not self.drawing():
            return False
        if kind == ev.ShortcutOverride:
            event.accept()
        elif not event.isAutoRepeat():
            self.vertical = not self.vertical
            self.panel.tracking.refresh()
        return True

    # Path

    def route(self, path):
        """All points of the path to the pointer, or an empty path for the native way."""
        try:
            if self.drawing() and self.hooks.layer in self.hooks.ed.base.tech.routing and not path.is_round():
                self._listen()
                return self._route(path) or pya.Path()
        except Exception as exc:
            self.panel.say(f"Walk around unavailable · {exc}", True)
        self.key = self.result = None
        return pya.Path()

    def _route(self, path):
        hooks, tracking = self.hooks, self.panel.tracking
        ed = hooks.ed
        hooks._prepare()
        self._tie(list(path.each_point()), path)
        # The click right after a motion takes exactly what is on display.
        key = (hooks.work, ed.mode, hooks.layer, str(path), self.vertical, self.panel.snap.checked,
               tracking.released, native_snap.polygon_mode(ed), str(tracking.reference), landmarks.pixel_size(ed))
        if key != self.key or tracking.next_choice:
            hooks._clear_guides()
            hooks.answers, self.marks = {}, []
            self.result, self.key = self._solve(path), key
            if self.result and hooks.meet(self.result.polygon, lambda metal: self._place_on(self.result.path, metal)):
                hooks._clear_guides()
                hooks.answers, self.marks = {}, []
                self.result = self._solve(path)
            if self.result and hooks.contradicts(self.result.polygon):
                self.result.faults = hooks.judged(self.result.polygon)[0]
                if self.result.fault:
                    self.result.fault = _failure(next(f for f in self.result.faults if f.blocking))
            self.work = hooks.work
        elif self.result is not None and not hooks.guides:
            for choice, wire in self.marks:  # Every motion clears them, also one that changes nothing.
                self._paint(choice, wire)
        hooks.work = self.work
        result = self.result
        if result is None:
            return None
        hooks.width_probe = hooks.axis_input = hooks.snapped = None
        hooks.pending = result.polygon.dup(), result.faults, result.summary, result.polygon.dup()
        return result.path.dup()

    def _tie(self, points, path):
        """See the layout as a wire with these points does. The last one is the pointer."""
        fixed = path.dup()
        fixed.points = points[:-1]
        self.hooks.tie(points, fixed.polygon() if len(points) > 2 else None)

    @staticmethod
    def _place_on(path, metal):
        """How far along the wire this metal is."""
        points, way = list(path.each_point()), 0
        metal = metal.sized(path.width // 2)
        for a, b in zip(points, points[1:]):
            hits = pya.Edges(pya.Edge(a, b)) & metal
            if not hits.is_empty():
                return way + min(a.distance(p) for e in hits.each() for p in (e.p1, e.p2))
            way += a.distance(b)
        return way

    def _mark(self, choice, wire=None):
        """Show what the wire has snapped to, for as long as it stays the same."""
        self.marks.append((choice, wire))
        self._paint(choice, wire)

    def _paint(self, choice, wire):
        landmarks.paint(self.hooks.ed, self.hooks.guides, [choice], choice.point, wire=wire)

    def _net(self, points, path):
        """The net so far, or that of the target. None leaves the path to KLayout."""
        work, layer = self.hooks.work, self.hooks.layer
        start, target = points[-2:]
        nets = set(work.probe(layer, start))
        if len(points) > 2:
            fixed = path.dup()
            fixed.points = points[:-1]
            nets |= stock_click._nets(work, layer, pya.Region(fixed.polygon()))
        if not nets and work.has_conductor(layer, start):
            return None
        nets = nets or set(work.probe(layer, target))
        return LOOSE if not nets else next(iter(nets)) if len(nets) == 1 else None

    def _outline(self, path):
        hooks = self.hooks
        outline = None
        if hooks.ed.snaps and self.panel.snap.checked:
            try:
                outline = hooks._path_outline(path)
            except ValueError:
                pass
        return outline[0] if outline else path.polygon()

    def _check(self, path):
        polygon = self._outline(path)
        if self.hooks.contradicts(polygon):
            # No rule can make this one legal. Only what is on display in the end needs all of them.
            return polygon, [Violation("SHORT", "Short", self.hooks.layer, polygon.bbox())], ""
        return polygon, *self.hooks.judged(polygon)

    def _stops(self, fault, net):
        # A later segment can still reach a net or complete a gate.
        if (fault.later or fault.rule in self.hooks.work.process.completion_rules
                or net == LOOSE and fault.rule == "UNKNOWN"):
            return False
        return fault.blocking or self.hooks.ed.stops_drawing

    def _solve(self, path):
        hooks = self.hooks
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        points = list(path.each_point())
        start, target = points[-2:]
        width, grid = path.width, work.grid
        if start == target or width < work.rules[layer].width or width % grid:
            return None
        net = self._net(points, path)
        if net is None:
            return None
        odd = width % (2 * grid) == grid
        d = target - start
        direct = not d.x or not d.y or (
            abs(d.x) == abs(d.y) and native_snap.polygon_mode(ed) in ("any", "", "global", "diagonal"))
        if direct and not odd:
            faults = [f for f in self._check(path)[1] if self._stops(f, net)]
            if not faults:
                return None

        def bent(q):
            """Points of a clear route to q, or None."""
            if odd:
                found = router.odd_detour(work, net, layer, [router.grid_vertex(p, grid) for p in points[:-1]],
                                          q, width, self.vertical)
                return router.centerline(found, width, grid) if found else None
            if q in straight:
                return points[:-1] + [q]
            leg = router.route(work, net, layer, start, q, width, self.vertical)
            return points[:-1] + leg[1:] if leg else None

        left, trials, straight, worst = budget.Budget(TRIAL_LIMIT), 0, [], None
        for choice, q, plain in self._targets(path, points, net, odd):
            # Skip landmarks when it takes too long, never the pointer itself.
            if (choice is not None and choice.kind != "Clearance" and trials
                    and (trials >= TRIALS or left.spent())):
                continue
            trials += 1
            straight = [q] if plain else []
            found = bent(q)
            if not found:
                continue
            trial = path.dup()
            trial.points = found
            polygon, faults, summary = self._check(trial)
            stop = next((f for f in faults if self._stops(f, net)), None)
            if stop is not None:
                worst = worst or _Result(trial, polygon, faults, summary, _failure(stop))
                continue
            text = [summary] if summary else []
            if choice is not None:
                self._mark(choice)
                text.append(self.panel.tracking.accept(choice))
            if len(found) > len(points):
                text.append(wording.pick("障害物をよけた経路", "Walk around") if len(found) > len(points) + 1
                            else wording.pick("折れ点を1つ追加", "One bend added"))
            return _Result(trial, polygon, faults, " · ".join(text), None)
        return worst or self._blocked(path, points, net, odd)

    def _targets(self, path, points, net, odd):
        """Pairs of a landmark and an end point, best first, and whether it needs no bend."""
        hooks = self.hooks
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        start, target = points[-2:]
        if odd:
            start = router.grid_vertex(start, work.grid)
        if not ed.snaps or not self.panel.snap.checked or self.panel.tracking.released:
            yield None, target, False
            return
        steps = native_snap.pitches(ed)
        tol = round(snap_pick.ENTER * snap_pick.pixel(ed))
        cluster = work._cluster(layer, target)
        q = native_snap.aligned(target, steps)
        dx, dy = abs(target.x - start.x), abs(target.y - start.y)
        # Remove the jitter of a hand before it becomes a tiny jog.
        if 0 < min(dx, dy) <= min(tol, max(dx, dy) // 5):
            near = pya.Point(start.x, q.y) if dx < dy else pya.Point(q.x, start.y)
            if near != start and work._cluster(layer, near) == cluster:
                yield None, near, False
        if not odd and native_snap.polygon_mode(ed) in ("any", "", "global"):
            diagonal = native_snap.diagonal_target(path, target, steps, tol)
            if diagonal is not None and work._cluster(layer, diagonal) == cluster:
                yield None, diagonal, True
        choices = hooks.ordered(ed, layer, hooks._near(ed, layer, target, steps, anchor=start))
        free = landmarks.Candidate(work.snap(net, layer, q, tol, path.width // 2), "Clearance")
        for choice in choices:
            p = choice.point
            if p != start and p == native_snap.aligned(p, steps) and (
                    work._cluster(layer, p) == cluster
                    or cluster is None and choice.source == layer and not choice.axis):
                yield choice, p, False
        if work._cluster(layer, q) == cluster and q != start:
            yield None, q, False
        p = router.grid_vertex(free.point, work.grid) if odd else free.point
        if p not in (q, start) and p == native_snap.aligned(p, steps) and work._cluster(layer, p) == cluster:
            yield free, p, False

    def _blocked(self, path, points, net, odd):
        """Show the direct way in red, together with what is in it."""
        work, (start, target) = self.hooks.work, points[-2:]
        found = points[:-1]
        if start.x != target.x and start.y != target.y:
            found = found + [pya.Point(start.x, target.y) if self.vertical else pya.Point(target.x, start.y)]
        found = found + [target]
        if odd:
            grid = work.grid
            found = router.centerline([router.grid_vertex(p, grid) for p in found], path.width, grid)
        trial = path.dup()
        trial.points = found
        polygon, faults, summary = self._check(trial)
        stops = [f for f in faults if self._stops(f, net)]
        if not stops:
            # Only advisory findings, e.g. in Notify mode.
            return _Result(trial, polygon, faults, summary, None)
        fault = min(stops, key=lambda f: (f.rule != "SHORT", not f.blocking))
        return _Result(trial, polygon, faults, summary, _failure(fault))

    # Click

    def owns(self, path):
        return self.result is not None and self.drawing() and self.result.path == path

    def assess(self, path):
        """Return ``(fault or None, parent veto)`` for a click on the route on display."""
        result, hooks = self.result, self.hooks
        if result.fault is not None:
            return result.fault, False
        ed = hooks.ed
        # The preview does not know a changed parent.
        if not ed.parent or not stock_delete.ready(ed):
            return None, False
        polygon = self._outline(path)
        container = pya.Shapes()
        added = [container.insert(polygon)]
        faults, parent = stock_delete.shape_faults(
            ed, lambda top: stock_draw._apply(ed, top, hooks.layer, hooks.draw_index, [], added), preview=False)
        loose = LOOSE if any(f.rule == "UNKNOWN" for f in result.faults) else ""
        return next((f for f in faults if self._stops(f, loose)), None), parent
