# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the free vertex of the stock Polygon, and the edge to it, out of other nets.

The area is the one of the Box. Only the edge from the last click is judged:
the edge back to the first vertex changes with every further click, and the
finished polygon is checked as a whole. But the vertex never leaves the area
over metal of another net that the outline then covers.
"""
from math import floor, hypot

import pya

from . import (box_keepout, landmarks, layer_borders, native_snap, path_walk, round_corner, snap_pick,
               stock_click)


class Vertex(box_keepout.Corner):
    mode = "polygon"
    stopped = None  # The clicks, and where the vertex was at the border of the area.
    fits = None  # The clicks with their layout, and which next places the check has let pass.
    seen = None  # The area, the last click, and what an edge from there cannot reach.

    def _before(self, tool, shape, point):
        """The clicks. The edge to the pointer starts at the last one. None if the outline does not show it."""
        clicks = list(self.hooks.area.points) if self.hooks.area.tool == "polygon" else []
        # A click where the vertex stayed adds the same place again.
        clicks = [p for i, p in enumerate(clicks) if not i or p != clicks[i - 1]]
        if not clicks:
            return None
        if tool == "polygon-edge":
            box = shape.box
            other = pya.Point(box.left + box.right - point.x, box.bottom + box.top - point.y)
            return clicks if other == clicks[0] else None
        # The automatic closing vertex can lie on the pointer.
        hull = list(shape.polygon.each_point_hull())
        hull = [p for i, p in enumerate(hull) if p != hull[i - 1]]
        if hull.count(point) != 1:
            return None
        i = hull.index(point)
        return clicks if clicks[-1] in (hull[i - 1], hull[(i + 1) % len(hull)]) else None

    def _seen(self, shape):
        clicks = self.hooks.area.points
        owners = clicks and self._owners(clicks, self.hooks.aim.to_itype(self.hooks.ed.dbu))
        return owners[0] if owners else None

    def _met(self, points):
        """(nets, places on other metal of the layer) that these edges are on."""
        work, layer = self.hooks.work, self.hooks.layer
        edges = pya.Region([pya.Path([a, b], 2 * work.grid).polygon() for a, b in zip(points, points[1:]) if a != b])
        nets, places = set(), [a for a in points if work.has_conductor(layer, a)]
        for a in places:
            nets |= work.probe(layer, a)
        for k, poly, owners in work._touches(layer, edges):
            nets |= owners
            places += [poly.point_hull(0)] * (k == layer)
        return nets, [p for p in places if not work.probe(layer, p)]

    def _owners(self, clicks, point):
        """As Corner.owner(), for the edges and for the metal under the pointer, first with most of it.

        The pointer can be on metal that no edge reaches.
        """
        work, layer = self.hooks.work, self.hooks.layer
        here, found = work._cluster(layer, point), []
        nets, places = self._met(clicks)
        for under in [True, False] if here is not None else [False]:
            names = nets | work.probe(layer, point) if under else nets
            plain = places + [point] * (under and not work.probe(layer, point))
            if not names and not all(work.loose(layer, p) for p in plain):
                return found or None  # Shorted metal, or a device without a net
            owner = (next(iter(names), path_walk.LOOSE),
                     frozenset(work._cluster(layer, p) for p in plain if work.loose(layer, p)))
            if len(names) < 2 and owner not in found:
                found.append(owner)
        return found or None

    def vertex(self, tool, shape, point, steps):
        """(polygon or None, vertex, label) at the closest legal place, or None if the pointer may stay."""
        hooks = self.hooks
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        self.area = None
        metal = hooks.steer.covers(ed, layer)
        if not self.on or not metal and (layer in ed.base.tech.routing or tool == "polygon-edge"):
            return None
        clicks = self._before(tool, shape, point)
        if clicks is None:
            return None
        start = clicks[-1]
        if not metal:
            return self._loose(tool, shape, point, clicks, start, steps)
        if start == point:
            return None
        owners, stopped = self._owners(clicks, point) or (), self.stopped
        for owner in owners:
            self.stopped = stopped  # From the last motion, not from the owner before.
            area = self.area = hooks.steer._place(ed, work, layer, work.rules[layer].width, 0, *owner)
            keeps = None if owner is owners[-1] else lambda q, owner=owner: self._keeps(owner, q, clicks)
            stop = self._stop(tool, shape, point, clicks, start, area, steps, keeps)
            if owner is owners[-1] or self._keeps(owner, stop[1] if stop else point, clicks):
                return stop

    def slant(self, shape):
        """What snap_marks.drawn needs to know about a side that can pass a corner at 45°, or None."""
        hooks = self.hooks
        clicks = hooks.area.points if hooks.area.tool == "polygon" else ()
        if not clicks or self.area is None or not shape.is_polygon() or native_snap.polygon_mode(hooks.ed) == "ortho":
            return None
        at = hooks.aim.to_itype(hooks.ed.dbu)
        end = min((p for p in shape.polygon.each_point_hull() if p != clicks[-1]), key=lambda p: p.sq_distance(at), default=None)
        return (self.area, clicks[-1], end, 0, 0) if end else None

    def _loose(self, tool, shape, point, clicks, start, steps):
        """The same on a layer without an area. A well may be incomplete, but no place adds a new kind of violation."""
        hooks = self.hooks
        if hooks.tracking.cycling or not shape.is_polygon() or not shape.polygon.area():
            return None
        near = hooks._edge_near(point, steps, start, sides=layer_borders.sides(shape, point, None, 0))
        known = {f.rule for f in hooks.judged(shape.polygon)[0]}
        contacts = native_snap.contacts(hooks.work, hooks.layer, pya.Region(shape.polygon))
        for choice in near.choices():
            q = choice.point
            if not self._allowed(start, q):
                continue
            trial = self._trial(tool, shape, point, q)
            if (not self._folds([*clicks, q]) and q not in clicks and trial is not None and trial.area()
                    and all(f.later or f.rule in known for f in hooks.judged(trial)[0])
                    and contacts == native_snap.contacts(hooks.work, hooks.layer, pya.Region(trial))):
                return trial, q, choice
        return None

    def _keeps(self, owner, q, clicks):
        """Are the edges to q still on all the metal that this area is open for?"""
        nets, places = self._met(clicks + [q])
        work, layer = self.hooks.work, self.hooks.layer
        return owner[0] in nets | {path_walk.LOOSE} and owner[1] <= {work._cluster(layer, p) for p in places}

    def _stop(self, tool, shape, point, clicks, start, area, steps, keeps):
        hooks = self.hooks
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        if area.hits(start):
            return None
        far = area.entry(start, point)
        d = point - start
        clear = far is None and not area.hits(point)
        near = hooks._edge_near(point, steps, start)
        guided = self._guided(area, start, point, near, steps)
        stop = guided and self._first(tool, shape, clicks, start, point, guided, area, steps)
        if stop:
            return stop
        if clear:
            # An edge along an axis keeps its direction.
            found = [c for c in self._pulled(area, shape, start, point, near, (d.x != 0, d.y != 0))
                     if not self._folds([*clicks, c.point])]
            return self._first(tool, shape, clicks, start, point, found, area, steps)
        found = []
        if not d.x or not d.y or abs(d.x) == abs(d.y):
            stop = self._cut(area, start, point, steps)
            if stop is not None:
                found.append(stop)
        view = ed.view.box().to_itype(ed.dbu)
        spots = area.outside(point, max(view.width(), view.height()))
        if far is not None:
            # The place in front of a wall that the edge would cross.
            hit = start + pya.Vector(round(d.x * far / d.length()), round(d.y * far / d.length()))
            spots += area.outside(hit, 4 * max(steps))
        found += [q for p in spots for q in (pya.Point(p.x, start.y), pya.Point(start.x, p.y))
                  if (q - p).length() <= snap_pick.ENTER * near.px]
        found += spots
        if far is not None and far < work.rules[layer].width:
            # The edge starts right at a wall. It still slides along an axis.
            level = native_snap.aligned(point, steps)
            found += [pya.Point(start.x, level.y), pya.Point(level.x, start.y)]
        if far is not None and native_snap.polygon_mode(ed) != "ortho":
            found += self._past(area, start, point, max(view.width(), view.height()))
        at = self.stopped if self.stopped and self.stopped[0] == clicks else None
        if at:
            found.append(at[1])  # Easily missed otherwise: the end of a narrow way, or behind a side that is out of reach.
        same = snap_pick.LEAVE * near.px + (at[2].distance(point) if at else 0)  # A quick hand goes far along one side.
        found = sorted({(q.x, q.y): q for q in found}.values(),
                       # On the other side of the metal it has to be clearly closer. The hand is not steady.
                       key=lambda q: q.distance(point) - near.px * snap_pick.SWITCH * bool(at and q.distance(at[1]) < same))
        turns = near.anchor is None and native_snap.polygon_mode(ed) != "ortho"
        if turns:  # The side at 45° past a corner goes before one at any other angle.
            far = found[0].distance(point) + snap_pick.ENTER * near.px if found else area.reach
            slanted = round_corner.tangents(area, start, point, near.px, far, 0, 0, bend=False)
            found = slanted + [q for q in found if q not in slanted]
        found = [near.beside(q, round_corner.begins(area, start, q, near, 0, 0) if turns else ((), ()),
                             lambda q: not area.hits(q) and area.entry(start, q) is None) if near.anchor is None
                 else landmarks.Candidate(q, near.wall.name) for q in found if q.sq_distance(point) < start.sq_distance(point)]
        if keeps and not keeps(start) and not any(keeps(c.point) for c in found if not area.hits(c.point)
                                                  and area.entry(start, c.point) is None):
            return None, start, None  # Whatever is legal here belongs to the next owner. Each check takes long.
        # Without a closer legal place the vertex stays at the last click.
        stop = self._first(tool, shape, clicks, start, point, found, area, steps) or (None, start, None)
        self.stopped = clicks, stop[1], point
        return stop

    def _guided(self, area, start, point, near, steps):
        """Candidates for an edge that leaves the last click beside a corner of metal: straight on, or at 45° past it.

        The hand is up to some pixels off the direction. Where the edge can turn, it pulls.
        """
        if native_snap.polygon_mode(self.hooks.ed) == "ortho" or self.hooks.tracking.cycling:
            return []
        d, q = point - start, native_snap.aligned(point, steps)
        x, y = abs(d.x), abs(d.y)
        limit, slanted = min(snap_pick.ENTER * near.px, max(x, y) / 5), False
        if min(x, y) <= limit:
            p = pya.Point(start.x, q.y) if x < y else pya.Point(q.x, start.y)
        elif abs(x - y) <= limit:
            n, slanted = abs(q.x - start.x), True
            p = start + pya.Vector(n if d.x > 0 else -n, n if d.y > 0 else -n)
        else:
            return []
        if p == start:
            return []
        if slanted:
            way = pya.Vector(1 if d.x > 0 else -1, 1 if d.y > 0 else -1)
            beside = any(t.back(start, way) for t in round_corner.turns(area, start, 0, 0))
        else:
            level = int(p.y == start.y)
            beside = any(t.corner.out(start, level) == t.far for t in round_corner.turns(area, p, 0, 0))
        if not beside:
            return []
        p = self._cut(area, start, p, steps) or p
        borders = ((round_corner.returns(area, start, p, near, 0, 0), ()) if slanted
                   else round_corner.begins(area, start, p, near, 0, 0))
        found = near.turned(start, p).choices(borders, lambda q: not area.hits(q) and area.entry(start, q) is None)
        return [*found, landmarks.Candidate(p, "")]

    def _first(self, tool, shape, clicks, start, point, found, area, steps):
        """The first legal place for the vertex, or None."""
        hooks = self.hooks
        ed, layer = hooks.ed, hooks.layer
        for choice in found:
            q = choice.point
            if (q == start or q in clicks or q != native_snap.aligned(q, steps)
                    or area.hits(q) or area.entry(start, q) is not None or self._grazes(area, start, q)):
                continue
            if tool == "polygon-edge":
                if not native_snap.polygon_first(native_snap.polygon_mode(ed), shape.box, point, q):
                    continue
            trial = None
            if tool != "polygon-edge":
                if not self._allowed(start, q):
                    continue
                trial = self._trial(tool, shape, point, q)
                if trial is None and tool in ("polygon-forward", "polygon-reverse", "polygon-constrained"):
                    continue
                hull = trial or pya.Polygon([q if p == point else p for p in shape.polygon.each_point_hull()])
                if area.jumps(point, q, hull):
                    continue
            if self._fits(clicks, q):
                return trial, q, choice
        return None

    def _fits(self, clicks, q):
        """Can a click at q stay? A shaking hand asks again and again for the same few places."""
        hooks = self.hooks
        key = hooks.work, hooks.layer, hooks.ed.mode, [(p.x, p.y) for p in clicks]
        if self.fits is None or self.fits[0] != key:
            self.fits = key, {}
        known, at = self.fits[1], (q.x, q.y)
        if at not in known:
            known[at] = stock_click.fixed(hooks, "polygon", pya.Path(clicks + [q], 0)) is None
        return known[at]

    @staticmethod
    def _cut(area, a, b, steps):
        """The last place on the edge from a to b in front of the area, or None if it is clear."""
        far = area.entry(a, b)
        if far is None:
            return None
        d, step = b - a, max(steps)
        k = floor((far + 1) * max(abs(d.x), abs(d.y)) / d.length() / step)
        return a + pya.Vector((d.x > 0) - (d.x < 0), (d.y > 0) - (d.y < 0)) * (k * step)

    def _past(self, area, start, point, reach):
        """The closest places that a straight edge from the last click can reach, for an edge at any angle.

        What lies behind the metal, as seen from there, is closed as well. Without it the closest place depends on
        whether the edge to it happens to pass, and the vertex would fly back to the metal for a pixel.
        """
        if self.seen is None or self.seen[0] is not area or self.seen[1] != start:
            from .path_keepout import Zone
            far = 2.0 * hypot(area.window.width(), area.window.height())
            shadows = pya.Region()
            for s in area.pieces.each_touching(area.window):
                shadows.insert(s.polygon)
                for e in s.polygon.each_edge():
                    a, b = e.p1 - start, e.p2 - start
                    if a.vprod_sign(b) > 0:  # The side of the metal towards the last click
                        shadows.insert(pya.Polygon([e.p1, e.p2] + [
                            start + pya.Vector(round(v.x * far / v.length()), round(v.y * far / v.length())) for v in (b, a)]))
            self.seen = area, start, Zone(shadows.merged(), area.grid)
        return self.seen[2].outside(point, reach, 2, look=60)  # Each one costs a check.

    @staticmethod
    def _grazes(area, a, b):
        """Does an edge at a free angle cut a round corner of the area by a unit or two?

        The pieces begin one unit behind the border, and entry() rounds what is left to nothing.
        """
        d = b - a
        if not d.x or not d.y or abs(d.x) == abs(d.y):
            return False
        for s in area.pieces.each_touching(pya.Box(a, b)):
            first, last = 0.0, 1.0  # The part of the edge behind all sides of this convex piece
            for e in s.polygon.each_edge():
                n = e.d()  # KLayout keeps the inside on the right.
                length = n.length()
                here, ahead = (n.vprod(p - e.p1) / length - .7 for p in (a, b))
                if here > 0 and ahead > 0:
                    last = -1
                elif here > 0:
                    first = max(first, here / (here - ahead))
                elif ahead > 0:
                    last = min(last, here / (here - ahead))
            if first < last:
                return True
        return False

    @staticmethod
    def _folds(points):
        """Does the last edge run back over the one before it? No line is worth such an outline."""
        points = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
        if len(points) < 3:
            return False
        a, b, c = points[-3:]
        return (b - a).vprod(c - b) == 0 and (b - a).sprod(c - b) < 0

    def _pulled(self, area, shape, start, point, near, free):
        """Candidates at a border some pixels beside the clear edge or ahead of it. Only the free axes move."""
        hooks = self.hooks
        if hooks.tracking.cycling:
            return []
        if near.anchor is not None and all(free):
            borders = [self._ahead(area, start, point, near), []]
        else:
            borders = [near.border(area, point, point, axis) if free[axis] else [] for axis in (0, 1)]
        if native_snap.polygon_mode(hooks.ed) != "ortho" and not area.hits(start):
            borders = [a + b for a, b in zip(borders, round_corner.begins(area, start, point, near, 0, 0, borders))]
            if abs(point.x - start.x) == abs(point.y - start.y):
                borders[0] += round_corner.returns(area, start, point, near, 0, 0)
        # The other corrections know the lines as well, but they need an outline that is legal in the end.
        # Up to the last click its closing edge can have any angle.
        faults = hooks.judged(shape.polygon)[0] if shape.is_polygon() and shape.polygon.area() else ()
        broken = any(not f.later for f in faults)
        if not broken and not any(borders):
            return []
        found = near.choices(borders, lambda q: not area.hits(q))
        if not found or not broken and not found[0].kind.startswith(near.wall.name):
            return []
        work, layer = hooks.work, hooks.layer
        return [c for c in found if work._cluster(layer, c.point) == work._cluster(layer, point)][:5]

    @staticmethod
    def _ahead(area, start, point, near):
        """The border some pixels ahead on an edge that keeps its slanted direction. One beside the edge holds nothing."""
        d, grid = point - start, area.grid
        way = d * (snap_pick.SEARCH * near.px / d.length())
        far = area.entry(point, point + pya.Vector(round(way.x), round(way.y)))
        if far is None:
            return []
        n = floor((far + 1) * abs(d.x) / d.length() / grid) * grid
        return [snap_pick.Place(point.x + (n if d.x > 0 else -n), snap_pick.RULE, near.wall, area.space)]

    def open(self, polygon):
        """Is the closing edge of an orthogonal drawing at another angle? One corner more is needed then (#445)."""
        clicks = self.hooks.area.points if self.hooks.area.tool == "polygon" else ()
        if len(clicks) < 3 or native_snap.polygon_mode(self.hooks.ed) != "ortho":
            return False
        ends = {(e.p2 if e.p1 == clicks[0] else e.p1): e for e in polygon.each_edge() if clicks[0] in (e.p1, e.p2)}
        return any(p != clicks[1] and e.dx() and e.dy() for p, e in ends.items())

    def closes(self, tool, point, q):
        """Does the native tool still close the outline in the same way? It changes where the corner passes the first one."""
        first = self.hooks.area.points[:1]
        if not tool.startswith("polygon-close") or not first:
            return True
        a, b, c = ((p.y if tool.endswith("y") else p.x) for p in (first[0], point, q))
        return (b - a) * (c - a) > 0

    def _allowed(self, start, q):
        d, angle = q - start, native_snap.polygon_mode(self.hooks.ed)
        return not d.x or not d.y or angle != "ortho" and (angle != "diagonal" or abs(d.x) == abs(d.y))

    def _trial(self, tool, shape, point, q):
        """The outline that the native tool builds for q, or None if it is not known yet."""
        mode = tool if tool in ("polygon-forward", "polygon-reverse", "polygon-constrained") else None
        if mode:
            hull = [q if p == point else p for p in shape.polygon.each_point_hull()]
            if tool == "polygon-constrained" and q not in self.hooks.area.points:
                hull = [p for i, p in enumerate(hull) if p != hull[i - 1]]  # On the closing corner, which is ahead
            return pya.Polygon(hull) if len(set((p.x, p.y) for p in hull)) == len(hull) else None
        # The automatic closing vertex follows along one axis.
        axis = tool == "polygon-close-y"
        if tool == "polygon-free" or (q.x if axis else q.y) != (point.x if axis else point.y) or not self.closes(tool, point, q):
            return None
        mode = native_snap.polygon_mode(self.hooks.ed)
        return next((build(q) for a, _, build in native_snap._proposals(tool, shape, point, mode) if a == axis), None)
