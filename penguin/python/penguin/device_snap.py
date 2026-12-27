# SPDX-License-Identifier: GPL-3.0-or-later
"""The closest places where moved devices keep every rule (#404).

As in move_snap, an obstacle grown by the reversed device and by its rule is the
set of displacements that break the rule. Only the surroundings of the pointer
are read, straight from the layout, and they are kept until it leaves them. So a
motion costs a few lookups and never a check of the design.

Only shapes that are drawn count. A drawn well decides with its border: inside its
enclosure, outside its spacing. What already touches something else that it may join
has no border there. How a Move uses these places is decided in device_place.
"""
from collections import Counter
from math import hypot
from types import SimpleNamespace
from typing import NamedTuple

from . import convex_sum, staging
from .move_snap import Spacing
from .path_keepout import Zone, _foot
from .tech import pya

LIMIT = 600  # Pieces of the borders around the pointer.
TILE_UM = 10  # Read this far around the pointer, or more if the view is wide.


class Unit(NamedTuple):
    """Values only, the instance of a hook expires."""
    index: int
    prop_id: int
    placed: str
    array: object


def unit(inst):
    return Unit(inst.cell_index, inst.prop_id, str(inst.cell_inst), inst.cell_inst.dup())


def selection_key(ed, units, shapes):
    """The selection and the view of its stationary surroundings."""
    # An Instance placement already supplies a matched extraction as its scope.
    generation = getattr(ed, "geometry_generation", None)
    return ed.revision, ed.base, generation, tuple(u[:3] for u in units), tuple(shapes), str(ed.view.box())


class Limit(NamedTuple):
    """One rule between a moved polygon and one that stays, as sets of displacements."""
    touch: list  # Boxes and polygons where the two meet, or None if the moved one belongs inside of the other.
    blocked: list
    layers: tuple
    moved: object
    other: object
    rule: str
    space: int
    part: tuple = ()  # ("in" or "out", number of the moved area, number of the drawn well)
    joins: bool = True  # Two drawn wells of one kind may become one.


class Free(NamedTuple):
    """The places around the pointer where no rule is broken."""
    zone: object   # The others.
    limits: list   # The rules that count here,
    met: list      # and those of what already lies on each other.
    own: list = ()  # Between a wire on its own gate and the active area below that gate.

    def fits(self, p):
        return not self.zone.hits(p) and all(_inside(limit.touch, p) for limit in self.met)


def _pieces(region):
    return [p.bbox() if p.is_box() else p for p in region.decompose_trapezoids_to_region().each()]


def _box(piece):
    return piece if isinstance(piece, pya.Box) else piece.bbox()


def _swept(box, tile):
    return pya.Box(box.left + tile.left, box.bottom + tile.bottom, box.right + tile.right, box.top + tile.top)


def _meet(mine, still, tile, space):
    """Where two polygons, given in pieces, touch or overlap, as far as it matters for the displacements of a tile.

    Nearly all pieces of a device are boxes.
    """
    found = []
    for a in mine:
        reach = _swept(_box(a), tile).enlarged(space)
        for b in still:
            if not _box(b).touches(reach):
                continue
            if isinstance(a, pya.Box) and isinstance(b, pya.Box):
                found.append(pya.Box(b.left - a.right, b.bottom - a.top, b.right - a.left, b.top - a.bottom))
            else:
                back = pya.Region(a).transformed(pya.Trans(pya.Trans.R180))
                found += [q for p in back.each() for q in pya.Region(b).minkowski_sum(p).each()]
    return found


def _grown(piece, distance):
    if isinstance(piece, pya.Box):
        return [convex_sum.box_sum(piece, distance)]
    return list(convex_sum.grown(pya.Region(piece), distance).each())


class Devices:
    """The surroundings of one selection."""

    def __init__(self):
        self.key = self.tile = None
        self.counted = []  # The rules around the last displacement.

    def _read(self, ed, units, shapes):
        """The selection itself, by layer."""
        key = selection_key(ed, units, shapes)
        if key == self.key:
            return
        self.key, self.tile = key, None
        layout, process = ed.top.layout(), ed.base.process
        self.own = {(u.index, u.prop_id): Counter() for u in units}
        for u in units:
            self.own[u.index, u.prop_id][u.placed] += 1
        self.shapes = {(k[0], k[3]) for k in shapes}
        rules, masks, own = tuple(process.move_spacings()), process.move_masks, {}

        def read(layer):
            if layer in own:
                return own[layer]
            index = layout.find_layer(*ed.base.tech.layers[layer])
            region = pya.Region([k[1] for k in shapes if k[0] == layer])
            for u in units if index is not None else ():
                local = pya.Region(layout.cell(u.index).begin_shapes_rec(index))
                for trans in u.array.each_cplx_trans():
                    region += local.transformed(trans)
            own[layer] = region.merged()
            return own[layer]

        self.read = read
        self.moved = {}
        for layer in {x for rule in rules for x in rule[1:3]}:
            region = read(masks.get(layer, layer))
            if layer in masks and not region.is_empty():
                region = process.move_mask(layer, region, read)
            if not region.is_empty():
                self.moved[layer] = region
        self.rules = tuple(rule for rule in rules if rule[1] in self.moved)
        self.areas, self.wells = [], []
        if process.well_layers:
            self.wells = [(well, process.well_role(well, read)) for well in read("WN").each()]
            for layer, area, within, outside in process.well_areas(read):
                bulk = {a.net for a in ed.base.anchors if a.layer == "WN" and area.bbox().contains(a.point)}
                self.areas.append((layer, area, within, outside, bulk))

    def _parted(self, instances):
        """Each of them, and whether it moves. A copy starts right on its original, which stays."""
        left = {key: Counter(placed) for key, placed in self.own.items()}
        for inst in instances:
            placed = left.get((inst.cell_index, inst.prop_id))
            moves = placed is not None and placed[str(inst.cell_inst)] > 0
            if moves:
                placed[str(inst.cell_inst)] -= 1
            yield inst, moves

    def _still(self, ed, layer, box):
        """Everything of a layer near a box that does not move."""
        top = ed.top
        index = top.layout().find_layer(*ed.base.tech.layers[layer])
        region = pya.Region()
        if index is None:
            return region
        for s in top.shapes(index).each_touching(box):
            if (s.is_box() or s.is_polygon() or s.is_path()) and (layer, hash(s)) not in self.shapes:
                region.insert(s.polygon)
        for inst in self.near:
            if inst.bbox(index).touches(box):
                for trans in inst.cell_inst.each_cplx_trans():
                    region += pya.Region(inst.cell.begin_shapes_rec_touching(index, trans.inverted() * box)).transformed(trans)
        return region.merged()

    def _limits(self, ed, at, reach):
        """Every rule between the selection and its surroundings, for the displacements near this one."""
        if self.tile and pya.Box(at, at).enlarged(2 * reach).inside(self.tile[0]):
            return self.tile[1]
        for half in (max(round(TILE_UM / ed.dbu), 6 * reach), 3 * reach):
            tile = pya.Box(at, at).enlarged(half)
            limits = self._around(ed, tile)
            if limits is not None:
                break
        self.zones, self.within = {}, {}
        self.tile = tile, limits or []  # In a very crowded place only the lines remain.
        return self.tile[1]

    def _around(self, ed, tile):
        process, dbu = ed.base.process, ed.dbu
        far = max([d for *_, d in self.rules] + [process.well_space("M", "M")[1] for _ in (self.wells + self.areas)[:1]], default=0)
        bounds = sum([region.bbox() for region in self.moved.values()] + [well.bbox() for well, _ in self.wells], pya.Box())
        sweep = _swept(bounds, tile).enlarged(far)
        self.near = [i for i, moves in self._parted(ed.top.each_touching_inst(sweep)) if not moves and not staging.staged(i)]
        found, still, parts, count = [], {}, {}, 0

        def near(layer):
            if layer not in still:
                drawn = process.move_masks.get(layer)
                if drawn:
                    region = near(drawn)
                    # All of these shapes, also where they leave this area.
                    whole = region.bbox().enlarged(1)
                    still[layer] = region if region.is_empty() else process.move_mask(
                        layer, region, lambda k: self._still(ed, k, whole), True)
                else:
                    still[layer] = self._still(ed, layer, sweep)
            return still[layer]

        def split(layer, moves):
            """(polygon, pieces, whether it is wide) of a layer."""
            if (layer, moves) not in parts:
                region = self.moved.get(layer, pya.Region()) if moves else near(layer)
                parts[layer, moves] = [
                    (poly, _pieces(pya.Region(poly)), layer in ed.base.tech.wide
                     and not process.wide_region(layer, pya.Region(poly)).is_empty()) for poly in region.each()]
            return parts[layer, moves]

        for rule, layer, other, distance in self.rules:
            for mine, a, broad in split(layer, True):
                for poly, b, wide in split(other, False):
                    space = distance
                    if layer == other and (broad or wide):
                        space = max(space, round(ed.base.tech.wide[layer][1] / dbu))
                    if not poly.bbox().touches(_swept(mine.bbox(), tile).enlarged(space)):
                        continue
                    touch = _meet(a, b, tile, space)
                    count += len(touch)
                    if count > LIMIT:
                        return None
                    if touch:
                        found.append(Limit(touch, [q for p in touch for q in _grown(p, space)], (layer, other), mine, poly, rule, space))
        for limit in self._well_limits(ed, near, tile) if self.wells or self.areas else ():
            count += len(limit.blocked)
            if count > LIMIT:
                return None
            found.append(limit)
        return found

    def _well_limits(self, ed, near, tile):
        process, whole, known = ed.base.process, pya.Box(), {}
        for layer in ("WN", *(process.well_layers if self.wells else ())):
            whole += near(layer).bbox()

        def find(layer):
            """All of what lies in these areas, also where they leave this window."""
            if layer not in known:
                known[layer] = self._still(ed, layer, whole)
            return known[layer]

        def apart(mine, other, layers, rule, space, part=(), joins=True):
            if other.bbox().touches(_swept(mine.bbox(), tile).enlarged(space)):
                touch = _meet(_pieces(pya.Region(mine)), _pieces(pya.Region(other)), tile, space)
                if touch:
                    yield Limit(touch, [q for p in touch for q in _grown(p, space)], layers, mine, other, rule, space, part, joins)

        drawn = [(well, process.well_role(well, find)) for well in near("WN").each()]
        others = [area for area in process.well_areas(find) if area[0] in ("AN", "AP")] if self.wells else ()
        for well, role in self.wells:
            for layer, area, within, outside in others:
                if within and not outside and process.well_enclosure(layer, role):
                    continue  # A PMOS that can still get into this well.
                yield from apart(well, area, ("WN", layer), *process.well_clearance(layer))
            for other, theirs in drawn:
                yield from apart(well, other, ("WN", "WN"), *process.well_space(role, theirs), joins=role == theirs)
        for k, (well, role) in enumerate(drawn):
            nets = ed.base.probe("WN", well.point_hull(0))
            for i, (layer, area, within, outside, bulk) in enumerate(self.areas):
                # A PMOS belongs into this well, unless the schematic has another bulk for it.
                reach = process.well_enclosure(layer, role) if within and not (nets and bulk and nets.isdisjoint(bulk)) else None
                if reach:
                    yield from self._within(tile, layer, area, well, *reach, ("in", i, k))
                if layer in ("AN", "AP") and (outside or not reach):
                    yield from apart(area, well, (layer, "WN"), *process.well_clearance(layer), ("out", i, k))

    @staticmethod
    def _within(tile, layer, area, well, rule, reach, part):
        """Everywhere but deep enough in the well."""
        if not _swept(area.bbox(), tile).touches(well.bbox()):
            return
        whole = _swept(area.bbox(), tile).enlarged(1) + well.bbox()
        blocked = _meet(_pieces(pya.Region(area)), _pieces(pya.Region(whole) - pya.Region(well).sized(-reach)), tile, 0)
        # Without a piece, it is deep enough everywhere in this window.
        yield Limit(None, [pya.Polygon(p) if isinstance(p, pya.Box) else p for p in blocked], (layer, "WN"), area, well, rule, reach, part)

    @staticmethod
    def _joins(ed, limit):
        """Whether what these two belong to may touch and still keep its other rules: metal of one net, or one well.

        On a shared active area only the terminals of one net fit, see device_place.
        """
        layer, other = (ed.base.process.move_masks.get(k, k) for k in limit.layers)
        if layer != other or not limit.joins:
            return False
        if layer not in ed.base.tech.routing:
            return layer not in ed.base.process.shared_layers
        return ed.base.agree([_pair(ed, limit)])

    # Places

    def _kept(self, p):
        """The Free of the rules that a displacement keeps, whatever it breaks besides."""
        kept = [limit for limit in self.counted if not _short(limit, p)]
        return Free(SimpleNamespace(hits=lambda q: any(_short(limit, q) for limit in kept)), kept, [])

    def _counts(self, ed, limits, at, reach):
        """The limits that decide around a place. In a drawn well, or nearly so, its spacing to the outside does not."""
        held = set()
        for i, limit in enumerate(limits):
            if limit.part[:1] == ("in",):
                if i not in self.within:
                    self.within[i] = Zone(pya.Region(limit.blocked).merged(), ed.base.grid)
                zone = self.within[i]
                if not zone.hits(at) or any(q.distance(at) <= reach for q in zone.outside(at, reach)):
                    held.add(limit.part[1:])
        return [i for i, limit in enumerate(limits) if not limit.part or (limit.part[0] == "in") == (limit.part[1:] in held)]

    def free(self, ed, at, reach):
        """The Free around a displacement, or None on top of something that the selection cannot join."""
        limits = self._limits(ed, at, reach)
        counted = self._counts(ed, limits, at, reach)
        met = [i for i in counted if limits[i].touch is not None and _inside(limits[i].touch, at)]
        joined, own = [limits[i] for i in met if self._joins(ed, limits[i])], ()
        if len(joined) > 1 and not _together(ed, joined):
            return None  # Each would turn a MOS another way.
        if joined:
            # A wire on its own gate also comes near the active area below that gate. This is no neighbor.
            own = {i for i in counted for one in joined
                   if limits[i].other is one.other and limits[i].layers[0] != one.layers[0] and limits[i].moved.touches(one.moved)}
            counted, met = ([i for i in found if i not in own] for found in (counted, met))
        self.counted = [limits[i] for i in counted]
        if len(met) > len(joined):
            return None
        chosen = tuple(i for i in counted if i not in met)
        if chosen not in self.zones:
            self.zones[chosen] = Zone(pya.Region([q for i in chosen for q in limits[i].blocked]).merged(), ed.base.grid)
        return Free(self.zones[chosen], [limits[i] for i in chosen], [limits[i] for i in met], [limits[i] for i in own])

    def whole(self, ed, free, p):
        """Whether what lies on each other makes one good shape there: no neck, and no second gate beside the own one."""
        for wire in free.own:
            near = pya.Region(wire.moved.moved(p - pya.Point())).sized(wire.space)
            gate = self.moved.get(wire.layers[1], pya.Region())
            if not ((pya.Region(wire.other) & near) - gate.moved(p - pya.Point())).is_empty():
                return False
        for limit in free.met:
            layer = ed.base.process.move_masks.get(limit.layers[0], limit.layers[0])
            if layer not in ed.base.tech.routing:
                continue
            mine, width = limit.moved.moved(p - pya.Point()), ed.base.rules[layer].width
            area = mine.bbox().enlarged(2 * width)
            other = pya.Region(limit.other) & pya.Region(area.enlarged(2 * width))
            pair = (pya.Region(mine) + other).merged()
            narrow = pair.width_check(width, metrics=pya.Region.Euclidian).polygons() & pya.Region(area)
            before = pya.Region()
            for one in (pya.Region(mine), other):
                before += one.width_check(width, metrics=pya.Region.Euclidian).polygons()
            if not (narrow - before).is_empty():
                return False
        return True


def ways_out(free, at, drag, steps, reach):
    """The closest places without a broken rule. Along an axis without motion the selection stays."""
    found = {}
    for p in Spacing._out(free.zone, at, drag, steps, reach):
        for x in _beside(p.x, steps[0]):
            for y in _beside(p.y, steps[1]):
                q = pya.Point(x, y)
                if free.fits(q):
                    found[x, y] = q
    return sorted(found.values(), key=lambda q: (q.sq_distance(at), q.x, q.y))


def _pair(ed, limit):
    return ed.base.process.move_masks.get(limit.layers[0], limit.layers[0]), limit.moved.point_hull(0), limit.other.point_hull(0)


def _together(ed, limits):
    """Whether metal that may touch in each of these places may do so in all of them, see terminal_swap."""
    pairs = [_pair(ed, limit) for limit in limits]
    return ed.base.agree([pair for pair in pairs if pair[0] in ed.base.tech.routing])


def _short(limit, p):
    # The zone replaces circles by polygons that are up to 0.13 % larger.
    return limit.space - _distance(limit, p) > .002 * limit.space + 1


def decides(free, place, axis, step):
    """The limit that holds a place against one more step along an axis, or None. Of several, the largest spacing."""
    best = None
    for sign in (-1, 1):
        further = place + (pya.Vector(0, sign * step) if axis else pya.Vector(sign * step, 0))
        if not free.zone.hits(further):
            continue
        for limit in free.limits:
            short = limit.space - _distance(limit, further)
            # The zone replaces circles by polygons that are up to 0.13 % larger.
            if short > -.002 * limit.space - 1:
                rank = short <= 0, -limit.space, limit.layers[0] != limit.layers[1], limit.layers[0] not in ("M1", "M2"), -short
                if best is None or rank < best[0]:
                    best = rank, limit
    return best and best[1]


def _beside(value, step):
    low = value // step * step
    return {low, value if value == low else low + step}


def _distance(limit, p):
    """How far the two polygons are apart, or how deep the area is in its well."""
    if limit.touch is not None:
        return min(_far(piece, p) for piece in limit.touch)
    mine, well = pya.Region(limit.moved.moved(p - pya.Point())), pya.Region(limit.other)
    if not (mine - well).is_empty():
        return 0
    return min((pair.distance() for pair in mine.enclosed_check(
        well, limit.space + 1, metrics=pya.Metrics.Euclidian).each()), default=limit.space + 1)


def _far(piece, p):
    if isinstance(piece, pya.Box):
        return hypot(max(piece.left - p.x, 0, p.x - piece.right), max(piece.bottom - p.y, 0, p.y - piece.top))
    if piece.inside(p):
        return 0
    return min(hypot(x - p.x, y - p.y) for x, y in (_foot(e, p) for e in piece.each_edge()))


def _inside(pieces, p):
    return any(q.contains(p) if isinstance(q, pya.Box) else q.inside(p) for q in pieces)
