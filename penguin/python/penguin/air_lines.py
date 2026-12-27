# SPDX-License-Identifier: GPL-3.0-or-later
"""The one rule for lines of missing connections: the closest points of real metal.

Pieces of a net are its extracted components. The lines are the shortest tree
over the distance between the metal where a wire can land, seen from above.
That is M1 and M2. A piece without them counts with its poly beside the devices,
and one without poly with its other conductors. A wire drawn on poly can land on
poly, too. Metal without a known net never takes part.

These points choose the partners and give the distances. A line is only drawn a
little further, into the metal, so that its ends do not look cut off (inward).
"""
from collections import defaultdict
from heapq import heapify, heappop, heappush
from math import hypot, inf
from operator import itemgetter
from typing import Any, NamedTuple

from .tech import pya


class Sets:
    def __init__(self, parent=None):
        self.parent = parent or {}

    def find(self, a):
        while (b := self.parent.get(a, a)) != a:
            a = b
        return a

    def join(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.parent[a] = b
        return a != b


def rank(tech, layer):
    """Where a wire lands: metal, then poly, then other conductors.

    The shared substrate is everywhere. It is the last place to draw to.
    """
    return 0 if layer in tech.labels else 1 if layer in tech.routing else 3 if layer in tech.globals else 2


def outline(state, cluster, drawn=None):
    """(layer, polygon) of one extracted component on its best rank, and on the layer in work."""
    net, tech = state._circuit.net_by_cluster_id(cluster), state.tech
    if "landing_layers" not in state._cache:
        layers = [[], [], [], []]
        for k, region in state._conductors.items():
            if not region.is_empty():
                layers[rank(tech, k)].append(k)
        state._cache["landing_layers"] = layers
    result = []
    for level in state._cache["landing_layers"]:
        if result:
            if drawn not in tech.routing:
                break
            if drawn not in level:
                continue
            level = (drawn,)
        for k in level:
            result.extend((k, p) for p in state._ext.shapes_of_net(net, state._conductors[k], True).each_merged())
    return result


def masks_of(state):
    """What lies on a device layer around a box."""
    return lambda layer, box: pya.Region([s.polygon for s in state._raw[layer].each_touching(box)])


def landings(tech, terminal_masks, items, masks, drawn=None):
    """Keep the places of one piece where a wire can land. ``items`` holds (layer, polygon, tag).

    Poly over diffusion takes no contact. It stays only if there is nothing else.
    """
    if not items:
        return items
    best = min(rank(tech, k) for k, *_ in items)
    items = [item for item in items if rank(tech, item[0]) == best or item[0] == drawn]
    result = []
    for k, polygon, tag in items:
        if rank(tech, k) == 1:
            over = pya.Region()
            for mask in terminal_masks.get(k, ()):
                over += masks(mask, polygon.bbox())
            if not over.is_empty():
                result += [(k, p, tag) for p in (pya.Region(polygon) - over).each_merged()]
                continue
        result.append((k, polygon, tag))
    return result or items


def metal(state, cluster, drawn=None):
    """(layer, polygon) of one extracted component where a wire can land."""
    items = [(k, p, None) for k, p in outline(state, cluster, drawn)]
    return [(k, p) for k, p, _ in landings(state.tech, state.process.terminal_masks, items, masks_of(state), drawn)]


def gap(a, b):
    """Distance of two boxes."""
    return hypot(max(a.left - b.right, b.left - a.right, 0), max(a.bottom - b.top, b.bottom - a.top, 0))


def _boxes(a, b):
    """The closest points of two boxes, in the middle of the part that faces."""
    def axis(a1, a2, b1, b2):
        if a2 < b1:
            return a2, b1
        if b2 < a1:
            return a1, b2
        middle = (max(a1, b1) + min(a2, b2)) // 2
        return middle, middle
    (x, u), (y, v) = axis(a.left, a.right, b.left, b.right), axis(a.bottom, a.top, b.bottom, b.top)
    return pya.Point(x, y), pya.Point(u, v)


def _onto(edge, p):
    d = edge.d()
    length = d.sq_length()
    t = max(0.0, min(1.0, (p - edge.p1).sprod(d) / length)) if length else 0.0
    return pya.Point(round(edge.x1 + t * d.x), round(edge.y1 + t * d.y))


def _edges(a, b):
    if (a.dx() == 0 or a.dy() == 0) and (b.dx() == 0 or b.dy() == 0):
        return _boxes(a.bbox(), b.bbox())
    return min([(_onto(a, p), p) for p in (b.p1, b.p2)] + [(p, _onto(b, p)) for p in (a.p1, a.p2)],
               key=lambda pair: pair[0].distance(pair[1]))


def closest(a, b):
    """(distance, point of a, point of b) of two polygons. One point where they overlap."""
    if a.is_box() and b.is_box():
        p, q = _boxes(a.bbox(), b.bbox())
        return hypot(p.x - q.x, p.y - q.y), p, q
    ours, theirs = a.bbox(), b.bbox()
    if ours.touches(theirs):
        common = max((pya.Region(a) & pya.Region(b)).each_merged(), key=lambda p: p.area(), default=None)
        if common is not None:
            p = common.bbox().center()
            p = p if common.inside(p) else common.point_hull(0)
            return 0.0, p, p
    best = inf, None, None
    # The nearest edges come first, so most pairs of a large outline are never compared.
    near = sorted(((gap(e.bbox(), theirs), i, e) for i, e in enumerate(a.each_edge())), key=lambda item: item[:2])
    far = sorted(((gap(e.bbox(), ours), i, e) for i, e in enumerate(b.each_edge())), key=lambda item: item[:2])
    for reach, _, e in near:
        if reach >= best[0]:
            break
        box = e.bbox()
        for bound, _, f in far:
            if bound >= best[0]:
                break
            if gap(box, f.bbox()) < best[0]:
                p, q = _edges(e, f)
                d = hypot(p.x - q.x, p.y - q.y)
                if d < best[0]:
                    best = d, p, q
    return best


def nearest(targets, polygon):
    """The closest of ``targets`` with a polygon and its box: distance, its point, target."""
    box, best = polygon.bbox(), None
    for target in sorted(targets, key=lambda t: gap(t.box, box)):
        if best and gap(target.box, box) >= best[0]:
            break
        d, _, q = closest(polygon, target.polygon)
        if best is None or d < best[0]:
            best = d, q, target
    return best


def half(state, layer):
    """How far a line goes into the metal: half of the smallest wire."""
    return state.rules[layer].width // 2 if layer in state.rules else 0


def inward(polygon, p, q, depth):
    """The point next to the edge point ``p`` that is ``depth`` inside, closest to ``q``.

    Metal too narrow for that gives its center line, and a small pad its center.
    """
    if polygon.is_box():
        box = polygon.bbox()
        x, y = min(depth, box.width() // 2), min(depth, box.height() // 2)
        return pya.Point(max(box.left + x, min(box.right - x, q.x)), max(box.bottom + y, min(box.top - y, q.y)))
    if depth < 2:
        return p
    # A wide supply net can have a very large outline. Only the part around p matters.
    around = pya.Region(polygon) & pya.Region(pya.Box(p, p).enlarged(5 * depth))

    def toward(point, region):
        pieces = list(region.each_merged())
        if any(piece.inside(point) for piece in pieces):
            return point
        return min((_onto(edge, point) for piece in pieces for edge in piece.each_edge()), key=point.distance, default=None)

    def at(e):
        inner = around.sized(-e)
        entry = toward(p, inner)
        # A sharp corner of 45 degrees is 2.6 times as deep. Anything beyond is other metal
        # behind a narrow part.
        if entry is None or entry.distance(p) > 2.7 * e + 2:
            return None
        # Aim at q, but stay beside p. Another arm of the metal may be closer to q.
        return toward(q, inner & pya.Region(pya.Box(entry, entry).enlarged(e))) or entry
    # A wire of exactly the smallest width would vanish at its half.
    low, high = 0, depth - 1
    best = at(high)
    if best is not None:
        return best
    while high - low > max(1, depth // 50):
        middle = (low + high) // 2
        found = at(middle)
        if found is None:
            high = middle
        else:
            low, best = middle, found
    return best or p


class Part(NamedTuple):
    key: Any
    polygon: pya.Polygon
    box: pya.Box
    depth: int  # How far inside its lines end.


def parts_of(state, items):
    """Parts from (key, layer, polygon)."""
    return [Part(key, polygon, polygon.bbox(), half(state, layer)) for key, layer, polygon in items]


class Field:
    """Metal pieces, each a Part, under a spatial index."""
    def __init__(self, parts):
        self.parts = list(parts)
        self.box = sum((part.box for part in self.parts), pya.Box())
        self.shapes = pya.Shapes()
        self.known = {}  # By property set, a part and the sides of its box.
        for i, part in enumerate(self.parts):
            # Dense numbers reuse the few property sets that KLayout interns.
            number, box = pya.Layout.properties_id({1: i}), part.box
            self.known[number] = part, box.left, box.bottom, box.right, box.top
            self.shapes.insert(part.polygon, number)

    def near(self, box):
        for item in self.around(box):
            yield item[0]

    def around(self, box):
        known = self.known
        return [known[shape.prop_id] for shape in self.shapes.each_touching(box)]


class _Search:
    def __init__(self, fields):
        self.fields = fields
        limit = sum((f.box for f in fields), pya.Box())
        self.limit = limit.width() + limit.height()
        self.known = {}  # Distances of polygons. Rounds ask for the same pair again.
        self.reach = {}
        self.beside = {}  # By part, how far around it was searched and what is there.

    def _beside(self, own, radius):
        """(distance of the boxes, order in the index, how far to the side, part) around a part, the closest first."""
        done = self.beside.get(id(own))
        if done is None or done[0] < radius:
            box, found = own.box, []
            left, bottom, right, top = box.left, box.bottom, box.right, box.top
            for field in self.fields:
                for other, l, b, r, t in field.around(box.enlarged(radius)):
                    dx, dy = max(left - r, l - right, 0), max(bottom - t, b - top, 0)
                    found.append((hypot(dx, dy), len(found), max(dx, dy), other))
            done = self.beside[id(own)] = radius, sorted(found, key=itemgetter(0, 1))
        return done[1]

    def partner(self, root, members, roots):
        """The closest metal outside of this piece, exactly. Of equal ones the first in the index."""
        best = first = None
        reach = self.reach.get(root, 4000)
        while True:
            for own in members:
                radius, first = reach if best is None else min(reach, int(best[0]) + 1), None
                for distance, order, aside, other in self._beside(own, radius):
                    if best is not None and distance > best[0]:
                        break
                    if roots[other.key] == root or aside > radius:
                        continue
                    pair = id(own), id(other)
                    found = self.known.get(pair)
                    if found is None:
                        found = self.known[pair] = closest(own.polygon, other.polygon)
                    if best is None or found[0] < best[0] or first is not None and found[0] == best[0] and order < first:
                        best, first = (*found, own, other), order
            if best and best[0] <= reach or reach > self.limit:
                self.reach[root] = reach
                return best
            # Nothing closer can hide outside of this window.
            reach = int(best[0]) + 1 if best else reach * 4


def tree(fields, sets=None):
    """The shortest tree: (distance, p, q, part, part). ``sets`` holds what is joined already.

    Each round links every piece but the largest to its closest partner. So a
    large supply net is never scanned as a whole.
    """
    sets = sets or Sets()
    search, result = _Search(fields), []
    entries = [part for field in fields for part in field.parts]
    while True:
        pieces, roots = defaultdict(list), {}
        for entry in entries:
            root = roots[entry.key] = sets.find(entry.key)
            pieces[root].append(entry)
        if len(pieces) < 2:
            return sorted(result, key=lambda link: link[0])
        rest = sorted(pieces.items(), key=lambda item: len(item[1]))[:-1]
        links = [search.partner(root, members, roots) for root, members in rest]
        for link in sorted(links, key=lambda link: link[0]):
            if _join(sets, link):
                result.append(link)


def _join(sets, link):
    return sets.join(link[3].key, link[4].key)


def extend(standing, still, moving, sets):
    """The same tree for moving metal beside a field whose own tree is known.

    Links of standing metal can only come from that tree. Short ones come first,
    and the box distance puts off measuring until a pair can matter.
    """
    if not moving:
        return [link for link in still if _join(sets, link)]
    if len(moving) * (len(moving) + len(standing.parts)) > 6000:
        return tree([standing, Field(moving)], sets)
    order = [(link[0], i, link, None) for i, link in enumerate(still)]
    for i, a in enumerate(moving):
        for b in (*moving[i + 1:], *standing.parts):
            order.append((gap(a.box, b.box), len(order), None, (a, b)))
    heapify(order)
    result, left = [], len({sets.find(part.key) for part in (*moving, *standing.parts)})
    while order and left > 1:
        _, i, link, pair = heappop(order)
        if link is None:
            # Only a bound so far. Measure when no shorter link remains.
            a, b = pair
            if sets.find(a.key) != sets.find(b.key):
                link = *closest(a.polygon, b.polygon), a, b
                heappush(order, (link[0], i, link, None))
        elif _join(sets, link):
            result.append(link)
            left -= 1
    return result


def lines(state, clusters, joined=(), drawn=None):
    """The tree over these components of an extraction. ``joined`` ones count as one.

    ``drawn`` is the layer of the wire in work.
    """
    if len(clusters) < 2:
        return []
    sets, joined = Sets(), [key for key in clusters if key in joined]
    for key in joined[1:]:
        sets.join(key, joined[0])
    return tree([Field(parts_of(state, ((key, k, p) for key in clusters for k, p in metal(state, key, drawn))))], sets)


_drawn = {}  # (net, layer in work) -> the metal and its lines. Most edits leave most nets alone.


def drawing(state, name, clusters, joined=(), drawn=None):
    """(start, end, what to draw) for each line of a net. Measured again only if its metal differs."""
    if len(clusters) < 2:
        return []
    metals = tuple((i, k, p) for i, key in enumerate(clusters) for k, p in metal(state, key, drawn))
    inputs = state.tech, state.dbu, tuple(key in joined for key in clusters), metals
    known = _drawn.get((name, drawn))
    if known is None or known[0] != inputs:
        if len(_drawn) > 4000:
            _drawn.clear()
        sets, first = Sets(), None
        for i, together in enumerate(inputs[2]):
            if together:
                first = i if first is None else first
                sets.join(i, first)
        links = tree([Field(parts_of(state, metals))], sets)
        known = _drawn[name, drawn] = inputs, [(link[1], link[2], shape(link, state.grid)) for link in links]
    return known[1]


def shape(link, grid):
    """What to draw for a link of the tree. A box where the line is too short to
    see, or where metal of two layers already overlaps and needs a via."""
    _, p, q, a, b = link
    if p.distance(q) <= 10 * grid:
        return pya.Box(p, q).enlarged(10 * grid)
    # Each end looks at the other one inside, so the line is straight where it can be.
    first = inward(a.polygon, p, q, a.depth)
    last = inward(b.polygon, q, first, b.depth)
    if first.x != last.x and first.y != last.y:
        first = inward(a.polygon, p, last, a.depth)
    return pya.Edge(first, last)
