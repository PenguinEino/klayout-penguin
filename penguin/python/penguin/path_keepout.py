# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the end of the stock Path out of the places where it cannot go.

Every conductor of another net grows by the minimum spacing and half of the
wire. This area does not depend on the direction of the wire. The end of the
wire stops at its border and slides along it, so the border itself is the exact
minimum spacing. Around other metal of its own net the wire rests at the edge of
the illegal gap or passes over it and joins. No way around an obstacle is searched.
The area leaves room for a bend in any direction. A part at 45° needs less of it, see round_corner.

The area is computed once per net, layer, width and window. It only proposes
points: the preview, the click and the commit check them on their own.
"""
from contextlib import nullcontext
from functools import cached_property, lru_cache
from math import ceil, floor, hypot, inf

from . import (centerline, convex_sum, gap_snap, landmarks, native_snap, own_wire, path_walk, round_corner, router,
               snap_pick, stock_preview)
from .tech import pya

LIMIT = 4000  # Conductors in one window.
MARGIN = 0.25  # Of the window on every side, so that a short pan needs no new area.
TRIALS = 5
AHEAD = 2  # Pieces of metal at the pointer for which the area is computed before the wire touches them.
UNSPLIT = 100  # min_bin in dbBoxTree.h. Up to this size a layer keeps the merge's scanline order.
OUTLINES = 128  # Larger sets of islands are faster as a single Region operation.


def _strict(region):
    """Without the border, where a wire may be."""
    return region.sized(-1)


def _inside(polygon):
    return _strict(pya.Region(polygon)).decompose_convex_to_region()


def _remerge(raw, previous, merged, *, subset=False):
    """Keep whole islands away from the change. None asks the caller to try another merge.

    With subset, accept only an exact match or the removal of whole islands outside the new bounds.
    """
    # Compare the actual grown pieces, before the merge. A wire can remove
    # just one of several pieces of metal buried inside the same island.
    pieces, old = raw.dup(), previous.dup()
    pieces.merged_semantics = old.merged_semantics = False
    changed = pieces.not_members_of(old)
    if subset and not changed.is_empty():
        return None
    changed += old.not_members_of(pieces)
    if changed.is_empty():
        return merged.dup()
    window = changed.bbox()
    islands = [(p, p.bbox()) for p in merged.each()]
    # Removed pieces on opposite sides can span the whole drawing.
    # Every piece crossing the new bounds must be in changed. If none
    # crosses, the exterior pieces form separate islands, even when
    # the box of one such island surrounds all the others.
    bounds = raw.bbox()
    if not bounds.empty() and not window.inside(bounds):
        local = pya.Box()
        for poly in changed.each():
            box = poly.bbox()
            if box.touches(bounds):
                local += box
        if local.empty() and len(islands) <= UNSPLIT:
            # A larger layer could reorder the remaining islands when
            # partitioned again. Tied edges must give the same Stop mark.
            return merged.not_members_of(pya.Region([p for p, _ in islands if not p.touches(bounds)]))
        if local.inside(bounds):
            window = local
            islands = [(p, box) for p, box in islands if p.touches(bounds)]
    if subset:
        return None
    # Never split an old outline, even at a point contact. A change in
    # its hole need not pull the whole outline into the new merge.
    # If a chain of touching boxes takes too long, merge from scratch.
    for _ in range(5):
        larger = window.dup()
        for polygon, box in islands:
            if box.touches(larger) and polygon.touches(larger):
                larger += box
        if larger == window:
            break
        window = larger
    else:
        return None
    kept = [p for p, box in islands if not box.touches(window) or not p.touches(window)]
    if not kept:
        return None
    for poly in raw.each():
        box = poly.bbox()
        if box.touches(window):
            if not box.inside(window):
                return None
            kept.append(poly)
    return pya.Region(kept).merged()


def _touches(metal, box):
    return any(s.polygon.touches(box) for s in metal.each_touching(box))


def _foot(edge, p):
    """The point of an edge closest to p."""
    d = edge.d()
    length = d.sq_length()
    t = min(1, max(0, ((p.x - edge.p1.x) * d.x + (p.y - edge.p1.y) * d.y) / length)) if length else 0
    return edge.p1.x + t * d.x, edge.p1.y + t * d.y


class Zone:
    """Places on the grid outside of a region."""

    _islands = None

    def __init__(self, region, grid, inside=None, *, on_demand=False):
        self.region, self.grid = region, grid
        self.turns = {}  # The corners of metal around some points, see round_corner.
        self._pieces, self.borders = pya.Shapes(), pya.Shapes()
        # Eroding a merged region works on each whole polygon independently.
        # A different net can change the area locally while leaving most of
        # these outlines, including their holes, exactly as they were.
        if (inside and region.is_merged() and 1 < region.count() <= OUTLINES
                and any(p.num_points() > 2 * convex_sum.SECTORS for p in region.each())):
            if on_demand:
                islands = pya.Shapes()
                islands.insert(region)
                self._islands = islands, inside, set()
            else:
                for polygon in region.each():
                    self._pieces.insert(inside(polygon))
        else:
            self._pieces.insert(_strict(region).decompose_convex_to_region())
        self.borders.insert(region.edges())

    def _interior(self, box=None):
        # Erosion stays inside the original bounds. For every island that can
        # reach the query, keep the whole outline with its distant corners and holes.
        if self._islands is not None:
            islands, inside, done = self._islands
            nearby = islands.each() if box is None else islands.each_touching(box)
            for shape in nearby:
                if shape not in done:
                    self._pieces.insert(inside(shape.polygon))
                    done.add(shape)
            if len(done) == islands.size():
                self._islands = None
        return self._pieces

    @property
    def pieces(self):
        """All pieces, including those not yet reached by a query."""
        return self._interior()

    def _touching(self, box):
        return self._interior(box).each_touching(box)

    def hits(self, p):
        return any(s.polygon.inside(p) for s in self._touching(pya.Box(p, p)))

    def entry(self, a, b):
        """The distance from a at which the segment to b enters, or None.

        From a point inside, it is the first entry after the segment has left.
        """
        box = pya.Box(a, b)
        near = pya.Region([s.polygon for s in self._touching(box)])
        if near.is_empty():
            return None
        inside = pya.Edges(pya.Edge(a, b)) & near
        spans = sorted(sorted(hypot(q.x - a.x, q.y - a.y) for q in (e.p1, e.p2)) for e in inside.each())
        if spans and self.hits(a):
            left = 0
            while spans and spans[0][0] <= left + 2:
                left = max(left, spans.pop(0)[1])
        return spans[0][0] if spans else None

    def ahead(self, a, b, move):
        """The part of a move, along one axis, of the clear segment a-b that is still in front of the area, or None."""
        swept = pya.Box(a, b) + pya.Box(a + move, b + move)
        near = pya.Region([s.polygon for s in self._touching(swept)])
        if swept.width() and swept.height():
            boxes = [p.bbox() for p in (near & pya.Region(swept)).each()]
        else:
            boxes = [e.bbox() for e in (pya.Edges(pya.Edge(swept.p1, swept.p2)) & near).each()]
        if not boxes:
            return None
        if move.x:
            far = min(b.left for b in boxes) - max(a.x, b.x) if move.x > 0 else min(a.x, b.x) - max(b.right for b in boxes)
        else:
            far = min(b.bottom for b in boxes) - max(a.y, b.y) if move.y > 0 else min(a.y, b.y) - max(b.top for b in boxes)
        return max(far, 0)

    def slant(self, a, way, reach, h):
        """How far a wire at 45° can go from a, in steps of ``way``, before one of its sides enters, or None.

        Its sides are ``h`` away from its line, measured along both axes together.
        """
        side = pya.Vector(way.y * h, -way.x * h) * .5
        b = a + way * reach
        strip = pya.Polygon([a + side, a - side, b - side, b + side])
        near = [p for s in self._touching(strip.bbox()) if (p := s.polygon).touches(strip)]
        if not near:
            return None
        near = pya.Region(near) & pya.Region(strip)
        found = [(p - a).sprod(way) for polygon in near.each() for p in polygon.each_point_hull()]
        return max(0, min(found) // 2) if found else None

    def clear(self, a, way, reach, h):
        """Is the line at 45° from a free, for a drawing whose sides are ``h`` away from it?"""
        return (self.front.slant(a, way, reach, h) if h else self.entry(a, a + way * reach)) is None

    def pull(self, a, b, axis, reach, step, signs=(1, -1)):
        """The coordinate of b on an axis at the closest border that the segment a-b meets on its way, or None."""
        at, found = (b.y if axis else b.x), []
        for sign in signs:
            far = self.ahead(a, b, pya.Vector(0, sign * reach) if axis else pya.Vector(sign * reach, 0))
            if far is not None:
                to = sign * (floor((sign * at + far + 1) / step) * step)
                if self.hits(pya.Point(b.x, to) if axis else pya.Point(to, b.y)):
                    to -= sign * step  # Beside a round corner the crossing itself is rounded.
                found.append((far, to))
        return min(found)[1] if found else None

    def _spots(self, p, reach, count):
        """The closest points of the nearest borders in a window: (squared distance, x, y)."""
        reach = floor(reach)  # As a box in database units does.
        near = min(reach, 1000)
        while True:
            spots = []
            for s in self.borders.each_touching(pya.Box(p, p).enlarged(near)):
                x, y = _foot(s.edge, p)
                spots.append(((x - p.x) ** 2 + (y - p.y) ** 2, x, y))
            spots.sort()
            # Every border as close as the last one lies in this smaller window.
            if near >= reach or len(spots) >= count and spots[count - 1][0] < near ** 2:
                return spots[:count]
            near = min(reach, 3 * near)

    def outside(self, p, reach, count=TRIALS, others=(), look=12):
        """The nearest grid points outside, first the closest. ``look`` is the number of borders to try."""
        grid, found = self.grid, {}
        for far, x, y in self._spots(p, reach, look):
            if len(found) >= count and far > max(q.sq_distance(p) for q in found.values()):
                break
            for i in {floor(x / grid), ceil(x / grid)}:
                for j in {floor(y / grid), ceil(y / grid)}:
                    q = pya.Point(i * grid, j * grid)
                    if (i, j) not in found and not self.hits(q):
                        found[i, j] = q
        return sorted(found.values(), key=lambda q: (q.sq_distance(p), q.x, q.y))[:count]


def _shadow(box, fixed, window):
    """Where a wire cannot end that has the box ``fixed`` so far, if its own box must stay off another one. None if it is there."""
    sides = []
    for low, high, near, far, least, most in ((box.left, box.right, fixed.left, fixed.right, window.left, window.right),
                                              (box.bottom, box.top, fixed.bottom, fixed.top, window.bottom, window.top)):
        sides.append((low if far <= low else min(low, least), high if near >= high else max(high, most)))
    (left, right), (bottom, top) = sides
    return pya.Polygon(pya.Box(left, bottom, right, top)) if not pya.Box(left, bottom, right, top).touches(fixed) else None


class Area(Zone):
    """The places the center of a wire cannot take."""

    def __init__(self, work, layer, net, pen, wide, window, mine=None, crossings=(), wire=0, fixed=None, *,
                 inside=None, growth=None, barred=None):
        self.work, self.layer, self.net, self.window = work, layer, net, window
        self._inside, self._growth = inside, growth
        self.mine = mine  # The clusters of plain metal that the drawing is part of. None for all of them.
        self.pen = pen  # What the end of the wire covers around its point.
        space = {flag: work.clearance(layer, flag) for flag in (False, True)}
        self.space = space[wide]
        reverse = -pen.p2.x, -pen.p2.y, -pen.p1.x, -pen.p1.y
        self.reach = reach = work.clearance(layer, True) + max(pen.width(), pen.height())
        self.own = pya.Shapes()  # Metal of the net itself, with a gap around it that is no part of the area.
        metal, blocked, passable = {False: pya.Region(), True: pya.Region()}, pya.Region(), pya.Region()
        count = 0
        for k in work._neighbors[layer]:
            for shape in work._index[k].each_touching(window.enlarged(reach)):
                poly = shape.polygon
                at = poly.point_hull(0)
                if self.owns(k, at):
                    if k == layer:
                        self.own.insert(poly)
                    continue
                count += 1
                if count > LIMIT:
                    raise ValueError("too many shapes")
                if k == layer:
                    flag = wide or (layer in work.tech.wide
                                    and not work.process.wide_region(layer, pya.Region(poly)).is_empty())
                    metal[flag].insert(poly)
                else:
                    blocked.insert(poly.sized(1, 2))
                if k == layer and (work.loose(k, at) or net == path_walk.LOOSE and work.probe(k, at)):
                    passable.insert(poly)
        parts = [(region, space[flag]) for flag, region in metal.items() if not region.is_empty()]
        for poly, grow, gap in work.process.wide_clearances(layer, window.enlarged(reach)):
            if not self.owns(layer, poly.point_hull(0)):
                parts.append((pya.Region(poly).sized(grow), gap))
        masks = pya.Region()
        for other, gap in (*work.process.keepouts(layer), *crossings):
            shapes = work._raw[other].each_touching(window.enlarged(gap + max(pen.width(), pen.height())))
            parts.append((pya.Region([s.polygon for s in shapes]), gap))
            masks += parts[-1][0]
        for zone in work.process.mask_keepouts(layer, window, 0, work._index[layer]):
            blocked += zone
        if wire and barred is None:
            barred = self._barred(wire, fixed)
        self.bars, self.late, closed = barred or ([], False, ())
        parts.extend(closed)
        self.reverse, self._around = reverse, None
        self._parts, self._blocked, self._passable = parts, blocked, passable
        self._metal, self._closed, self._lit = metal[False] + metal[True], None, None
        self._others = pya.Shapes()
        self._others.insert(self._metal)
        self._bright = self._metal + masks + pya.Region([p for _, polygons, _ in self.bars for p in polygons])
        # Steer supplies growth for layers with crossings. While a wire is
        # loose it keeps using the same area. Once it reaches a net, most of
        # that net's alternative area may never be queried.
        self._on_demand = growth is not None and net != path_walk.LOOSE
        super().__init__(self._grown(reverse), work.grid, inside, on_demand=self._on_demand)

    def _barred(self, wire, fixed):
        """What no wire of this width can cover: the masks, whether ``fixed`` matters and the areas they close.

        A wire beside a mask counts as one that covers too little, as long as the enclosure reaches past its other side.
        ``fixed`` is the box of a wire up to its last click. With it, everything counts that a wire of any width has to
        cover. And the deck looks at all edges of a resistor or capacitor as soon as its box and that of the wire come
        close, so the wire cannot lead around a corner of it either.
        """
        bars, late, parts = [], False, []
        raw, window = self.work._raw, self.window
        for cover in self.work.process.covers(self.layer):
            shapes, space = {}, max(cover.space, (cover.by or 0) - wire)
            search = window.enlarged(space + self.pen.width())
            for poly in ([s.polygon for s in raw[cover.mask].each_touching(search)] if cover.mask in raw
                         else self.work.process.snap_mask(cover.mask).each_merged()):
                box = poly.bbox()
                if not box.touches(search):
                    continue
                if any(t.polygon.touches(poly) for k in cover.known for t in raw[k].each_touching(box)):
                    continue
                if cover.by is not None and wire >= min(box.width(), box.height()) + 2 * cover.by:
                    late = True
                    if fixed is None:
                        continue
                # Metal that already has the exact distance, such as a guard ring, can go on there. Other metal ends
                # at the next place on the grid.
                kept = not cover.apart or cover.space and any(
                    pya.Region(poly).sized(cover.space).interacting(pya.Region(t.polygon)).count()
                    for t in raw[self.layer].each_touching(box.enlarged(cover.space)))
                closed = None
                if not kept and cover.space:
                    late, closed = True, fixed and _shadow(box, fixed, window)
                gap = space + (0 if kept or space > cover.space else self.work.grid // 2)
                shapes.setdefault(gap, []).append((poly, closed or poly))
            for gap, found in shapes.items():
                bars.append((cover.mask, [poly for poly, _ in found], gap))
                parts.append((pya.Region([closed for _, closed in found]), gap))
        return (bars, late, parts) if bars or late else None

    def owns(self, layer, point):
        """Is the metal at this point part of the drawing?

        Plain metal without a net is not, until the drawing or the pointer is on it.
        """
        nets = self.work.probe(layer, point)
        if nets or not self.work.loose(layer, point):
            return nets == {self.net}
        return self.mine is None or layer != self.layer or self.work._cluster(layer, point) in self.mine

    def jumps(self, a, b, outline):
        """Does the way from a to b lead over metal of another net that the outline then covers?"""
        way, over = pya.Edges(pya.Edge(a, b)), pya.Region(outline)
        for s in self._others.each_touching(pya.Box(a, b)):
            metal = pya.Region(s.polygon)
            if (way & metal).length() and not (over & metal).is_empty():
                return True
        return False

    def _grown(self, pen):
        result = pya.Region()
        for region, space in self._parts:
            result += convex_sum.grown(region, space, pen)
        if not self._blocked.is_empty():
            result += convex_sum.grown(self._blocked, 0, pen) if any(pen) else self._blocked
        if self._growth is None or not OUTLINES <= result.count() <= LIMIT:
            return result.merged()
        key = self.layer, pen, tuple(gap for _, gap in self._parts)
        if key in self._growth:
            original, added = self._growth[key]
            # Keep one addition alongside the original. Counts and bounds
            # only choose what to compare and retain, never prove a match.
            count, initial = result.count(), original[0].count()
            remember = count > initial
            partial = None
            if added and initial <= count <= added[0].count():
                # Dropping only pieces outside the new bounds shrinks the
                # box. Keep the interior in that case. With fewer pieces
                # in the same box, save the larger set for a return to it.
                if count < added[0].count() and result.bbox() == added[0].bbox():
                    remember = False
                else:
                    partial = _remerge(result, *added, subset=True)
            if partial is None:
                partial = _remerge(result, *original)
            if partial is not None:
                if remember:
                    self._growth[key] = original, (result, partial)
                return partial
        merged = result.merged()
        self._growth[key] = (result, merged), None
        # With and without the pen, on either side of a crossing.
        if len(self._growth) > 4:
            del self._growth[next(iter(self._growth))]
        return merged

    # For the display. It never decides where something stops.

    @property
    def closed(self):
        """Where the metal of the drawing itself cannot be: the exact minimum spacing, whatever the width of a wire."""
        if self._closed is None:
            self._closed = self._grown((0, 0, 0, 0)) if any(self.reverse) else self.region
        return self._closed

    @property
    def shown(self):
        """Metal that the drawing can still be put on is no part of it."""
        return self.closed - self._passable

    def lit(self):
        """What stays bright in the window. Metal and masks keep their pattern, only the gap around them is gray."""
        if self._lit is None:
            self._lit = pya.Region(self.window) - (self.closed - self._bright)
        return self._lit

    @cached_property
    def front(self):
        """What the flush end of a wire cannot enter. Unlike beside the wire and at a bend, nothing is ahead of its point."""
        return Zone(self.closed, self.grid, self._inside, on_demand=self._growth is not None)

    @cached_property
    def sides(self):
        """The metal that keeps its distance, in shapes with one spacing each."""
        found = []
        for region, space in self._parts:
            shapes = pya.Shapes()
            shapes.insert(region)
            found.append((shapes, space))
        return found

    def steps(self, view):
        """What a motion asks for besides the area itself, as far as it is still missing."""
        if "_both" not in self.__dict__ and next(self.own.each(), None):
            yield lambda: self._both
        if self._closed is None:
            yield lambda: self.closed
        if "front" not in self.__dict__:
            # A loose wire may set off in any direction. Prepare its visible
            # islands here, leaving the margin for a later pan.
            if self.net == path_walk.LOOSE:
                yield lambda: self.front._interior(view)
            else:
                yield lambda: self.front
        if self._lit is None:
            yield self.lit

    def around(self):
        """The area together with the gap around the metal of the net itself."""
        if self._around is None:
            self._around = self._both
        return self._around

    @cached_property
    def _both(self):
        return Around(self)


class Around(Zone):
    """An Area and the gap around the metal of the net itself."""

    def __init__(self, area):
        self.area, self.space = area, area.work.clearance(area.layer, False)
        self.reverse, self.bars = area.reverse, area.bars
        super().__init__((area.region + self._gap(area.reverse)).merged(), area.grid, area._inside,
                         on_demand=area._on_demand)

    def _gap(self, pen):
        return convex_sum.grown(pya.Region([s.polygon for s in self.area.own.each()]), self.space, pen)

    @cached_property
    def front(self):
        return Zone((self.area.closed + self._gap((0, 0, 0, 0))).merged(), self.grid, self.area._inside,
                    on_demand=self.area._growth is not None)

    @cached_property
    def sides(self):
        return [*self.area.sides, (self.area.own, self.space)]


class Past(Zone):
    """An Area, or an Around, and the spacing around the earlier parts of the wire in work. The rest is that of the area."""

    def __init__(self, area, wire):
        self.area, self.wire, self.grid, self.turns = area, wire, area.grid, {}
        self._pieces, self.borders, self._near = pya.Shapes(), pya.Shapes(), None
        self._add(area, wire.closed(area.space, area.reverse))

    def __getattr__(self, name):
        return getattr(self.area, name)

    def joins(self, p):
        """Is the pointer in metal that the wire is part of? There it can end, like in other metal of its net."""
        return self.wire.covers(p) or any(s.polygon.inside(p) for s in self.own.each_touching(pya.Box(p, p)))

    def _add(self, zone, region):
        for mine, its in ((self.pieces, zone.pieces), (self.borders, zone.borders)):
            mine.insert(its)
        self.pieces.insert(_strict(region).decompose_convex_to_region())
        self.borders.insert(region.edges())

    @cached_property
    def _gap(self):
        return self.wire.closed(self.area.space)

    @cached_property
    def closed(self):
        return (self.area.closed + self._gap).merged()

    def lit(self):
        metal = pya.Region([s.polygon for s in self.own.each_touching(self._gap.bbox())])
        return self.area.lit() - (self._gap - self.wire.metal - metal)

    @cached_property
    def front(self):
        zone = Zone(self._gap, self.grid)
        zone.pieces.insert(self.area.front.pieces)
        zone.borders.insert(self.area.front.borders)
        return zone

    @cached_property
    def sides(self):
        shapes = pya.Shapes()
        shapes.insert(self.wire.metal)
        return [*self.area.sides, (shapes, self.space)]

    def around(self):
        if self._near is None:
            self._near = Past(self.area.around(), self.wire)
        return self._near

    @property
    def _around(self):
        return self.around() if self.area._around else None


def bends(start, target, mode, swap):
    """The two shortest ways with one bend, or the direct one."""
    dx, dy = target.x - start.x, target.y - start.y
    if not dx or not dy or mode != "ortho" and abs(dx) == abs(dy):
        return [[target]]
    if mode == "ortho":
        ways = [[pya.Point(target.x, start.y), target], [pya.Point(start.x, target.y), target]]
    else:
        n = min(abs(dx), abs(dy))
        slope = pya.Vector(n if dx > 0 else -n, n if dy > 0 else -n)
        ways = [[target - slope, target], [start + slope, target]]
    return ways[::-1] if swap else ways


def _key(points):
    """The fixed points of a wire."""
    return tuple((p.x, p.y) for p in points[:-1])


def _end(result):
    """The last point of a result."""
    *_, end = result.path.each_point()
    return end


def _unit(d):
    """The direction of a leg along an axis, or None."""
    if bool(d.x) == bool(d.y):
        return None
    return pya.Vector((d.x > 0) - (d.x < 0), (d.y > 0) - (d.y < 0))


def _onward(ways, start, old, mode):
    """Sort the ways on from a segment. None folds back over it, and an orthogonal wire turns where it was clicked."""
    ways.sort(key=lambda w: (mode == "ortho" and (w[0] - start).sprod_sign(old) != 0,
                             (w[0] - start).sprod_sign(old) < 0))


class Steer(path_walk.Walk):
    """Supplies all points of the stock Path on metal layers, as Walk around does."""

    def __init__(self, hooks):
        super().__init__(hooks)
        self.areas = {}
        # Keep only geometry between extractions. _inside keys on the
        # whole polygon, _remerge compares all newly grown pieces.
        # Areas, ownership and masks are rebuilt for the new work.
        self._inside = lru_cache(maxsize=4 * OUTLINES)(_inside)
        self._growth = {}
        self.area = None
        self.sought = None  # The wire to the pointer itself, as KLayout has asked for it last.
        self.beside = None  # The area together with the masks that the wire only crosses as a whole, if it stops at one.
        self.past = {}  # (area, fixed part of the wire) -> the area together with that part.
        self.before = []  # (layer, metal) of the wire up to its last via, see landed.
        self.begun = None  # Where a via has just begun a new wire. Its first point comes next.
        self.half = 0  # Of the wire at 45°, see round_corner. None is possible without it.
        self.touched = {}  # Fixed points -> the way in which the wire ran straight from the last of them into a border.
        self.bent = None  # What _bends remembers of the wire on display.
        self.pushed = set()  # Fixed points of which the last one was clicked right at a border, see clicked.
        self.on = True  # Off, the native tool with its own corrections remains, as on other layers.

    def drawing(self):
        hooks, ed = self.hooks, self.hooks.ed
        return (self.on and not self.panel.detour.checked and hooks._active(ed) and hooks.move is None
                and ed.view.mode_name() == "path" and self.covers(ed, hooks.layer))

    def covers(self, ed, layer):
        return self.on and layer in getattr(ed.base.process, "keepout_layers", ())

    def end(self):
        """The end of the wire on display in micron, or None."""
        if self.result is None:
            return None
        *_, last = self.result.path.each_point()
        return last.to_dtype(self.hooks.work.dbu)

    def start(self, ed, work, layer, p, near, steps, tool):
        """(first point, its choice or None, all choices). In free space it keeps clear of all metal, like the end does.

        In the gap beside metal the closer one of the border and the metal wins.
        """
        hooks = self.hooks

        here = work._cluster(layer, p) if work.has_conductor(layer, p) else None

        def same(q):
            return work._cluster(layer, q) == here

        def anywhere():
            # A line beside the metal under the pointer does not hide the center of that metal.
            choices = hooks.ordered(ed, layer, near, free=None if here is None else same)
            return *native_snap.start_point(work, layer, p, steps, choices), choices

        width = work.rules[layer].width
        if tool == "path":
            width = hooks.width.on(ed, layer)
        # A width that no wire can have stays as it was entered. The click refuses it.
        odd = tool == "path" and (width % work.grid or width < work.rules[layer].width)
        if work.has_conductor(layer, p) or odd or self.panel.tracking.cycling:
            return anywhere()
        # The corner of a Box or Polygon has no width.
        area = self._place(ed, work, layer, width, width // 2 if tool == "path" else 0, path_walk.LOOSE, frozenset())
        self.area = None  # Nothing is on display before the first click.
        def borders(at):
            return [near.border(area, at, at, axis) for axis in (0, 1)]

        if not area.hits(p):
            choices = hooks.ordered(ed, layer, near, borders(p), lambda q: not area.hits(q))
            return *native_snap.start_point(work, layer, p, steps, choices), choices
        q, choice, choices = anywhere()
        # Metal of this layer or a via below can be a start. Outlines of other layers only guide the eye.
        joins = work.has_conductor(layer, q)
        beside = pya.Box(p, p).enlarged(round(max(near.px, *steps)))
        if joins and any(s.polygon.touches(beside) for s in work._index[layer].each_touching(beside)):
            return q, choice, choices  # Off the metal only by the grid or a pixel.
        border = area.outside(p, round(max(snap_pick.ENTER * near.px, area.reach)), 1)
        limit = q.distance(p) if joins and choice else None
        if limit is None or border and limit > border[0].distance(p):
            # Something else pulls more, or only a landmark further inside is on metal. Its edge can still be close.
            metal = self._metal(ed, work, layer, p, steps, area.reach)
            if metal is None:
                limit = None
            elif limit is None or metal.point.distance(p) < limit:
                q, choice, choices, limit = metal.point, metal, [metal], metal.point.distance(p)
        if limit is not None and (not border or limit <= border[0].distance(p)):
            return q, choice, choices
        if not border:
            return q, None, choices
        choice = near.beside(border[0], borders(border[0]), lambda q: not area.hits(q))
        return choice.point, choice, [choice]

    def _metal(self, ed, work, layer, p, steps, reach):
        """The closest place on the edge of metal of the layer, as a Candidate, or None."""
        found = []
        for shape in work._index[layer].each_touching(pya.Box(p, p).enlarged(reach)):
            for e in shape.polygon.each_edge():
                x, y = _foot(e, p)
                for i in {floor(x / steps[0]), ceil(x / steps[0])}:
                    for j in {floor(y / steps[1]), ceil(y / steps[1])}:
                        q = pya.Point(i * steps[0], j * steps[1])
                        if work.has_conductor(layer, q):
                            found.append((q.sq_distance(p), q.x, q.y, e))
        if not found:
            return None
        *_, x, y, e = min(found, key=lambda f: f[:3])
        q = pya.Point(x, y)
        # The visible landmark there, which tracking can find again. Hidden or merged metal has none.
        return next((c for c in landmarks.candidates(ed, layer, q, 0) if c.source == layer), None) or landmarks.Candidate(q, "Edge", e)

    def _place(self, ed, work, layer, width, reach, net, mine=None, crossings=(), wire=0, fixed=None):
        """The area for this drawing. Computed once per window. ``crossings`` are masks that count as well.

        So does everything that no wire as wide as ``wire`` can cover as a whole, for ``fixed`` see Area._barred.
        """
        view = ed.view.box().to_itype(ed.dbu)
        grid = work.grid
        shift = grid // 2 if width % (2 * grid) else 0
        pen = pya.Box(shift - reach, shift - reach, reach + shift, reach + shift)
        wide = work.is_wide(layer, width)
        scope = work.tied, layer, net, mine, str(pen), wide, crossings
        key = scope, wire, None if fixed is None else str(fixed)
        if self.areas.get("work") is not work.whole:
            self.areas = {"work": work.whole}
        area = self.areas.pop(key, None)
        # Zoomed in much further, the old area is still right.
        if area is None or not view.inside(area.window):
            window = view.enlarged(round(view.width() * MARGIN), round(view.height() * MARGIN))
            # The first point had the same pen, but no width-dependent masks.
            # Check those masks even if the loose wire can use its area.
            first = None
            if wire and net == path_walk.LOOSE and mine == frozenset() and not crossings and fixed is None:
                first = self.areas.get((scope, 0, None))
            same = first is not None and first.work is work and first.window == window
            barred = first._barred(wire, fixed) if same else None
            if same and barred is None:
                area = first
            else:
                growth = self._growth if work.process.crossings(layer) else None
                area = Area(work, layer, net, pen, wide, window, mine, crossings, wire, fixed,
                            inside=self._inside, growth=growth, barred=barred)
        self.areas[key] = area  # The one used last comes last.
        if len(self.areas) > 9:
            del self.areas[next(k for k in self.areas if k != "work")]
        self.area = area
        return area

    def _open(self, wire, width, start):
        """The area for all of a wire. One that begins where it cannot be has a way out that is as free as it can be."""
        area = self._place(*wire, wire=width)
        return self._place(*wire) if area.bars and area.front.hits(start) else area

    def _beside(self, wire, width, points, area):
        """The area together with everything that this wire can only cross as a whole, see Area._barred."""
        fixed = None
        if area.late:
            # The fixed points can all be on a line. Closing them as a polygon loses that line.
            box = pya.Box()
            for point in points[:-1]:
                box += point
            fixed = box.enlarged(width // 2)
        crossings = tuple(self.hooks.work.process.crossings(area.layer))
        return self._place(*wire, crossings, wire=width if area.late or area.bars else 0, fixed=fixed)

    def _earlier(self, area, path, points):
        """The area together with the earlier parts of the wire, or the area alone. Computed once per click."""
        if len(points) < 4 and not self.before:
            return area
        fixed = path.dup()
        fixed.points = points[:-1]
        key = area, str(fixed), len(self.before)
        if key not in self.past:
            before = pya.Region()
            for layer, metal in self.before:
                if layer == area.layer:  # Undo can have taken it away again.
                    metal = metal & pya.Region(area.window)
                    there = pya.Region([s.polygon for s in area.own.each_touching(metal.bbox())])
                    if _strict(metal - there).is_empty():
                        before += metal
            wire = own_wire.Earlier(fixed, self._outline, before)
            areas = list(self.areas.values())
            self.past = {k: zone for k, zone in self.past.items() if k[1:] == key[1:] and k[0] in areas}
            self.past[key] = Past(area, wire) if wire else area
        return self.past[key]

    def border(self):
        """The area at whose border the wire can stop, or None. Metal of its own net counts once it has been near."""
        area = self.beside or self.area
        return area and (area._around or area)

    def clicked(self, path):
        """The user has fixed the wire. Its end can go back later, if a border has decided where it is (#445).

        A length that was entered comes without a preview for it. That point stays, like every other one.
        """
        hooks, tracking = self.hooks, self.panel.tracking
        points = list(path.each_point())
        points = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
        key = hooks.layer, _key([*points, None])
        if len(points) > 1:
            self.pushed.discard(key)
        else:  # The first point begins a new wire.
            self.pushed, self.touched, self.bent, self.result = set(), {}, None, None
            if self.begun is None or points[0] != self.begun:
                self.before = []
        self.begun = None
        chosen = tracking.released or tracking.reference or tracking.cycled_point is not None
        if not hooks.pending or not self.owns(path) or chosen or len(points) < 2:
            return
        before, end = points[-2:]
        d, grid = end - before, hooks.work.grid
        if self.area is None or not self.area.hits(end) or d.x and d.y and abs(d.x) != abs(d.y):
            return
        way = pya.Vector((d.x > 0) - (d.x < 0), (d.y > 0) - (d.y < 0))
        if self.half and d.x and d.y:
            far = self.area.front.slant(end, way, grid, self.half)
        else:
            side = pya.Vector(way.y, way.x) * (path.width // 2)
            tip = end + way * path.end_ext
            far = self.area.front.ahead(tip - side, tip + side, way * grid)
        if far is not None:
            self.pushed.add(key)

    def landed(self, path, metal):
        """The wire goes on behind a via. ``metal`` is what it leaves on each layer."""
        points, layer = list(path.each_point()), self.hooks.layer
        if all(p == points[0] for p in points) and not any(
                k == layer and polygon.inside(points[0]) for k, region in self.before for polygon in region.each()):
            self.before, self.begun = [], points[0]  # A new wire begins with this via.
        self.before += metal.items()

    def slant(self, shape):
        """What snap_marks.drawn needs to know about a wire that can pass a corner at 45°, or None."""
        path = self.result.path if self.result else shape.path if shape.is_path() else None
        points = list(path.each_point()) if path and self.half and self.area else ()
        points = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
        return (self.border(), *points[-2:], path.width, self.half) if len(points) > 1 else None

    def lit(self):
        """The rest of the window, for the display."""
        return self.area.window, self.area.lit()

    def _solve(self, path):
        hooks = self.hooks
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        self.area, self.beside, bent, self.bent = None, None, self.bent, None
        self.sought = None
        # The keys work at once, also where the end stops without asking for landmarks.
        self.panel.tracking.watch(ed, ed.view.mode_name(), layer)
        points = self._points(path)
        start, target = points[-2:]
        width, grid = path.width, work.grid
        if start == target or width < work.rules[layer].width or width % grid:
            return None
        odd = width % (2 * grid) == grid
        net = self._reached(points, path)
        if net is None:
            return None
        wire = ed, work, layer, width, max(width // 2, path.bgn_ext, path.end_ext), net, self._mine(points, path)
        area = self._open(wire, width, start)
        self.sought = path.dup()
        self.area = past = self._earlier(area, path, points)
        if past is not area and not past.joins(target):
            area = past
        if not ed.snaps or not self.panel.snap.checked:
            return None
        mode = "ortho" if odd else native_snap.polygon_mode(ed)
        if self.panel.tracking.released:
            return self._free(path, points, net, mode, odd)
        back = self._back(path, points, area, target)
        if back is not None:
            way, d = back - points[-3], target - back
            beside = target - way * (d.sprod(way) / way.sq_length())
            for at in (target, beside) if d.sprod(way) < 0 and beside.distance(back) > beside.distance(target) else (target,):
                # Where the wire could only fold back over itself, it bends and runs beside the pointer.
                result = self._to(path, [*points[:-2], back, at], area, net, mode, odd, bent)
                legs = list(result.path.each_point())[len(points) - 2:] if result else ()
                if (len(legs) > 1 and (legs[1] - back).vprod(way)
                        and not any(self._stops(f, net) for f in result.faults)):
                    return result
            self.bent = None
        crossings = work.process.crossings(layer)
        with work.alternatives(layer) if crossings else nullcontext():
            return self._crossing(path, points, area, wire, mode, odd, bent, crossings)

    def _crossing(self, path, points, area, wire, mode, odd, bent, crossings):
        """The wire from its last corner to the pointer, which waits in front of what it can only cross as a whole.

        Poly across a diffusion is a gate, so a diffusion is no part of the area. But next to it, and before the gate is
        long enough, no end is legal. The closest legal place, at the minimum spacing, is no surprise there. The same
        holds for a cut that the wire is wide enough to cover, and for what needs more room, see Area._barred.
        """
        *_, target = points
        touched, net, shown, tracking = dict(self.touched), wire[5], self.area, self.panel.tracking
        enter = snap_pick.ENTER * snap_pick.pixel(self.hooks.ed)

        def solve(zone):
            self.hooks._clear_guides()
            self.marks, self.touched, self.bent = [], dict(touched), None
            return self._to(path, points, zone, net, mode, odd, bent)

        def state():
            return self.marks, self.touched, self.bent, tracking.selected, tracking.lines

        def again(kept):
            """What a solve before the last one has marked and remembered."""
            self.hooks._clear_guides()
            self.marks, self.touched, self.bent, tracking.selected, tracking.lines = kept
            for choice, line in self.marks:
                self._paint(choice, line)

        def everything():
            zone = self._beside(wire, path.width, points, area)
            if isinstance(area, Past):
                zone = self._earlier(zone, path, points)
            self.area = shown
            return zone

        def border(zone):
            return min((q.distance(target) for q in zone.front.outside(target, zone.reach, 1)), default=zone.reach)

        def far(found):
            legal = found and not any(self._stops(f, net) for f in found.faults)
            return _end(found).distance(target) if legal else inf

        beside, first, before, closed = None, None, None, crossings and area.hits(target)
        if closed:
            beside = everything()
            limit = border(beside)
            if limit > border(area):
                # Over a contact, say. Its own border is inside of the diffusion, where no wire can end.
                first = solve(beside)
                if far(first) <= limit + enter:
                    self.beside = beside
                    return first
                before = state()
        found = solve(area)
        if (self._reaches(found, target, net)
                or not (crossings and not closed or (crossings or area.late) and self._short(found, target, area))):
            return found
        beside = beside or everything()
        if not beside.hits(target):
            return found
        if before is None:
            before = state()
            other, last = solve(beside), True
        else:
            other, last = first, False
        # A place that has a border goes before one that is just as close and has none.
        best = far(other) <= far(found) + (enter if area.late else 0)
        if best:
            self.beside = beside
        if best != last:
            again(before)
        return other if best else found

    def _short(self, result, target, area):
        """Does the wire end further from the pointer than the border of the area is?"""
        if result is None:
            return True
        px = snap_pick.pixel(self.hooks.ed)
        close = area.outside(target, area.reach, 1) if area.hits(target) else [target]
        return not close or _end(result).distance(target) > close[0].distance(target) + snap_pick.ENTER * px

    def _reaches(self, result, target, net):
        """Does the wire end where the pointer is, but for the grid or something that it shows?"""
        if result is None or any(self._stops(f, net) for f in result.faults):
            return False
        far, choice = _end(result).distance(target), result.choice
        return (far <= max(native_snap.pitches(self.hooks.ed))
                or bool(choice and (choice.kind or choice.guides)) and far <= snap_pick.ENTER * snap_pick.pixel(self.hooks.ed))

    def _back(self, path, points, area, target):
        """Where the last corner goes for a bend that has no room at the border where it was clicked, or None.

        It goes back by what the bend needs, and by no more than half of the width.
        """
        if len(points) < 3 or (self.hooks.layer, _key(points)) not in self.pushed or not area.hits(points[-2]):
            return None
        before, start = points[-3:-1]
        d = start - before
        way = pya.Vector((d.x > 0) - (d.x < 0), (d.y > 0) - (d.y < 0))
        lane = max(path.width // 2, snap_pick.ENTER * snap_pick.pixel(self.hooks.ed))
        if abs((target - start).vprod(way)) <= lane * way.length():
            return None
        found = None
        for n in range(area.grid, min(path.width // 2, max(abs(d.x), abs(d.y)) - 1) + 1, area.grid):
            at = start - way * n
            if not area.hits(at):
                found = found or at
                if d.x and d.y or area.entry(at, at + target - start - way * (target - start).sprod(way)) is None:
                    return at
        return found

    def _to(self, path, points, area, net, mode, odd, bent):
        """The wire from its last corner to the pointer."""
        work, start, target, width, grid = self.hooks.work, *points[-2:], path.width, area.grid
        layer = area.layer
        tight = area.hits(start)
        near = self._straight(start, target)
        self.half = (0 if odd or mode == "ortho" or path.bgn_ext or path.end_ext
                     else round_corner.half(width, grid, work.rules[layer].width))
        slanted = self._slanted(path, points, area, target, net)
        if slanted is None:
            slanted = self._stub(path, points, area, target, net)
        if slanted is not None:
            return slanted
        fixed = _key(points)
        ahead, sure = self._head_on(path, points, area, target, net, odd)
        if sure:
            return ahead
        kept = None if ahead else self._kept(path, points, area, target, net, odd, bent)
        if kept is not None:
            return kept
        way, lane = self.touched.get(fixed), self.bent
        if ahead:
            self.bent = None
            del self.touched[fixed]
        result = self._bend(path, points, area, target, net, mode, odd, tight, near)
        result = self._closer(path, points, area, result, target, net, mode, odd)
        turn = self._turn(points, result)
        if ahead:
            # Past a corner. The way beside the metal is closer, if there is one.
            if result is None or _end(result).distance(target) >= _end(ahead).distance(target):
                legs, self.bent = list(ahead.path.each_point())[len(points) - 1:], lane
                kept = self._judge(path, points, legs, net, ahead.choice, odd, True)[0]
        elif bent and (not turn or turn[0] != bent[0]):
            kept = self._kept(path, points, area, target, net, odd, bent, result)
        slid = self._slid(path, points, area, target, net, odd, result) if kept is None else None
        if kept is None and slid is None:
            self._bends(points, area, target, turn)
            return result
        self.touched.pop(fixed, None)
        if way is not None:
            self.touched[fixed] = way
        if slid is not None:
            self._bends(points, area, target, self._turn(points, slid))
        return kept if slid is None else slid

    def _bend(self, path, points, area, target, net, mode, odd, tight, near):
        """The wire to the closest legal place, with its bend wherever that is possible."""
        ed, start, width, grid = self.hooks.ed, points[-2], path.width, area.grid
        if len(points) > 2 and area.hits(target):
            close = area.outside(target, hypot(target.x - start.x, target.y - start.y) + grid, 1)
            if close and close[0].distance(start) <= 1.5 * max(native_snap.pitches(ed)):
                # Nothing is closer than the last click. Add nothing to the wire, not even one step.
                return self._stay(path, points, net, odd)
        worst, wrong = self._near(path, points, area, net, mode, odd)
        if worst and not wrong:
            end = _end(worst)
            if not tight and end.distance(target) > start.distance(target):
                return self._stay(path, points, net, odd)  # The last click is closer. Do not fly away.
            # A stub away from the pointer is no wire, and neither is a step along the border.
            if not tight or (end.distance(target) < start.distance(target)
                             and not (area.hits(target) and worst.path.length() < width / 2)):
                return self._further(path, points, area, worst, target, net, odd)
        if tight:
            # Nothing is legal around here, or a click fixed this corner closer to the border than any bend can be.
            # The wire stays there, and never begins elsewhere (#409).
            return self._stay(path, points, net, odd)
        # No distance to other metal, but the wide lead of a pad, or a neck where the wire leaves its own metal.
        # A stub at the start, or a wire that mostly misses the pointer, would only hide the reason.
        grid_rule = self.hooks.work.process.grid_rule
        other = wrong and all(f.kind in ("", "width") and f.rule not in ("SHORT", "INVALID", grid_rule) for f in wrong)
        found = [(q, None, ()) for q in self._elsewhere(points, area, mode)
                 if not other or q.distance(start) >= max(width, q.distance(target))]
        for q, choice, rest in sorted([*self._rests(path, points, area, mode), *found], key=lambda f: f[0].sq_distance(target)):
            for legs in [rest] if rest else self._legs(points, q, mode, area, True, width):
                result, stops = self._judge(path, points, legs, net, choice, odd)
                if not stops:
                    if area.hits(target) and _end(result).distance(target) > start.distance(target):
                        return self._stay(path, points, net, odd)
                    return result if rest else self._further(path, points, area, result, target, net, odd)
        if len(points) > 2 and (worst is None or wrong and (all(f.rule == "INVALID" for f in wrong)
                                                            or isinstance(area, Past) and not near)):
            # Every way from the last click is closed, or leads too close to the wire itself.
            return self._judge(path, points, [start], net, None, odd)[0]
        if near:
            return None  # Not every rule is part of the area. The native corrections know more of them.
        if (len(points) > 2 and wrong and all(f.kind == "width" for f in wrong)
                and worst.path.num_points() == len(points) and area.hits(target)):
            # Between two corners the only fallback can be a one-grid stub pointing away
            # from the hand. Check the wire at the last click, without that invented bend.
            step = _end(worst) - start
            if step.sq_length() == grid * grid and step.sprod(target - start) < 0:
                return self._stay(path, points, net, odd)
        return worst

    def _stay(self, path, points, net, odd):
        """The wire that ends at its last click. Before it has a length, nothing is wrong with it."""
        if len(points) > 2:
            return self._judge(path, points, [points[-2]], net, None, odd)[0]
        trial = path.dup()
        trial.points = [points[0], points[0]]
        return path_walk._Result(trial, pya.Polygon(), [], "", None)

    def prepare(self, path):
        """Compute what the next motions need, one missing part per step: the area here and the one for metal close to the pointer.

        A wire without a net takes that of the metal it touches, and then everything around it is another area.
        A motion or click replaces these steps. What they have found by then stays in ``areas``.
        """
        if not self.drawing():
            return
        hooks = self.hooks
        hooks._prepare()
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        width, reach = path.width, max(path.width // 2, path.bgn_ext, path.end_ext)
        if width < work.rules[layer].width or width % work.grid:
            return
        points = self._points(path)
        near = pya.Box(points[-1], points[-1]).enlarged(2 * (reach + work.clearance(layer, True)))
        metal = sorted((s.polygon for s in work._index[layer].each_touching(near)),
                       key=lambda p: min(e.distance_abs(points[-1]) for e in p.each_edge()))
        ends = [points[-1], *(p.point_hull(0) for p in metal[:AHEAD])]
        masks = work.process.crossings(layer)
        view = ed.view.box().to_itype(ed.dbu)
        for at, beside in [(at, False) for at in ends] + [(at, True) for at in ends]:
            line, known = [*points[:-1], at], self.areas.copy()
            shown = hooks.work, self.area
            try:
                self._tie(line, path)
                net = self._reached(line, path)
                if net is None:
                    continue
                wire = ed, hooks.work, layer, width, reach, net, self._mine(line, path)
                area = self._open(wire, width, line[-2])
                if beside:
                    if not masks and not area.late:
                        continue
                    area = self._beside(wire, width, line, area)
            finally:
                hooks.work, self.area = shown  # It is not on display.
            # _place puts the last key at the end. Checking a wire's masks
            # takes a step even when it can use the first point's area.
            if known.get(next(reversed(self.areas))) is not area:
                yield
            for step in area.steps(view):
                step()
                yield

    @staticmethod
    def _points(path):
        points = list(path.each_point())
        # A click where the wire stayed at its start adds the same point again.
        return [p for i, p in enumerate(points[:-1]) if not i or p != points[i - 1]] + points[-1:]

    def _reached(self, points, path):
        """The net of a wire with these points, LOOSE without one. None leaves the path to KLayout."""
        net = self._net(points, path)
        return path_walk.LOOSE if net is None and self.hooks.work.loose(self.hooks.layer, points[-2]) else net

    def _mine(self, points, path):
        """The clusters of plain metal that the wire is part of, or that the pointer is on."""
        work, layer = self.hooks.work, self.hooks.layer
        found = [(layer, p) for p in points]
        if len(points) > 2:
            fixed = path.dup()
            fixed.points = points[:-1]
            found += [(k, poly.point_hull(0)) for k, poly, _ in work._touches(layer, pya.Region(fixed.polygon()))]
        return frozenset(work._cluster(k, p) for k, p in found if k == layer and work.loose(k, p))

    def _free(self, path, points, net, mode, odd):
        """With Ctrl, right to the pointer. Only the angles of the settings remain."""
        start, target = points[-2:]
        end = self._straight(start, target) or native_snap.aligned(target, native_snap.pitches(self.hooks.ed))
        if end == start:
            return None
        ways = bends(start, end, mode, self.vertical)
        if len(points) > 2:
            _onward(ways, start, start - points[-3], mode)
        return self._judge(path, points, ways[0], net, None, odd)[0]

    def _zone(self, area, points, target):
        """The area, together with the gap around other metal of the net. None where the pointer is about to join that."""
        work, layer = self.hooks.work, self.hooks.layer
        found = list(area.own.each_touching(pya.Box(target, target).enlarged(2 * area.reach)))
        if not found:
            return area
        mine = {work._cluster(layer, p) for p in points[:-1]}
        found = [s.polygon for s in found if work._cluster(layer, s.polygon.point_hull(0)) not in mine]
        if any(p.inside(target) or min(target.distance(pya.Point(*map(round, _foot(e, target)))) for e in p.each_edge())
               < work.clearance(layer, False) for p in found):
            return None
        return area.around() if found else area

    def _tilted(self, start, target):
        """(direction, length along x) of a wire that is at 45° but for the hand, or None."""
        dx, dy = target.x - start.x, target.y - start.y
        limit = min(snap_pick.ENTER * snap_pick.pixel(self.hooks.ed), max(abs(dx), abs(dy)) / 5)
        n = abs(native_snap.aligned(target, native_snap.pitches(self.hooks.ed)).x - start.x)
        if not n or not dy or abs(abs(dx) - abs(dy)) > limit:
            return None
        return pya.Vector(1 if dx > 0 else -1, 1 if dy > 0 else -1), n

    @staticmethod
    def _least(points, width, grid, slanted):
        """The shortest legal way on from the last click, at 45° or along an axis, or 0 if it does not bend by 45° there."""
        if len(points) < 3:
            return 0
        d = points[-2] - points[-3]
        return round_corner.shortest(width, grid, slanted) if (d.x and abs(d.x) == abs(d.y)) != slanted else 0

    def _stub(self, path, points, area, target, net):
        """Behind a part at 45° a short end along an axis is no legal metal. The wire is long enough, or it waits."""
        start, end = points[-2], self._straight(points[-2], target) if self.half else None
        if end is None:
            return None
        d, least = end - start, self._least(points, path.width, area.grid, False)
        if d.length() >= least or d.sprod(start - points[-3]) <= 0 or bool(d.x) == bool(d.y):
            return None
        q = start + _unit(d) * least
        if area.hits(start) or q.distance(target) >= start.distance(target) or area.entry(start, q) is not None:
            q = start
        result, stops = self._judge(path, points, [q], net, None, False)
        return None if stops else result

    def _slanted(self, path, points, area, target, net):
        """The wire at 45° from its last click past a corner or up to a border, or None if it is nowhere near.

        There its own sides count. The square around its end, which leaves room for any bend, would keep it further away.
        """
        hooks, tracking, start = self.hooks, self.panel.tracking, points[-2]
        tilted = self._tilted(start, target) if self.half else None
        if tilted is None or tracking.reference or tracking.cycling or self.touched.get(_key(points)):
            return None
        zone = self._zone(area, points, target)
        way, n = tilted
        if zone is None or not (zone.hits(start) or zone.hits(start + way * n) or zone.entry(start, start + way * n) is not None):
            return None
        ed, layer, grid, steps = hooks.ed, hooks.layer, area.grid, native_snap.pitches(hooks.ed)
        near = hooks._near(ed, layer, target, steps, own=((start, None, 0),), wire=hooks._wire(ed, layer, path.width, start))
        far = zone.front.slant(start, way, n + round(snap_pick.SEARCH * near.px), self.half)
        limit = n if far is None else min(n, (far + 1) // grid * grid)
        if not limit:
            return None
        p, wall = start + way * limit, []
        if far is not None:
            # The end itself, and the last place before it where a bend has room.
            last = room = (far + 1) // grid * grid
            while room > 0 and last - room <= path.width and zone.hits(start + way * room):
                room -= grid
            wall = [snap_pick.Place(start.x + way.x * k, snap_pick.RULE, near.wall, zone.space) for k in {last, room} if k]
        back = round_corner.returns(zone, start, p, near, path.width, self.half)

        def free(q):
            return 0 < (q.x - start.x) * way.x <= (last if far is not None else 2 * n + grid)

        choices = near.turned(start, p).choices((wall + back, ()), free)[:TRIALS]
        choices.append(landmarks.Candidate(p, near.wall.name if limit < n else ""))
        least = self._least(points, path.width, grid, True)
        if n < least:
            # So close behind the bend no end is legal. Straight on or on the way at 45°, the closer one counts.
            choices = [c for c in choices if abs(c.point.x - start.x) >= least] + [landmarks.Candidate(start + way * least, "")]
            choices = [c for c in choices if c.point.distance(target) < min(abs(target.x - start.x), abs(target.y - start.y))]
        for choice in choices:
            result, stops = self._judge(path, points, [choice.point], net, choice, False)
            if not stops:
                return result
        return None

    def _head_on(self, path, points, area, target, net, odd):
        """(the wire straight on from its last click, up to the border in front of it, or None, is no other way closer?)

        Once it has been there it stays while the pointer is beside its end, and turns when the pointer leaves its width.
        """
        start, fixed = points[-2], _key(points)
        if self.panel.tracking.reference or self.panel.tracking.cycled_point is not None:
            return None, False
        if len(points) == 2:
            self.touched = {k: way for k, way in self.touched.items() if k[0] == fixed[0]}
        way, room = self.touched.get(fixed), 0
        if way is None and len(points) > 2:
            # A click between the last place for a bend and the border still goes on to it.
            way = _unit(start - points[-3])
            if way is not None and not area.hits(start + way * area.grid):
                way = None
        if way is None:
            return None, False
        px, left = snap_pick.pixel(self.hooks.ed), (target - start).sprod(way)
        lane = max(path.width // 2, snap_pick.ENTER * px)
        if abs((target - start).vprod(way)) > lane or left <= 0:
            return None, False
        if not area.hits(start + way * area.grid):
            far = area.entry(start, start + way * round(left + snap_pick.LEAVE * px + area.grid))
            if far is None:
                del self.touched[fixed]
                return None, False
            room = floor((far + 1) / area.grid) * area.grid
        result = self._onto(path, points, [], start, way, room, area, target, net, odd)
        if not result:
            return (None, False) if room else (self._judge(path, points, [start], net, None, odd)[0], True)
        end = _end(result)
        near = area.outside(target, max(0, end.distance(target) - snap_pick.SWITCH * px), 1)
        self.touched[fixed] = way
        if 0 < room < left:
            self.bent = way, start + way * room, left, (fixed, self.vertical)
        return result, not near or abs((near[0] - start).vprod(way)) <= lane

    def _closer(self, path, points, area, result, target, net, mode, odd):
        """The result, or where the wire waits in front of metal if the only legal end was straight beside its last click.

        Its end then goes on towards the pointer, up to the first place where no bend is legal.
        """
        start, step = points[-2], max(native_snap.pitches(self.hooks.ed))
        end = _end(result) if result else start
        d = native_snap.aligned(target, native_snap.pitches(self.hooks.ed)) - end
        met = result and result.choice and result.choice.point == end  # Else the wire has not come as far as its choice.
        stopped = result and any(self._stops(f, net) for f in result.faults)
        if (end == start or stopped or met or len(list(result.path.each_point())) != len(points) or bool(d.x) == bool(d.y)
                or d.length() <= snap_pick.SEARCH * snap_pick.pixel(self.hooks.ed) or d.sprod(end - start)):
            return result
        way, low, high = _unit(d) * step, 0, round(d.length() / step)
        while high - low > 1:
            middle = (low + high) // 2
            q = end + way * middle
            for legs in self._legs(points, q, mode, area, False, path.width) if not area.hits(q) else ():
                found, stops = self._judge(path, points, legs, net, None, odd)
                if not stops and _end(found) == q:
                    result, low = found, middle
                    break
            else:
                high = middle
        return self._further(path, points, area, result, target, net, odd) if low else result

    def _turn(self, points, result):
        """(way to the corner, corner) of a wire that makes one right angle behind its last click, or None."""
        legs = list(result.path.each_point())[len(points) - 2:] if result else ()
        if len(legs) != 3:
            return None
        way, side = _unit(legs[1] - legs[0]), _unit(legs[2] - legs[1])
        return (way, legs[1]) if way and side and not way.sprod(side) else None

    def _bends(self, points, area, target, turn):
        """Remember a corner that metal ahead holds back, and how far the pointer was on its way, for _kept."""
        if turn is None:
            return
        (way, corner), touched = turn, self.touched.get(_key(points))
        if touched and touched == way or area.hits(target) and (target - corner).sprod(way) > 0:
            self.bent = way, corner, (target - points[-2]).sprod(way), (_key(points), self.vertical)

    def _kept(self, path, points, area, target, net, odd, bent, other=None):
        """The wire with its bend in the same order as on display, or None if it can change now.

        Beside metal ahead the corner stays back and the wire runs along the border. Past the end of the metal only the
        ``other`` order leads to the pointer, and all of the wire would jump there. So it waits until the pointer has
        gone on ahead by LEAVE pixels, and until the other wire gets closer by more than half of the width.
        """
        hooks, tracking, start, grid = self.hooks, self.panel.tracking, points[-2], area.grid
        if (not bent or bent[-1] != (_key(points), self.vertical) or tracking.reference or tracking.cycling
                or tracking.cycled_point is not None or self._zone(area, points, target) is None):
            return None
        way, corner, last, fixed = bent
        px, left = snap_pick.pixel(hooks.ed), (target - start).sprod(way)
        gone = left > last + snap_pick.LEAVE * px
        if gone and other is None:
            return None
        side = target - start - way * left
        if 0 < left < (corner - start).sprod(way):  # The hand has come back in one go.
            corner = start + way * (native_snap.aligned(target, native_snap.pitches(hooks.ed)) - start).sprod(way)
        at = self._corner(path, area, start, corner, way, side, left, other and area.hits(target))
        if at is None:
            return None
        q = at + side
        far = area.entry(at, q)
        end = q if far is None else at + _unit(side) * (floor((far + 1) / grid) * grid)
        if gone and end.distance(target) > _end(other).distance(target) + path.width / 2:
            return None
        ed, layer, steps, axis = hooks.ed, hooks.layer, native_snap.pitches(hooks.ed), int(bool(way.y))
        near = hooks._near(ed, layer, end, steps, own=((start, None, 0),), wire=hooks._wire(ed, layer, path.width, start))
        borders = [near.border(area, end, end, k) for k in (0, 1)]
        borders[axis] = [snap_pick.Place(at.y if axis else at.x, snap_pick.RULE, near.wall, area.space)]
        for choice in hooks.ordered(ed, layer, near, borders, lambda p: not (p - at).sprod(way) and not area.hits(p))[:TRIALS]:
            if (choice.point - at).sprod(side) <= 0:
                continue
            result, faults = self._judge(path, points, [at, choice.point], net, choice, odd, True)
            if not faults:
                closest = area.hits(target) and area.outside(target, left, 1)
                beside = closest and closest[0].distance(target) >= q.distance(target) - snap_pick.SWITCH * px
                self.bent = way, at, left if beside else min(last, left), fixed
                return self._further(path, points, area, result, q, net, odd)
        return None

    def _slid(self, path, points, area, target, net, odd, other):
        """The wire on display with its last part made longer or shorter, if the ``other`` one ends further away.

        An ``other`` end within SEARCH pixels of the pointer is where it belongs, on the grid or on a landmark.
        """
        old = list(self.result.path.each_point()) if self.result else []
        if other is None or len(old) != len(points) + 1 or _key(points) != _key(old[:-1]):
            return None
        corner, way = old[-2], _unit(old[-1] - old[-2])
        px, tracking = snap_pick.pixel(self.hooks.ed), self.panel.tracking
        if way is None or tracking.reference or tracking.cycled_point is not None:
            return None
        end, far = native_snap.aligned(target, native_snap.pitches(self.hooks.ed)), _end(other).distance(target)
        end = corner + way * (end - corner).sprod(way)
        if (far <= snap_pick.SEARCH * px or end.distance(target) >= far - snap_pick.SWITCH * px
                or (end - corner).sprod(way) <= 0 or area.entry(corner, end) is not None):
            return None
        pen = pya.Box(corner, corner).enlarged(path.width // 2)
        start, ways, ahead = points[-2], [(corner, end)], _unit(corner - points[-2])
        if ahead and not ahead.sprod(way) and _touches(area.own, pen):
            # The pointer is on this metal. The bend goes on through it, up to what holds it back there.
            at = self._corner(path, area, start, corner, ahead, end - corner, (target - start).sprod(ahead), True)
            if at is not None and (at - corner).sprod(ahead) > 0:
                ways.insert(0, (at, end + (at - corner)))
        lines, across, alien = tracking.lines, int(bool(way.x)), _touches(area._others, pen)
        for corner, end in ways:
            choice, faults = self._line(target, start, end, across, path.width), True
            if alien and not choice:
                break  # The pointer has left this metal, and nothing would show why the wire is still on it.
            result, faults = self._judge(path, points, [corner, end], net, choice, odd, True)
            if not faults:
                break
        tracking.lines = lines  # The pointer still leaves the ``other`` end as before.
        return None if faults else result

    def _line(self, target, start, end, axis, width):
        """The Candidate for what holds the end of the wire on this axis alone, or None. The hand decides on the other one."""
        hooks, at = self.hooks, end.y if axis else end.x
        ed, layer = hooks.ed, hooks.layer
        near = hooks._near(ed, layer, target, native_snap.pitches(ed), own=((start, None, 0),),
                           wire=(width, None, False))  # The end itself is on an axis, whatever leads to its bend.
        place = min((p for p in near.places[axis] if p.at == at), key=lambda p: (p.level, p.near), default=None)
        return place and near._candidate(*((None, place) if axis else (place, None)), end)

    def _corner(self, path, area, start, corner, way, side, left, stops):
        """The last place on the way to metal ahead from where the wire can run to the side, or None without such metal."""
        for back in (0, path.width // 2):
            at = corner - way * back
            if (at - start).sprod(way) <= 0 or area.hits(at):
                continue
            far = area.entry(at, at + side)
            if far is not None:
                if not stops or far < area.grid:
                    continue
                side = _unit(side) * (floor((far + 1) / area.grid) * area.grid)
            far = area.ahead(at, at + side, way * max(0, left - (at - start).sprod(way)))
            return None if far is None else at + way * (floor((far + 1) / area.grid) * area.grid)
        return None

    def _further(self, path, points, area, result, target, net, odd):
        """The same for the last part of a result, which has stopped where a bend can follow."""
        *_, before, end = result.path.each_point()
        fixed, way = _key(points), _unit(end - before)
        if way is None:
            return result
        legs = list(result.path.each_point())[len(points) - 1:]
        # On a coarser grid of the view the wire stops up to one step of it earlier.
        border = area.entry(end, end + way * max(area.grid, *native_snap.pitches(self.hooks.ed))) is not None
        if len(legs) == 1:
            self.touched.pop(fixed, None)
            if border:
                self.touched[fixed] = way
        if not border or self.panel.tracking.reference or self.panel.tracking.cycled_point is not None:
            return result
        return self._onto(path, points, legs[:-1], end, way, 0, area, target, net, odd, result.choice) or result

    def _onto(self, path, points, legs, end, way, room, area, target, net, odd, choice=None):
        """The wire from its end on along an axis, or None if it stays there.

        A bend needs half a width in front of the border, so it is possible up to ``room``. This place and the border
        itself, the exact spacing in front of the flush end, both pull.
        """
        hooks, tracking, grid, axis = self.hooks, self.panel.tracking, area.grid, int(bool(way.y))
        px, left = snap_pick.pixel(hooks.ed), (target - end).sprod(way)
        side = pya.Vector(path.width // 2, 0) if axis else pya.Vector(0, path.width // 2)
        tip = end + way * path.end_ext
        far = area.front.ahead(tip - side, tip + side, way * (room + path.width)) if left > 0 else None
        if far is None:
            return None
        here, sign = (end.y if axis else end.x), way.x + way.y
        border = here + sign * floor((far + 1) / grid) * grid
        tracking.motion(native_snap.aligned(target, native_snap.pitches(hooks.ed)))
        places = [snap_pick.Place(at, snap_pick.RULE, room=area.space) for at in (here + sign * room, border)]
        pointer = min(here + sign * left, border, key=lambda at: at * sign)
        pulled = snap_pick.ranked(places, pointer, px, tracking.held.get(axis))
        step = native_snap.pitches(hooks.ed)[axis]
        at = pulled[0].at if pulled else round(pointer / step) * step
        if (at - here) * sign <= 0 or (at - border) * sign > 0:
            return None
        q = pya.Point(end.x, at) if axis else pya.Point(at, end.y)
        guides = choice.guides if choice else ()
        sites = tuple(site for site in (choice.sites if choice else ()) if site[0] != axis) + ((axis, at),) * bool(pulled)
        kind = f"{gap_snap.label(False)} {area.layer}" if pulled else "Align" if guides else ""
        found, stops = self._judge(path, points, [*legs, q], net, landmarks.Candidate(q, kind, guides=guides, sites=sites), odd, True)
        return None if stops else found

    def _near(self, path, points, area, net, mode, odd):
        """The best result close to the pointer, and what is wrong with it. One further away than the start comes last."""
        width, worst, further, limit = path.width, (None, []), None, points[-2].distance(points[-1])
        for choice, q in self._gap(points, area, net, width, path.end_ext):
            for legs in self._legs(points, q, mode, area, False, width):
                result, stops = self._judge(path, points, legs, net, choice, odd)
                if not stops:
                    return result, stops
        for choice in self._ends(points, area, net, mode, width):
            # Without a line or a point to meet, the wire may also stop at the first crossing.
            loose = not choice.guides and choice.kind in ("", f"{gap_snap.label(False)} {area.layer}")
            for legs in self._legs(points, choice.point, mode, area, loose, width):
                result, stops = self._judge(path, points, legs, net, choice, odd)
                if not stops and _end(result).distance(points[-1]) > limit:
                    further = further or result
                    continue
                if not stops:
                    return result, stops
                joined = None
                if loose and all(f.kind in ("space", "notch") for f in stops):
                    joined = self._join(path, points, legs, net, area, odd)
                if joined:
                    return joined, []
                if worst[0] is None:
                    worst = result, stops
        return (further, []) if further else worst

    def _level(self, points, zone, found):
        """The points found outside of a zone. A wire that is straight but for the hand comes first.

        Beside it, the closest point is often one grid off its axis. That would
        only add a tiny step.
        """
        start, target = points[-2:]
        tol = snap_pick.ENTER * snap_pick.pixel(self.hooks.ed)
        found = [q for q in found if q != start]
        if self.panel.tracking.reference or not found:
            return found
        limit, straight, far = found[0].distance(target) + tol, [], []
        for q in [target, *found]:
            near = self._along(start, q, target, zone)
            if near and near not in straight + far:
                (straight if near.distance(target) <= limit else far).append(near)
        # A tiny step is no legal metal. So a straight wire that stops earlier is the last way.
        return straight + [q for q in found if q not in straight + far] + far

    def _gap(self, points, area, net, width, extension):
        """Ends at the edge of the gap around other metal of the net, and in that metal.

        In the outer half of the gap, and some pixels before it, the edge is first.
        """
        hooks = self.hooks
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        if self.panel.tracking.reference or self.panel.tracking.cycled_point is not None:
            return
        start, target = points[-2:]
        grid, rim = work.grid, gap_snap.rim(ed)
        mine = {work._cluster(layer, p) for p in points[:-1]}
        reach = area.reach + rim
        nearest = None
        for s in area.own.each_touching(pya.Box(target, target).enlarged(reach)):
            poly = s.polygon
            if work._cluster(layer, poly.point_hull(0)) in mine:
                continue
            for e in poly.each_edge():
                at = _foot(e, target)
                far = hypot(at[0] - target.x, at[1] - target.y)
                if nearest is None or far < nearest[0]:
                    nearest = far, at, poly, e
        if nearest is None or nearest[2].inside(target):
            gap_snap.switch.joined.clear()
            return
        far, at, poly, edge = nearest

        def named(q, touched):
            return landmarks.Candidate(q, f"{gap_snap.label(touched)} {layer}"), q

        near = self._straight(start, target)
        ahead = near and gap_snap.leg(start, near, width)
        if ahead:
            side = ahead._replace(at=ahead.at + ahead.sign * extension)
            calm = far > work.clearance(layer, False)
            found = gap_snap.stops(work, area.owns, layer, side, grid, rim, calm)
            if calm or any(stop.joins for stop in found):
                for stop in found[:6]:
                    yield named(near + (pya.Vector(0, stop.shift) if side.axis else pya.Vector(stop.shift, 0)),
                                stop.joins)
                if found:
                    return
            if len(points) == 2:
                return  # The wire runs beside the metal. All of it can move sideways.
        space = work.clearance(layer, False) + width // 2
        if far > space + rim:
            return
        around = area.around()
        edges = [named(q, False) for q in self._level(points, around, around.outside(target, reach, 3))]
        if far > space:
            yield from edges[:1]
            return
        d = edge.d()
        inward = pya.DVector(d.y, -d.x) / d.length()  # KLayout keeps the material on the right.

        def inside(depth):
            q = pya.DPoint(*at) + inward * depth
            return pya.Point(round(q.x / grid) * grid, round(q.y / grid) * grid)

        pixel = snap_pick.pixel(ed)
        joins = [c.point for c in centerline.centers(work, layer, inside(2 * grid), max(round(snap_pick.ENTER * pixel), 3 * grid),
                                                     width, snap_pick.APART * pixel, reach=width) or ()]
        joins += [q for q in (inside(width // 2), inside(width)) if poly.inside(q)]
        joins = [named(q, True) for q in joins if q != start]
        # The closer one of the two wins.
        near, rest = (min((q.distance(target) for _, q in found), default=None) for found in (joins, edges))
        if near is None or rest is None:
            yield from joins + edges
            return
        yield from joins + edges if gap_snap.switch.joins(near, near + rest, 0, rim) else edges + joins

    def _rests(self, path, points, area, mode):
        """(end, Candidate, legs) of the ways to the pointer where the wire cannot end in other metal of its net there.

        Each goes on to the far side of that metal, flush with it, and up to the gap in front of it.
        """
        work, layer, grid = self.hooks.work, area.layer, area.grid
        start, target = points[-2:]
        if self.panel.tracking.reference or self.panel.tracking.cycled_point is not None:
            return []
        mine = {work._cluster(layer, p) for p in points[:-1]}
        own = pya.Region([s.polygon for s in area.own.each_touching(pya.Box(start, target).enlarged(area.reach))
                          if work._cluster(layer, s.polygon.point_hull(0)) not in mine])
        if own.is_empty():
            return []
        zone = Zone((area.closed + convex_sum.grown(own, work.clearance(layer, False), (0, 0, 0, 0))).merged(), grid)
        found = []
        here = native_snap.aligned(target, native_snap.pitches(self.hooks.ed))
        level = self._straight(start, target)
        for legs in [[level]] if level else self._legs(points, here, mode, area, False, path.width):
            before, end = [start, *legs][-2:]
            way = _unit(end - before)
            if way is None:
                continue
            through = (pya.Edges(pya.Edge(end, end + way * path.width)) & own).length()
            q = end + way * (through // grid * grid)
            if grid <= through < path.width and not area.hits(q) and any(p.inside(end) for p in own.each()):
                found.append((q, landmarks.Candidate(q, f"{gap_snap.label(True)} {layer}"), [*legs[:-1], q]))
            side, tip = pya.Vector(way.y, way.x) * (path.width // 2), before + way * path.end_ext
            far = zone.ahead(tip - side, tip + side, way * round((end - before).length()))
            q = before + way * (floor(((far or 0) + 1) / grid) * grid)
            if q != before and q.sq_distance(target) < start.sq_distance(target):
                found.append((q, landmarks.Candidate(q, f"{gap_snap.label(False)} {layer}"), [*legs[:-1], q]))
        return found

    def _elsewhere(self, points, area, mode):
        """More ends, when none beside the pointer is legal. The closest one first."""
        start, target = points[-2:]
        steps = native_snap.pitches(self.hooks.ed)
        d = target - start
        n = max(abs(d.x), abs(d.y))
        found = [pya.Point(target.x, start.y), pya.Point(start.x, target.y)]
        if mode != "ortho":
            way = pya.Vector(1 if d.x > 0 else -1, 1 if d.y > 0 else -1)
            for k in (n, min(abs(d.x), abs(d.y))):
                far = area.entry(start, start + way * k)
                if far is not None and far > area.pen.width():  # Up to the border. Else it is lost, and the wire would jump away.
                    k = floor((far + 1) / hypot(1, 1) / max(steps)) * max(steps)
                found.append(start + way * k)
        found = [native_snap.aligned(q, steps) for q in found]
        # Straight out of the metal at the start no gap is left beside the wire.
        view = self.hooks.ed.view.box().to_itype(self.hooks.ed.dbu)
        zone = area.area if isinstance(area, Past) and not area.hits(target) else area
        found += zone.around().outside(target, max(view.width(), view.height()), 6)
        # What is further away than the last click only surprises.
        unique = {(q.x, q.y): q for q in found if q.sq_distance(target) < start.sq_distance(target) and not area.hits(q)}
        return sorted(unique.values(), key=lambda q: q.sq_distance(target))[:10]

    def _along(self, start, q, target, zone):
        """The end of a straight wire beside the target, if q is only a tiny step off the axis, or None."""
        near = self._straight(start, q, True)
        if not near:
            return None
        end = native_snap.aligned(target, native_snap.pitches(self.hooks.ed))
        level = near.y == start.y
        end = pya.Point(end.x, start.y) if level else pya.Point(start.x, end.y)
        if end == start:
            return None
        far = zone.entry(start, end)
        if far is not None:
            along = pya.Vector((end.x > start.x) - (end.x < start.x), (end.y > start.y) - (end.y < start.y))
            end = start + along * (floor((far + 1) / zone.grid) * zone.grid)
        return end if end != start and not zone.hits(end) else None

    def _straight(self, start, target, short=False):
        """The target without the jitter of a hand across the axis, or None if it is far from the axis.

        One step of the edit grid counts as jitter also on a ``short`` way.
        """
        ed = self.hooks.ed
        dx, dy = abs(target.x - start.x), abs(target.y - start.y)
        limit = min(snap_pick.ENTER * snap_pick.pixel(ed), max(dx, dy) / 5)
        if min(dx, dy) > (max(limit, *native_snap.pitches(ed)) if short else limit):
            return None
        q = native_snap.aligned(target, native_snap.pitches(ed))
        near = pya.Point(start.x, q.y) if dx < dy else pya.Point(q.x, start.y)
        return near if near != start else None

    def _ends(self, points, area, net, mode, width):
        """The Candidates for the end, the best one first. Those without a kind need no mark."""
        hooks, tracking = self.hooks, self.panel.tracking
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        start, target = points[-2:]
        steps, grid = native_snap.pitches(ed), area.grid
        cluster = work._cluster(layer, target)
        # Straight on goes before a tiny jog, but a short wire can still turn.
        dx, dy = abs(target.x - start.x), abs(target.y - start.y)
        own = ((start, None, round(2 * max(dx, dy) / 5)),)
        near = hooks._near(ed, layer, target, steps, own=own, wire=hooks._wire(ed, layer, width, start))
        chosen = tracking.reference or tracking.cycling
        if area.hits(target):
            if chosen:
                yield from (c for c in hooks.ordered(ed, layer, near) if not area.hits(c.point))
            else:
                tracking.selected = None  # Nothing but the border.
            view = ed.view.box().to_itype(ed.dbu)
            spots, zone = area.outside(target, max(view.width(), view.height())), self._zone(area, points, target)
            if zone is not None and self.half:
                far = spots[0].distance(target) + snap_pick.ENTER * near.px if spots else area.reach
                spots = sorted([*round_corner.tangents(zone, start, target, near.px, far, width, self.half,
                                                       self._least(points, width, area.grid, True)), *spots],
                               key=lambda q: q.sq_distance(target))
            for q in self._level(points, area, spots):
                borders = [near.border(area, q, q, axis) for axis in (0, 1)]
                if zone is not None and self.half:
                    borders = [a + b for a, b in zip(borders, round_corner.begins(zone, start, q, near, width, self.half))]
                choice = near.beside(q, borders, lambda q: not area.hits(q))
                if choice.point != start:  # The line of the start can lead back to it.
                    yield choice
                if choice.point != q:
                    yield landmarks.Candidate(q, near.wall.name)
            return
        # A border beside a straight wire would only add a tiny jog.
        borders = []
        for axis, at in enumerate((start.x, start.y)):
            # A hand that is a little off the line of the start does not meet the round side of the area there.
            q = pya.Point(start.x, target.y) if axis else pya.Point(target.x, start.y)
            q = q if q.distance(target) <= snap_pick.ENTER * near.px and not area.hits(q) else target
            borders.append([b for b in near.border(area, q, q, axis) if abs(b.at - at) >= snap_pick.APART * near.px])
        clear = None if chosen else lambda q: not area.hits(q)
        zone = None if chosen or not self.half else self._zone(area, points, target)
        if zone is not None:
            borders = [a + b for a, b in zip(borders, round_corner.begins(zone, start, target, near, width, self.half, borders))]
        found, q = hooks.ordered(ed, layer, near, borders, clear), near.here
        if mode != "ortho" and not chosen and abs(dx - dy) <= min(snap_pick.ENTER * near.px, max(dx, dy) / 5):
            # The same for a wire at 45°. Only a point goes before it.
            n = abs(q.x - start.x)
            p = start + pya.Vector(n if target.x > start.x else -n, n if target.y > start.y else -n)
            if n:
                first = 1 if found and len(found[0].sites) == 2 and not found[0].guides else 0
                back = round_corner.returns(zone, start, p, near, width, self.half) if zone is not None else []
                found[first:first] = [*near.turned(start, p).choices((borders[0] + back, borders[1]), clear)[:TRIALS],
                                      landmarks.Candidate(p, "")]
        least = round_corner.shortest(width, grid, True) if self.half and not chosen else 0

        def jogs(p):
            """Does the wire need a part at 45° that is too short for a clean corner? It could not go on from there."""
            return 0 < min(abs(p.x - start.x), abs(p.y - start.y)) < least

        if jogs(q):
            level = pya.Point(start.x, q.y) if dx < dy else pya.Point(q.x, start.y)
            found = [*(c for c in found if not jogs(c.point)), landmarks.Candidate(level, ""), *(c for c in found if jogs(c.point))]
        count = 0
        for c in found:
            p = c.point
            if (p == start or area.hits(p) or work._cluster(layer, p) != cluster and not (
                    cluster is None and c.source == layer and not c.axis)):
                continue
            count += 1
            if count > 3 * TRIALS:
                break
            yield c
        if q != start:
            yield landmarks.Candidate(q, "")

    def _legs(self, points, target, mode, area, cut, width):
        """New points up to the target, or up to the first crossing."""
        found = self._ways(points, target, mode, area, cut, width)
        if not isinstance(area, Past) or not self.hooks.ed.stops_drawing:
            return found
        # No rule allows a wire that turns back at less than 90°. Around its own parts most ways do.
        d = points[-2] - points[-3] if len(points) > 2 else pya.Vector()
        return [w for w in found if not w or d.sprod(w[0] - points[-2]) >= 0 or not d.vprod(w[0] - points[-2])]

    def _ways(self, points, target, mode, area, cut, width):
        start, before = points[-2], points[-3] if len(points) > 2 else None
        ways = bends(start, target, mode, self.vertical)
        if before is not None:
            _onward(ways, start, start - before, mode)
        way = self.touched.get(_key(points))
        if way is not None and (target - start).sprod(way) > 0 and (target - start).vprod(way):
            # The wire has been at the border straight ahead. Its corner stays there, as far back as a bend needs.
            ways.insert(0, [pya.Point(target.x, start.y) if way.x else pya.Point(start.x, target.y), target])
        found, short = [], []
        if len(ways) > 1 and cut:
            # A tiny leg cannot make a clean corner. Then leave it out.
            legs = [(a - b).length() for a, b in zip([start, ways[0][0]], ways[0])]
            if min(legs) < width:
                ways += [[w[0]] for w in ways if (w[0] - start).length() >= width]
        for way in ways:
            if way[0] == start:
                way = way[1:]
            here, taken = start, []
            for corner in way:
                far = self._entry(area, here, corner, corner == way[-1])
                if far is not None:
                    d = corner - here
                    grid = self.hooks.work.grid
                    n = max(abs(d.x), abs(d.y)) // grid
                    k = min(n, floor((far + 1) * n / d.length())) if n else 0
                    stop = here + pya.Vector(d.x // n * k, d.y // n * k) if n else here
                    # Off-grid points of the rest of a leg stay on the grid.
                    while k > 0 and area.hits(stop):
                        k -= 1
                        stop = here + pya.Vector(d.x // n * k, d.y // n * k)
                    if stop != here:
                        taken.append(stop)
                    level = taken and self._along(start, taken[-1], taken[-1], area)
                    if level:
                        taken = [level]
                    break
                taken.append(corner)
                here = corner
            else:
                found.append(taken)
                continue
            if taken:
                short.append(taken)
        if found or not cut:
            return found
        if not short or len(ways) > 1:
            # Slide along a wall that lies across the way, beside the pointer if a leg to there can be legal metal.
            past, d = points[-1] - start, target - start
            for near, far in ((pya.Vector(past.x, 0), pya.Vector(d.x, 0)), (pya.Vector(0, past.y), pya.Vector(0, d.y))):
                ends = [near, far] if near.sprod(far) > 0 and near.length() >= width else [far]
                short += [[start + v] for v in ends if v != pya.Vector() and area.entry(start, start + v) is None][:1]
        return sorted(short, key=lambda w: w[-1].sq_distance(target))

    def _entry(self, area, a, b, last):
        """Zone.entry, but at 45° the sides of the wire count, not the square around its end."""
        far, d = area.entry(a, b), b - a
        if far is not None and self.half and d.x and abs(d.x) == abs(d.y) and (last or not area.hits(b)):
            n = abs(d.x)
            if area.front.slant(a, pya.Vector(d.x // n, d.y // n), n, self.half) is None:
                return None
        return far

    def _judge(self, path, points, legs, net, choice, odd, instead=False):
        """``instead`` of what has been marked before."""
        hooks = self.hooks
        found = points[:-1] + legs
        if odd:
            grid = hooks.work.grid
            found = router.centerline([router.grid_vertex(p, grid) for p in found], path.width, grid)
        trial = path.dup()
        trial.points = found
        polygon, faults, summary = self._check(trial)
        stops = [f for f in faults if self._stops(f, net)]
        text = [summary] if summary else []
        if instead and not stops:
            hooks._clear_guides()
            self.marks = []
        if choice is not None and not stops and not (choice.kind or choice.guides):
            self.panel.tracking.lines = dict(choice.sites)  # It holds, but there is nothing to show.
        elif choice is not None and not stops:
            d = found[-1] - found[-2]
            self._mark(choice, (hooks.layer, path.width, None if d.x and d.y else int(not d.x)))
            text.append(self.panel.tracking.accept(choice) + " · snapped")
        result = path_walk._Result(trial, polygon, faults, " · ".join(text), None)
        result.choice = choice
        return result, stops

    def _join(self, path, points, legs, net, area, odd):
        """Pass over the gap in front of metal of the same net."""
        work, layer = self.hooks.work, self.hooks.layer
        line = points[:-1] + legs
        ahead = gap_snap.leg(*line[-2:], path.width)
        if ahead is None:
            return None
        ahead = ahead._replace(at=ahead.at + ahead.sign * path.end_ext)
        before = stock_preview._path_contacts(work, layer, pya.Region(self._judge(path, points, legs, net, None, odd)[0].polygon))
        for delta, touched in gap_snap.proposals(work, area.owns, layer, [ahead], (work.grid, work.grid)):
            q = legs[-1] + delta
            if q == line[-2] or area.hits(q):
                continue
            result, stops = self._judge(path, points, legs[:-1] + [q], net, None, odd)
            after = stock_preview._path_contacts(work, layer, pya.Region(result.polygon))
            if not stops and gap_snap.accepts(work, layer, before, after, touched):
                return result
        return None
