# SPDX-License-Identifier: GPL-3.0-or-later
"""Bring moved metal to the minimum spacing from other metal.

The area of the stock Path is grown by the reversed shapes that move. What
results is the set of all illegal displacements, so a drag has the same borders
as the end of a wire: beside one neighbor and in the corner of two. Metal of the
same net can be joined, so only the gap around it is illegal. Its other border is
where both touch. Borders and lines of other shapes are places like any other, see
snap_pick. The caller checks each answer on its own.
"""
import pya

from . import alignment, convex_sum, landmarks, native_snap, partial_snap, snap_pick
from .path_keepout import Zone
from .path_walk import LOOSE
from .snap_pick import RULE, Place

LIMIT = 24  # Shapes in one selection.


def _at(point, axis):
    return point.y if axis else point.x


class _Closed(Zone):
    """The illegal displacements, and those at which the selection touches other metal of its own net."""

    def __init__(self, region, grid, joined):
        """``joined``: a region for each piece of that metal."""
        super().__init__(region, grid)
        self.joined = [pya.Shapes() for _ in joined]
        for shapes, area in zip(self.joined, joined):
            shapes.insert(area)

    def joins(self, p):
        """The pieces of metal that the selection touches there, by number."""
        spot = pya.Box(p, p)
        return {i for i, shapes in enumerate(self.joined) if any(s.polygon.inside(p) for s in shapes.each_touching(spot))}

    def meets(self, p, axis):
        """Is p where the contact begins on the way along an axis? Deeper inside, only other metal has a border."""
        d = pya.Vector(1 - axis, axis)
        return bool(self.joins(p) - (self.joins(p + d) & self.joins(p - d)))


class Spacing:
    """The illegal displacements of one selection, computed once."""
    straight = True  # A drag along an axis or at 45° keeps its direction.
    whole = frozenset()  # (layer, polygon) of the shapes that the edit draws anew, those that follow as well.

    def __init__(self, steer):
        self.steer, self.key, self.zone = steer, None, None
        self.seen = self.found = None

    def lines(self, ed, changes, target, grid):
        return alignment.moving(ed, "move" if self.straight else "paste", changes, target, grid)

    def _zone(self, ed, changes):
        work = ed.base
        view = ed.view.box().to_itype(ed.dbu)
        key = work, tuple(changes), str(view)
        if self.key != key:
            self.key, self.zone = key, None
            self.zone = self._compute(ed, work, changes)
        return self.zone

    def prepare(self, ed, edits):
        """Compute the borders before the first motion."""
        if all(key[0] in ed.base.tech.routing for key in edits):
            self._zone(ed, edits)

    def _lines(self, ed, changes, target, grid):
        """lines(). KLayout sends each place several times per motion."""
        shown = [landmarks.displays(ed, layer) for layer in sorted({key[0] for key in changes})]
        key = (ed.base, tuple(changes.items()), target.dup(), grid.dup(), str(ed.view.box()), snap_pick.pixel(ed),
               ed.view.get_config("edit-move-angle-mode"), shown, self.whole)
        if self.seen != key:
            self.seen = None
            self.found = self.lines(ed, changes, target, grid)
            self.seen = key
        return self.found

    def _compute(self, ed, work, changes):
        if len(changes) > LIMIT:
            return None
        blocked, held = pya.Region(), self.steer.area
        own = {}  # For each piece of metal of the same net the gap around it, and where the selection joins it.
        try:
            for key in changes:
                layer, poly = key[:2]
                work = ed.base.joined([ed.base._cluster(layer, poly.point_hull(0))])
                owner = self._owner(work, key)
                if owner is None:
                    return None
                wide = not work.process.wide_region(layer, pya.Region(poly)).is_empty() if layer in work.tech.wide else False
                width = round(work.tech.wide[layer][0] / ed.dbu) if wide else work.rules[layer].width
                area = self.steer._place(ed, work, layer, width // (2 * work.grid) * 2 * work.grid, 0, *owner)
                back = poly.transformed(pya.Trans(pya.Trans.R180))
                blocked += area.region.minkowski_sum(back)
                for piece, metal, space in self._own(ed, area, changes, wide):
                    gap, joined = own.setdefault((layer, piece), (pya.Region(), pya.Region()))
                    joined.insert(metal.minkowski_sum(back))
                    gap.insert(convex_sum.grown(metal, space).merged().minkowski_sum(back))
        except ValueError:
            return None  # Too many shapes in the window.
        finally:
            self.steer.area = held
        for gap, joined in own.values():
            blocked += gap - joined  # What it touches does not hold it off. Another piece still does.
        return _Closed(blocked.merged(), work.grid, [joined.merged() for _, joined in own.values()])

    def _own(self, ed, area, changes, wide):
        """Metal of the same net that stays, as (piece, metal, spacing). The selection has left its old place."""
        work, layer = area.work, area.layer
        left = partial_snap.vacated(ed, changes, layer, [key[1] for key in changes if key[0] == layer] if self.straight else [])
        found = {False: pya.Region(), True: pya.Region()}
        for shape in area.own.each():
            metal = pya.Region(shape.polygon)
            if left.bbox().touches(shape.bbox()):
                metal -= left
            flag = wide or layer in work.tech.wide and not work.process.wide_region(layer, metal).is_empty()
            found[flag] += metal
        pieces = list((found[False] + found[True]).merged().each())
        return [(piece.hash(), part, work.clearance(layer, flag))
                for flag, metal in found.items() if not metal.is_empty() for piece in pieces
                if not (part := metal if len(pieces) == 1 else metal & pya.Region(piece)).is_empty()]

    def _owner(self, work, key):
        """The net and the own clusters of a shape, for the area. None if nobody knows what it is part of."""
        at = key[0], key[1].point_hull(0)
        nets = work.probe(*at)
        if not nets and work.loose(*at):
            return LOOSE, frozenset((work._cluster(*at),))  # Plain metal keeps clear of all other metal.
        return (next(iter(nets)), None) if len(nets) == 1 else None

    def place(self, ed, changes, target, grid, kept, allowed):
        """(offset, trial, places) of the best place for a selection that moves. None if nothing pulls, False if this
        kind of selection has no borders.

        ``allowed(offset, trial, joins)`` can refuse a place. ``joins`` tells that it is where the selection first
        touches metal of its own net, from a pointer in the gap before. ``kept`` are the displacements of the last answer.
        """
        drag = target.to_itype(ed.dbu) - pya.Point()
        metal = {key: poly for key, poly in changes.items() if key[0] in ed.base.tech.routing}
        if (not metal or self.straight and len(metal) < len(changes)
                or self.straight and (not drag.x and not drag.y or alignment.slanted(ed, drag))):
            return False
        found = self._lines(ed, changes, target, grid)
        zone = found and self._zone(ed, metal)
        if not zone:
            return False
        lines, trial = found
        steps, px = native_snap.pitches(ed, grid), snap_pick.pixel(ed)
        rule = Place(0, RULE, room=min(ed.base.clearance(key[0], False) for key in metal))
        way = drag if self.straight else pya.Vector(1, 1)  # It can go along each axis that is not zero.
        far, moves = round(snap_pick.SEARCH * px), (bool(way.x), bool(way.y))
        at = pya.Point() + drag
        level, touched = native_snap.aligned(at, steps), zone.joins(at)
        inside = zone.hits(at)

        def held(q, axis):
            """Is this the border that holds the selection already? It slides along a slope."""
            return axis in kept and abs(_at(q, axis) - kept[axis]) <= snap_pick.APART * px

        def meets_first(q):
            """From the gap around a piece of metal to where the selection just touches it, without leaving another one."""
            return inside and touched < zone.joins(q)

        def border(p, axis):
            """The nearest borders on an axis along which the user moves. Where metal touches is a line instead."""
            found = [zone.pull(p, p, axis, far, steps[axis], (sign,)) for sign in (1, -1)] if moves[axis] else ()
            return [rule._replace(at=to) for to in found
                    if to is not None and not zone.meets(pya.Point(p.x, to) if axis else pya.Point(to, p.y), axis)]

        def free(q):
            return ((q != pya.Point() or not self.straight) and q == native_snap.aligned(q, steps) and not zone.hits(q)
                    and allowed(q - at, trial(q - at), meets_first(q)))

        starts = [level]
        if inside:
            # Out of one border first. It decides, and another one or a line may lie beside it.
            found = []
            for q in self._out(zone, at, way, steps, round(snap_pick.reach(rule, px, True) + max(steps) / 2)):
                holds = all(held(q, axis) for axis in (0, 1) if _at(q, axis) != _at(level, axis))
                away = q.distance(at)
                if away <= snap_pick.reach(rule, px, holds) + max(steps) / 2:
                    found.append((away - (snap_pick.SWITCH * px if holds else 0), q))
            starts = [q for _, q in sorted(found, key=lambda item: item[0])]
        for start in starts:
            fixed = [_at(start, axis) != _at(level, axis) for axis in (0, 1)]
            walls = [rule._replace(at=_at(start, axis)) if fixed[axis] else None for axis in (0, 1)]
            touch = [axis for axis in (0, 1) if fixed[axis] and zone.meets(start, axis)]
            for axis in touch:
                # Both meet along the line of a side.
                walls[axis] = next((p for p in lines[axis] if p.at == walls[axis].at), None)
            if len(touch) > 1 or any(walls[axis] is None for axis in touch):
                continue  # Corner to corner is no contact.
            places = [[] if fixed[axis] else border(start, axis) + lines[axis] for axis in (0, 1)]

            def point(answer, start=start):
                return pya.Point(*(_at(start, axis) if p is None else p.at for axis, p in enumerate(answer)))

            answer = snap_pick.choose(places, (at.x, at.y), px, kept, lambda *found: free(point(found)), max(steps) // 2)
            if not any(answer) and not (any(fixed) and free(start)):
                continue
            for axis in (0, 1):
                # Beside the place on the other axis the border can be elsewhere.
                if answer[axis] and answer[axis].level == RULE and _at(point(answer), 1 - axis) != _at(start, 1 - axis):
                    closer = list(answer)
                    closer[axis] = min(border(point(answer), axis), key=lambda p: abs(p.at - _at(at, axis)), default=answer[axis])
                    if closer[axis] != answer[axis] and free(point(closer)):
                        answer = closer
            chosen = [walls[axis] or answer[axis] for axis in (0, 1)]
            offset = point(answer) - at
            return offset, trial(offset), chosen
        return None

    @staticmethod
    def _out(zone, at, drag, steps, tol):
        """The closest legal places. A straight drag stays straight."""
        if drag.x and drag.y:
            return [q for q in zone.outside(at, tol) if q.distance(at) <= tol]
        axis = 0 if drag.x else 1
        level, step, found = native_snap.aligned(at, steps), steps[axis], []
        for sign in (-1, 1):
            for k in range(tol // step + 1):
                q = level + (pya.Vector(0, sign * k * step) if axis else pya.Vector(sign * k * step, 0))
                if not zone.hits(q):
                    found.append(q)
                    break
        return sorted(found, key=lambda q: q.distance(at))
