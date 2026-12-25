# SPDX-License-Identifier: GPL-3.0-or-later
"""What pulls the pointer of a Path, Box or Polygon, gathered for snap_pick.

One Near holds everything around the pointer of one motion: the metal under it, the lines of the
shapes beside it, the clicks of the drawing itself, rulers and the borders of the area that is
closed. Each of them is a Place on one axis, so snap_pick decides here as it does for a Move.
The result is a list with the best Candidate first. The others are for N, and for a tool whose
complete check refuses the best one.

Only the place of the pointer changes. What has been clicked or typed in stays.
"""
from copy import copy
from dataclasses import replace
from functools import cached_property

from . import alignment, centerline, gap_snap, landmarks, layer_borders, native_snap, snap_pick
from .snap_pick import BESIDE, ENTER, LEAVE, OWN, POINTED, RULE, SEARCH, Place
from .tech import pya


class Border:
    """The ``what`` of a Place at a rule. ``name`` tells which one."""

    def __init__(self, name):
        self.name = name


STRAIGHT = Border("")  # The row and column of the last click. It needs no mark.


def _on(axis, at, across):
    return pya.Point(across, at) if axis else pya.Point(at, across)


def bound(ed, anchor, point):
    """Has the edge from the anchor a direction that has to stay? Only a free angle has none."""
    d = point - anchor
    return not d.x or not d.y or abs(d.x) == abs(d.y) or native_snap.polygon_mode(ed) not in ("any", "", "global")


class Near:
    """``anchor`` is the fixed end of an edge that keeps its direction.

    ``own`` has pairs of a click and what it is, ``wire`` the width of a Path and the point before
    its end. ``repairs`` are pairs of a legal place and its rule. On a layer without an area, the
    ``sides`` of the shape have borders of their own, see layer_borders. Without any it is a corner,
    and with None there are no borders. A border alone needs none of it, so the lines and points are
    read once something asks for them.
    """

    def __init__(self, ed, layer, point, steps, held, *, anchor=None, own=(), wire=None,
                 repairs=(), sides=()):
        self.ed, self.layer, self.steps, self.held = ed, layer, steps, held
        self.px = px = snap_pick.pixel(ed)
        # Project from the common grid. Projecting a 1 nm pointer directly
        # would discard almost every point on a 50 nm manufacturing grid.
        self.here = here = native_snap.aligned(point, steps)
        self.slack = max(steps) // 2
        self.wall = Border(f"{gap_snap.label(False)} {layer}")
        self.anchor = anchor if anchor is not None and anchor != here else None
        self._asked = point, own, wire, repairs
        self._sides = sides
        self.repairs = [landmarks.Candidate(q, reason) for q, reason in repairs]

    @property
    def places(self):
        """All that pulls on the axis x and y, without the borders."""
        return self._read[0]

    @property
    def points(self):
        """The landmarks close by, for N and T."""
        return self._read[1]

    @cached_property
    def _read(self):
        """(places, points, the Guides of single points)"""
        point, own, wire, repairs = self._asked
        ed, layer, steps, held, px, here = self.ed, self.layer, self.steps, self.held, self.px, self.here
        points = landmarks.candidates(ed, layer, here, round(LEAVE * px),
                                      allowed=lambda q: native_snap.aligned(q, steps) == q)
        places, metal, spots = [[], []], "", set()
        if wire:
            metal, places = centerline.places(ed.base, layer, point, steps, px, *wire)
            points = [c for c in points if not (metal and c.source == metal and c.kind in centerline.OUTLINE)]
        for axis, found in enumerate(self._lines(metal)):
            places[axis] += found
        for c in points:
            if c.kind != "Edge":  # Both axes at once. An edge along an axis is one of the lines.
                level = BESIDE if c.source in ed.base.tech.layers else POINTED
                far = abs(c.point.x - here.x), abs(c.point.y - here.y)
                if all(d <= (LEAVE if held.get(axis) == at else ENTER) * px + self.slack
                       for axis, (d, at) in enumerate(zip(far, (c.point.x, c.point.y)))):
                    spot = pya.Box(c.point, c.point)
                    for axis, at in enumerate((c.point.x, c.point.y)):
                        guide = alignment.Guide("XY"[axis], at, c.kind, c.source, c.point, spot)
                        places[axis].append(Place(at, level, guide))
                        spots.add(guide)
        for click, what, room in own:
            for axis in (0, 1):
                at = alignment._coordinate(click, axis)
                if what is None:
                    places[axis].append(Place(at, OWN, STRAIGHT, room))
                elif at % steps[axis] == 0:
                    places[axis].append(Place(at, OWN, alignment.Guide(
                        "XY"[axis], at, what, layer, click, pya.Box(click, click)), room))
        for axis, borders in enumerate(self._borders):
            places[axis] = [p for p in places[axis] if all(one.open(p.at) for one in borders)]
            for one in borders:
                places[axis] += one.places(steps[axis])
        # Each correction is enough on its own. The first one is the closest.
        for q, reason in repairs[:1]:
            for axis in (0, 1):
                at = alignment._coordinate(q, axis)
                if at != alignment._coordinate(point, axis):
                    places[axis].append(Place(at, RULE, Border(reason)))
        return places, points, spots

    def _lines(self, metal):
        ed, layer, here, wire = self.ed, self.layer, self.here, self._asked[2]
        half = wire[0] // 2 if wire else 0
        for axis in (0, 1):
            at, across = alignment._coordinate(here, axis), alignment._coordinate(here, 1 - axis)
            yield alignment.lines(ed, (layer,), axis, ((at, None),), (across - half, across + half),
                                  alignment._pointer(at, self.steps[axis]), half=half, pointer=here, hollow=metal)

    @cached_property
    def _borders(self):
        """The closed ranges of each axis on a layer without an area."""
        ed, layer = self.ed, self.layer
        if layer in ed.base.tech.routing or self._sides is None:
            return (), ()
        if not self._sides:
            return tuple((layer_borders.Corner(ed, layer, axis, self.here),) for axis in (0, 1))
        bounds = sum((side.box for side in self._sides), pya.Box())
        return tuple([layer_borders.Borders(ed, layer, side, bounds) for side in self._sides if side.axis == axis]
                     for axis in (0, 1))

    def _rests(self, free):
        """``free`` for a point that no closed range holds. The pointer itself may be in one."""
        borders = self._borders
        if not any(borders):
            return free

        def rests(q):
            return (free is None or free(q)) and all(
                one.open(alignment._coordinate(q, axis)) for axis in (0, 1) for one in borders[axis]
                if alignment._coordinate(q, axis) != alignment._coordinate(self.here, axis))
        return rests

    def border(self, area, a, b, axis, signs=(1, -1)):
        """The Places where the edge from a to b meets a closed area on its way along an axis."""
        found = (area.pull(a, b, axis, round(SEARCH * self.px), self.steps[axis], (sign,)) for sign in signs)
        return [Place(at, RULE, self.wall, area.space) for at in found if at is not None]

    # The answer

    def _point(self, x, y):
        return pya.Point(x.at if x else self.here.x, y.at if y else self.here.y)

    def choices(self, borders=((), ()), free=None, points=False):
        """All Candidates, the best first. ``free`` tells whether the pointer may be at a point.

        If the best one is refused, the closer of its two axes alone comes next. N goes on with the ``points``.
        """
        free = self._rests(free)
        if self.anchor is not None:
            return self._along(borders, free)
        places, here = [[*self.places[axis], *borders[axis]] for axis in (0, 1)], (self.here.x, self.here.y)
        x, y = snap_pick.choose(places, here, self.px, self.held, free and (lambda x, y: free(self._point(x, y))), self.slack)
        found = [self._candidate(x, y)] if x or y else []
        single = sorted((self._candidate(x, None), self._candidate(None, y)), key=self._far) if x and y else []
        near = [c for c in self.points if self._far(c) <= ENTER * self.px + self.slack]
        # The foot on a slanted edge is no line of one axis.
        tilted = [c for c in near if c.kind == "Edge" and c.edge.x1 != c.edge.x2 and c.edge.y1 != c.edge.y2]
        if tilted and (not found or self._far(tilted[0]) < self._far(found[0])):
            found.insert(0, tilted[0])
        found += self.repairs + (near + single if points else single + near)
        for axis in (0, 1):
            for place in snap_pick.ranked(places[axis], here[axis], self.px, self.held.get(axis), self.slack)[:2]:
                found.append(self._candidate(*((None, place) if axis else (place, None))))
        return self._unique(found, free)

    def turned(self, anchor, here):
        """The same for an edge from the anchor to a point close by, whose direction stays."""
        self._read  # The other one has the same.
        other = copy(self)
        other.anchor, other.here = anchor, here
        return other

    def beside(self, q, borders=((), ()), free=None):
        """The Candidate at ``q``, to which a wall has sent the pointer. The other axis can still have a line."""
        here, to = (self.here.x, self.here.y), (q.x, q.y)
        walls = [Place(at, RULE, self.wall) if at != old else None for at, old in zip(to, here)]
        places = [[] if walls[axis] else [*self.places[axis], *borders[axis]] for axis in (0, 1)]

        def both(x, y):
            return walls[0] or x, walls[1] or y

        x, y = snap_pick.choose(places, here, self.px, self.held,
                                free and (lambda x, y: free(self._point(*both(x, y)))), self.slack)
        x, y = both(x, y)
        return self._candidate(x, y) if x or y else landmarks.Candidate(q, self.wall.name)

    def _far(self, c):
        return c.point.distance(self.here)

    @staticmethod
    def _unique(found, free):
        result = {}
        for c in found:
            if free is None or free(c.point):
                result.setdefault((c.point.x, c.point.y), c)
        return list(result.values())

    def _candidate(self, x, y, q=None):
        q = q or self._point(x, y)
        chosen = [p for p in (x, y) if p]
        sites = tuple((axis, at) for axis, (p, at) in enumerate(((x, q.x), (y, q.y))) if p)
        guides = tuple(p.what for p in chosen if isinstance(p.what, alignment.Guide))
        name = " · ".join(dict.fromkeys(p.what.name for p in chosen if isinstance(p.what, Border) and p.what.name))
        spots = [p.what if p and isinstance(p.what, centerline.Spot) else None for p in (x, y)]
        if not name:
            for c in self.points:
                if c.point == q and not (any(spots) and c.kind == "Edge"):
                    return replace(c, sites=sites)
            if any(spots):
                return landmarks.Candidate(q, centerline.name(*spots), guides=guides, sites=sites)
            # The pointer slides along an edge. Stop where a line crosses it.
            for c in self.points:
                e = c.edge
                if c.kind == "Edge" and c.source and e.contains(q) and len(guides) == 2:
                    across = [g for g in guides if g.at != (e.x1 if g.axis == "X" else e.y1)]
                    if len(across) == 1 and (e.x1 == e.x2 or e.y1 == e.y2):
                        return replace(c, point=q, guides=tuple(across), sites=sites)
            if guides:
                return replace(alignment._candidate(q, *guides), sites=sites)
        return landmarks.Candidate(q, name, guides=guides, sites=sites)

    # An edge that only becomes longer or shorter

    def _along(self, borders, free):
        """The places where the edge from the anchor meets the lines of both axes."""
        a, d = self.anchor, self.here - self.anchor
        way, start, main = (d.x, d.y), (a.x, a.y), int(abs(d.y) > abs(d.x))
        spots = self._read[2]
        found = []
        for axis in (0, 1):
            ahead, aside, step = way[axis], way[1 - axis], self.steps[1 - axis]
            for place in (*self.places[axis], *borders[axis]) if ahead else ():
                length = place.at - start[axis]
                if length * ahead <= 0:
                    continue
                # Exact on an axial or a 45° leg. A free angle keeps its
                # direction as closely as the grid allows.
                across = start[1 - axis] + (0 if not aside else length * aside // ahead if abs(aside) == abs(ahead)
                                            else round(length * aside / ahead / step) * step)
                q = _on(axis, place.at, across)
                if place.what in spots and place.what.point != q:
                    continue  # A single point beside the edge would only stop it halfway.
                found.append(place._replace(at=q.y if main else q.x, what=(axis, place, q)))
        here = self.here.y if main else self.here.x
        result = []
        for place in snap_pick.ranked(found, here, self.px, self.held.get(main), self.slack):
            axis, real, q = place.what
            c = self._candidate(*((None, real) if axis else (real, None)), q)
            result.append(replace(c, sites=((main, place.at),)))
        return self._unique(result, free)
