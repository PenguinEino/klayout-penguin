# SPDX-License-Identifier: GPL-3.0-or-later
"""Alignment with the shapes right beside: one line per axis, shown as a temporary guide.

Only edges, midpoints, centers and terminals that are visible are used. The
result is a proposal. The caller keeps the electrical contacts and checks the
design rules on the complete shape before it moves anything. How far a line
pulls and which one wins is decided in snap_pick, as for everything else.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace

import pya

from . import landmarks, native_snap, snap_pick
from .snap_pick import BESIDE, OWN, POINTED, RULE, Place

SHAPES = 400


@dataclass(frozen=True)
class Guide:
    axis: str  # "X" for a common x, i.e. a vertical guide.
    at: int
    kind: str
    source: str
    point: pya.Point
    box: pya.Box
    rule: str = ""  # A rule boundary instead of an alignment,
    layer: str = ""  # and the layer that it holds.

    @property
    def description(self):
        if self.rule:
            return f"{self.rule} {self.axis}"
        return f"Align {self.axis} {self.source} {self.kind}"

    def end(self, point):
        return pya.Point(self.at, point.y) if self.axis == "X" else pya.Point(point.x, self.at)


def _coordinate(point, axis):
    return point.y if axis else point.x


def _span(box, axis):
    return (box.bottom, box.top) if axis else (box.left, box.right)


def _strip(axis, at, half, low, high):
    return pya.Box(low, at - half, high, at + half) if axis else pya.Box(at - half, low, at + half, high)


def _features(polygon, rectangle, axis, middle):
    """(coordinate, kind, reference point, extent) of each line on this axis."""
    box = polygon.bbox()
    if rectangle:
        total = sum(_span(box, axis))
        if not total % 2:
            yield total // 2, "Center", box.center(), box
    for edge in polygon.each_edge():
        a, b = _coordinate(edge.p1, axis), _coordinate(edge.p2, axis)
        if a == b:
            near = min((edge.p1, edge.p2), key=lambda p: (abs(_coordinate(p, 1 - axis) - middle), p.x, p.y))
            yield a, "Edge", near, edge.bbox()
        elif not rectangle and _coordinate(edge.p1, 1 - axis) == _coordinate(edge.p2, 1 - axis) and not (a + b) % 2:
            yield (a + b) // 2, "Midpoint", edge.bbox().center(), edge.bbox()


def boundaries(process, layer, bounds):
    """Text, relation, distance and mask of the rules that can stop an edge."""
    return [(f"{rule} {distance * process.dbu:g} µm", relation, distance, other)
            for rule, relation, distance, other in process.snap_limits(layer, bounds)]


def _masks(base, layer, area):
    """Merged polygons of a rule mask near this area, on screen or not."""
    if layer in base.rules:
        for shape in base._index[layer].each_touching(area):
            yield shape.polygon
    elif (mask := base.process.snap_mask(layer)) is not None:
        for polygon in mask.each_merged():
            if polygon.bbox().touches(area):
                yield polygon


def keeping(ed, layer, point):
    """Whether a point still meets the rules that the first corner of a shape already meets at ``point``.

    In a wide view the edge of the metal is close to every point. A cut that
    starts there is illegal wherever it ends.
    """
    base, spot = ed.base, pya.Box(point, point)
    joins = layer not in base.rules  # A cut has a fixed size and joins nothing.

    def clear(q, relation, distance, other):
        reach = pya.Box(q, q).enlarged(distance if relation == "inside" else distance - 1)
        found = pya.Region(list(_masks(base, other, reach)))
        if relation == "inside":
            return (pya.Region(reach) - found).is_empty()
        if joins and other == layer and not found.interacting(pya.Region(pya.Box(q, q).enlarged(1))).is_empty():
            return True  # It becomes part of that shape.
        return found.interacting(pya.Region(reach)).is_empty()

    met = [rule[1:] for rule in base.process.snap_limits(layer, spot)
           if rule[1] != "cover" and clear(point, *rule[1:])]
    return lambda q: all(clear(q, *rule) for rule in met)


def _limits(ed, axis, probe, side, limits, bounds, tol, moving):
    """Where this side of a shape just meets each rule."""
    for text, relation, distance, other in limits:
        low, high = _span(bounds, 1 - axis)
        area = _strip(axis, probe, tol + distance, low - distance, high + distance)
        for polygon in _masks(ed.base, other, area):
            if relation == "space" and polygon in moving:
                continue  # The old position of the shape itself.
            for edge in polygon.each_edge():
                at = _coordinate(edge.p1, axis)
                if at != _coordinate(edge.p2, axis) or not edge.bbox().touches(area):
                    continue
                # KLayout keeps the material on the right of each edge.
                along = _coordinate(edge.p2, 1 - axis) > _coordinate(edge.p1, 1 - axis)
                inside = 1 if along != bool(axis) else -1
                if side is not None and side != (inside if relation == "space" else -inside):
                    continue
                shift = distance if relation == "inside" else -distance
                yield at + inside * shift, text, other, edge.bbox().center(), polygon.bbox(), distance


def _pins(base, layer, axis, low, high):
    """The terminals of one extraction between two coordinates. A circuit has many, and few are near."""
    key = "pins", layer, axis
    if key not in base._cache:
        pins = sorted((a for a in base.anchors if a.layer == layer and a.label != "wire"),
                      key=lambda a: _coordinate(a.point, axis))
        base._cache[key] = [_coordinate(a.point, axis) for a in pins], pins
    at, pins = base._cache[key]
    return pins[bisect_left(at, low):bisect_right(at, high)]


def _gaps(polygon, rectangle, axis, band, extent):
    """How far a shape is away on each side across the axis: ``{side: gap}``, empty if it overlaps, None outside of the band."""
    low, high = extent
    if rectangle:
        start, end = _span(polygon.bbox(), axis)
        if start > band[1] or end < band[0]:
            return None
        spans = [_span(polygon.bbox(), 1 - axis)]
    else:
        whole = _span(polygon.bbox(), 1 - axis)
        area = _area(axis, *band, min(low, whole[0]), max(high, whole[1]))
        spans = [_span(edge.bbox(), 1 - axis) for edge in (e.clipped(area) for e in polygon.each_edge()) if edge]
        if not spans:
            return {} if polygon.inside(area.center()) else None
    gaps = {}
    for start, end in spans:
        if start >= high:
            gaps[1] = min(start - high, gaps.get(1, start - high))
        elif end <= low:
            gaps[0] = min(low - end, gaps.get(0, low - end))
        else:
            return {}
    return gaps


def _area(axis, start, end, low, high):
    return pya.Box(low, start, high, end) if axis else pya.Box(start, low, end, high)


def beside(ed, layer, axis, probes, extent, half=0, skip=(), touch=0):
    """The visible shapes right beside something, as (polygon, is a rectangle, name of its layer).

    ``probes`` are its coordinates on the axis, ``half`` is what it is wider than them, and ``extent``
    its range on the other axis. Beside it is what a band as wide as the shape, and ENTER more, meets
    first on each side across the axis. Everything behind that is hidden. What the shape overlaps
    counts too and hides nothing, nor does what is ``touch`` pixels away at most.
    """
    px, window = snap_pick.pixel(ed), ed.view.box().to_itype(ed.dbu)
    enter, search, reach, touch = (round(n * px) for n in (snap_pick.ENTER, snap_pick.SEARCH, snap_pick.REACH, touch))
    start, end, (low, high) = min(probes) - half, max(probes) + half, extent
    band, wide = (start - enter, end + enter), (start - search, end + search)
    first = reach // 8  # Most neighbors are close.
    boxes = [_area(axis, *wide, low - first, high + first)]
    if end - start > 4 * search:
        # Of what a large selection covers, only the shapes near one of its lines matter.
        boxes = [_area(axis, *wide, low - first, low), _area(axis, *wide, high, high + first)]
        boxes += [_area(axis, at - search, at + search, low, high) for at in probes]
    result = []
    for entry in landmarks.displays(ed, layer):
        found, closest = {}, {}

        def read(area):
            area &= window
            for count, (polygon, rectangle, source) in enumerate(
                    () if area.empty() else landmarks._polygons(ed, layer, area, shown=(entry,))):
                if count >= SHAPES:
                    break
                if polygon not in found and (source, polygon) not in skip:
                    found[polygon] = rectangle, source
                    for side, gap in (_gaps(polygon, rectangle, axis, band, extent) or {}).items():
                        if gap >= touch:
                            closest[side] = min(gap, closest.get(side, gap))

        for area in boxes:
            read(area)
        for side, area in enumerate((_area(axis, *wide, low - reach, low), _area(axis, *wide, high, high + reach))):
            if closest.get(side, reach) > first:
                read(area)
        for polygon, (rectangle, source) in found.items():
            gaps = _gaps(polygon, rectangle, axis, wide, extent)
            if gaps == {} or gaps and any(gap <= closest.get(side, reach) for side, gap in gaps.items()):
                result.append((polygon, rectangle, source))
    return result


def lines(ed, layers, axis, probes, extent, site, skip=(), *, half=0, limits=(), bounds=None, align=True,
          pointer=None, hollow=""):
    """The Places where one of the probes meets a line of a shape right beside, each with its Guide.

    ``extent`` is the range of the drawn shape on the other axis. ``site(at)`` tells
    where the pointer is when the probe is at this coordinate, or None if it cannot be there.

    A probe is ``(coordinate, side)``. The side is -1 or 1 for the low and high
    edge of a shape, 0 for its center and None if it is not known yet. Rule
    boundaries from ``limits`` need an edge.
    A shape under the ``pointer`` of a drawing goes before those beside it, and the edge on
    which a drawing starts does not hide them. On the ``hollow`` layer its outline does not count,
    and neither does a line beside it that is flush with the outline.
    """
    low, high = extent
    px = snap_pick.pixel(ed)
    tol, reach = round(snap_pick.SEARCH * px), round(snap_pick.REACH * px)
    middle = (low + high) // 2
    found = []

    def add(probe, at, kind, source, point, box, outline, rule="", room=0, level=BESIDE):
        if abs(at - probe) > tol:
            return
        to = site(at - probe)
        if to is None:
            return
        a, b = _span(box, 1 - axis)
        gap = 0 if rule else max(0, a - high, low - b)
        if gap <= reach:
            found.append(((kind, source, point.x, point.y, probe),
                          Place(to, RULE if rule else level, Guide("XY"[axis], at, kind, source, point, outline, rule, rule and layers[0]), room, gap)))

    window = ed.view.box().to_itype(ed.dbu)
    if limits:
        moving = [polygon for _, polygon in skip]
        for probe, side in probes:
            if side != 0:
                for at, text, source, point, box, room in _limits(ed, axis, probe, side, limits, bounds, tol, moving):
                    add(probe, at, "Limit", source, point, box, box, text, room)
    # Hidden or not: the center line of this metal pulls in both cases.
    rims = {_coordinate(edge.p1, axis) for shape in ed.base._index[hollow].each_touching(pya.Box(pointer, pointer))
            for edge in shape.polygon.each_edge()
            if _coordinate(edge.p1, axis) == _coordinate(edge.p2, axis)} if hollow else ()
    for layer in layers if align else ():
        shapes = beside(ed, layer, axis, [at for at, _ in probes], extent, half, skip, snap_pick.LEAVE if pointer else 0)
        for polygon, rectangle, source in shapes:
            pointed = pointer is not None and polygon.inside(pointer)
            if pointed and source == hollow:
                continue
            for at, kind, point, box in _features(polygon, rectangle, axis, middle):
                # Only the visible part of a shape can be a reference.
                if box.touches(window) and at not in rims:
                    for probe, _ in probes:
                        add(probe, at, kind, source, point, box, polygon.bbox(), level=POINTED if pointed else BESIDE)
        metal = [polygon for polygon, _, source in shapes if source == layer]
        for probe, _ in probes if metal else ():
            for a in _pins(ed.base, layer, axis, probe - tol, probe + tol):
                if window.contains(a.point) and any(polygon.inside(a.point) for polygon in metal):
                    at = pya.Box(a.point, a.point)
                    add(probe, _coordinate(a.point, axis), "Pin", layer, a.point, at, at.enlarged(4 * ed.base.grid))
    # Of several partners at one place always the same one gets the mark.
    return [place for _, place in sorted(found, key=lambda item: item[0])]


def _candidate(point, *guides):
    return landmarks.Candidate(point, "Align", axis="".join(g.axis for g in guides), guides=guides,
                               occurrence=tuple((g.axis, g.at) for g in guides))


def _pointer(at, step):
    """A probe that is the pointer itself, on its grid."""
    return lambda shift: None if (at + shift) % step else at + shift


def reference(ed, layer, choice):
    """The landmark to hold with T. For an alignment, the shape it refers to."""
    if choice is None:
        return None
    if choice.source:
        return replace(choice, guides=()) if choice.guides else choice
    for guide in choice.guides:
        for c in landmarks.candidates(ed, layer, guide.point, 0, limit=None):
            if c.point == guide.point and c.source:
                return c
        if guide.kind == "Pin" and guide.source == layer:
            return landmarks.Candidate(guide.point, "Pin", source=layer)
    return None


def live(ed, layer, choice):
    """Whether every shape the guides point to is still there and visible."""
    def there(g):
        if g.rule or g.kind == "Start":
            return True  # The drawing itself.
        if g.kind == "Pin":
            return landmarks.visible_pin(ed, layer, g.point)
        if g.box == pya.Box(g.point, g.point):  # A point of a ruler or a slanted shape
            return any(c.kind == g.kind and c.point == g.point for c in landmarks.candidates(ed, layer, g.point, 0, limit=None))
        return any(source == g.source and polygon.bbox() == g.box for polygon, _, source in
                   landmarks._polygons(ed, layer, pya.Box(g.point, g.point)))

    return all(there(g) for g in choice.guides)


def closing(tool, shape, point, mode, ed, layer, steps, kept):
    """Yield candidates and polygons for the automatically closed Polygon.

    The native tool moves the new corner and its closing corner together,
    along one axis only.
    """
    for axis, _, build in native_snap._proposals(tool, shape, point, mode):
        at = _coordinate(point, axis)
        found = lines(ed, (layer,), axis, ((at, None),), _span(shape.bbox(), 1 - axis), _pointer(at, steps[axis]))
        for place in snap_pick.ranked(found, at, snap_pick.pixel(ed), kept.get(axis), max(steps) // 2)[:2]:
            guide = place.what
            q = guide.end(point)
            trial = shape.polygon if q == point else build(q)
            if trial is not None and trial.num_points_hull() == shape.polygon.num_points_hull():
                yield replace(_candidate(q, guide), sites=((axis, place.at),)), trial


def _probes(low, high):
    sides = ((low, -1), (high, 1))
    return sides if (low + high) % 2 else sides + (((low + high) // 2, 0),)


def _diagonal(ed):
    return ed.view.get_config("edit-move-angle-mode") == "diagonal"


def moving(ed, tool, changes, target, grid, illegal=False, skip=None):
    """(places of each axis, trial) for a Move or a Partial corner, or None if it is no such edit.

    A place is the displacement of the whole edit. Left, center and right (bottom,
    center and top) of the moving shapes can meet a line of any shape that stays. Cuts
    and device masks also stop at the boundaries of their rules. An ``illegal`` position
    has only those. ``trial(offset)`` are the shapes this much further, or None. What the
    tool "paste" carries is not in the layout yet, so it has no place of its own. ``skip`` are
    the shapes that do not stay, if they are others than the keys of ``changes``.
    """
    drag = target.to_itype(ed.dbu) - pya.Point()
    corner = None
    if tool in ("move", "paste"):
        if any(key[1].moved(drag) != poly for key, poly in changes.items()):
            return None
    else:
        if len(changes) != 1:
            return None
        (key, poly), = changes.items()
        if not key[1].is_box() or not poly.is_box():
            return None
        a, b = key[1].bbox(), poly.bbox()
        corner = [[m for m, (old, new) in enumerate(zip(_span(a, axis), _span(b, axis))) if old != new]
                  for axis in (0, 1)]
        # A selected edge or corner. A rewound one has no fixed side.
        if not any(corner) or any(len(c) > 1 for c in corner):
            return None
        if any(c and _span(b, axis)[c[0]] - _span(a, axis)[c[0]] != _coordinate(drag, axis)
               for axis, c in enumerate(corner)):
            return None
    bounds = pya.Box()
    for poly in changes.values():
        bounds += poly.bbox()
    steps = native_snap.pitches(ed, grid)
    layers = tuple(sorted({key[0] for key in changes}))
    limits = [item for layer in layers if layer not in ed.base.tech.routing
              for item in boundaries(ed.base.process, layer, bounds)]
    if illegal and (not limits or len(changes) > 1):
        return None
    if len(changes) > 1:
        limits = ()
    new = tool == "paste"
    skip = () if new else skip or {(key[0], key[1]) for key in changes}
    places = []
    for axis in (0, 1):
        span = _coordinate(drag, axis)
        # The user (or an angle constraint) keeps this coordinate.
        if not span and not new or corner and not corner[axis]:
            places.append([])
            continue
        low, high = _span(bounds, axis)
        if corner:
            m = corner[axis][0]
            probes = ((low, high)[m], (-1, 1)[m]),
        else:
            probes = _probes(low, high)
        places.append(lines(ed, layers, axis, probes, _span(bounds, 1 - axis),
                            (_pointer if new else displacement)(span, steps[axis]),
                            skip, limits=limits, bounds=bounds, align=not illegal))
        if not corner and not new and not illegal and abs(_coordinate(drag, 1 - axis)) > 2 * snap_pick.LEAVE * snap_pick.pixel(ed) and not slanted(ed, drag):
            # Its own row or column, once the shapes have clearly left along it.
            start = bounds.moved(-drag)
            places[axis].append(Place(0, OWN, Guide("XY"[axis], _coordinate(start.center(), axis), "Start", layers[0],
                                                    start.center(), start)))

    def trial(offset):
        if not corner:
            return {key: poly.moved(offset) for key, poly in changes.items()}
        (key, poly), = changes.items()
        sides = [list(_span(poly.bbox(), axis)) for axis in (0, 1)]
        for axis in (0, 1):
            if corner[axis]:
                sides[axis][corner[axis][0]] += _coordinate(offset, axis)
        if any(low >= high for low, high in sides):
            return None
        (x1, x2), (y1, y2) = sides
        return {key: pya.Polygon(pya.Box(x1, y1, x2, y2))}

    return places, trial


def displacement(span, step):
    """The whole displacement on an axis after a shift. Never back to the original position or across it."""
    return lambda shift: None if (span + shift) % step or (span + shift) * span <= 0 else span + shift


def slanted(ed, drag):
    """1 or -1 if a drag has to stay at 45°, otherwise 0. Then y is x times this."""
    return (1 if drag.x == drag.y else -1) if _diagonal(ed) and drag.x and abs(drag.x) == abs(drag.y) else 0


def choose(ed, places, drag, steps, kept, free):
    """(offset, places) of the best displacement for a Move or Partial, or None. ``free(offset)`` can refuse one."""
    way = slanted(ed, drag)
    if way:
        # Only one way to go. Each line of the other axis is a place on it.
        kept = {0: kept.get(0, way * kept[1] if 1 in kept else None)}
        places = [*places[0], *(p._replace(at=p.at * way) for p in places[1])], ()

    def offset(answer):
        x, y = (at if p is None else p.at for p, at in zip(answer, (drag.x, drag.y)))
        return pya.Vector(x, x * way if way else y) - drag

    answer = snap_pick.choose(places, (drag.x, drag.y), snap_pick.pixel(ed), kept, lambda *found: free(offset(found)),
                              max(steps) // 2)
    return (offset(answer), answer) if any(answer) else None


def label(changes, chosen):
    """(text, marks) of the lines that were chosen for these shapes."""
    guides = [p.what for p in chosen if p and p.what]
    if not guides:
        return "", ()
    moved = pya.Box()
    for poly in changes.values():
        moved += poly.bbox()
    point = moved.center()
    for guide in guides:
        point = guide.end(point)
    choice = _candidate(point, *guides)
    return choice.description, (choice,)
