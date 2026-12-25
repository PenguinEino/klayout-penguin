# SPDX-License-Identifier: GPL-3.0-or-later
"""What a snap in a child cell must not lead into: the parent that the dock outlines around it (#530).

A child snaps to its own shapes, as a top cell does. The outline attracts nothing. But a place
that is closer to it than a rule allows is no better than the one under the pointer, so a snap
may not go there. Where the pointer itself is counts as wanted: an outline that a shape is
already too close to, or on, only holds back what would make this worse.

Only the placement that is chosen in the dock counts, for no other one can be seen.
"""
from . import occurrences
from .tech import pya

MARGIN_UM = 40  # Read the parent this far around the shapes, so that most motions stay inside.
KNOWN = 2000  # Places of shapes to remember.
ON = -1


class Outline:
    def __init__(self, ed):
        self.ed = ed
        self.key = self.window = self.table = None

    def _placement(self):
        from . import stock_preview
        panel = getattr(stock_preview.hooks, "panel", None)
        return panel.context.current() if panel is not None and panel.ed is self.ed else None

    def _read(self, item, box):
        """Read the parent around a box, in the coordinates of the child."""
        ed, parent = self.ed, self.ed.parent
        key = ed.geometry_generation, parent.geometry_generation, item.path, str(item.transform)
        if self.key == key and box.inside(self.window):
            return
        self.key, self.window = key, box.enlarged(round(MARGIN_UM / ed.dbu))
        found, self.shapes, self.wide = {}, {}, set()
        for layer, polygon in around(parent, item, self.window):
            found.setdefault(layer, pya.Region()).insert(polygon)
        for layer, region in found.items():
            self.shapes[layer] = shapes = pya.Shapes()
            for polygon in region.each_merged():
                shape = shapes.insert(polygon)
                if self._broad(layer, polygon):
                    self.wide.add((layer, hash(shape)))
        self.gaps = {}

    def _broad(self, layer, polygon):
        base, box = self.ed.base, polygon.bbox()
        return (base.is_wide(layer, min(box.width(), box.height()))
                and not base.process.wide_region(layer, pya.Region(polygon)).is_empty())

    def _spaces(self, layer):
        """The layers that this one keeps a distance from, with that distance."""
        base = self.ed.base
        if self.table is None or self.table[0] is not base.process:
            names, spaces = base.tech.layers, {}
            pairs = [(k, other, space) for k in names for other, space in base.process.spacings(k)]
            pairs += [(k, other, space) for _, k, other, space in base.process.move_spacings()]
            for a, b, space in pairs:
                if a in names and b in names:
                    for one, two in ((a, b), (b, a)):
                        known = spaces.setdefault(one, {})
                        known[two] = max(space, known.get(two, 0))
            self.table = base.process, spaces
        return self.table[1].get(layer, {})

    def _near(self, item, layer, polygon, nets):
        """{shape of the parent: distance} of all that is too close to this polygon."""
        key = layer, polygon
        if key not in self.gaps:
            if len(self.gaps) >= KNOWN:
                self.gaps.clear()
            self.gaps[key] = self._measure(layer, polygon)
        return {shape: gap for shape, (gap, metal) in self.gaps[key].items()
                if not (gap == ON and shape[0] == layer and self._joined(item, layer, metal, nets()))}

    def _measure(self, layer, polygon):
        """{shape of the parent: (distance, its polygon)}, whatever the nets are."""
        found, box, base = {}, polygon.bbox(), self.ed.base
        broad = layer in base.tech.wide and self._broad(layer, polygon)
        for other, distance in self._spaces(layer).items():
            if other not in self.shapes:
                continue
            most = max(distance, base.clearance(layer, True)) if layer == other and layer in base.tech.wide else distance
            for shape in self.shapes[other].each_touching(box.enlarged(most)):
                key, metal = (other, hash(shape)), shape.polygon
                gap = _gap(polygon, metal, most if layer == other and (broad or key in self.wide) else distance)
                if gap is not None:
                    found[key] = gap, metal
        return found

    def _joined(self, item, layer, polygon, nets):
        """Is this metal of the parent on the net of the child?"""
        there = self.ed.parent.base.probe(layer, item.transform * polygon.point_hull(0))
        return len(nets) == 1 and there == {item.parent_net(net) for net in nets}

    def allows(self, moved):
        """May a snap go there? ``moved`` lists (layer, its nets as a function, polygon at the pointer, polygon after the snap)."""
        item = self._placement()
        moved = [entry for entry in moved if entry[2] != entry[3]]
        if item is None or not moved:
            return True
        box = pya.Box()
        for *_, here, there in moved:
            box += here.bbox() + there.bbox()
        self._read(item, box)
        for layer, nets, here, there in moved:
            after = self._near(item, layer, there, nets)
            if after:
                before = self._near(item, layer, here, nets)
                if any(key not in before or gap < before[key] for key, gap in after.items()):
                    return False
        return True


def _gap(a, b, space):
    """How far two polygons are apart, ON for a contact, or None from this distance on."""
    one, two = a.bbox(), b.bbox()
    if a.is_box() and b.is_box():
        dx, dy = max(one.left - two.right, two.left - one.right), max(one.bottom - two.top, two.bottom - one.top)
        if dx <= 0 and dy <= 0:
            return ON
        gap = (max(dx, 0)**2 + max(dy, 0)**2)**.5
        return gap if gap < space else None
    a, b = pya.Region(a), pya.Region(b)
    if not a.interacting(b).is_empty():
        return ON
    return min((pair.distance() for pair in a.separation_check(b, space, False, pya.Region.Euclidian).each()), default=None)


def around(parent, item, box):
    """Yield (layer, polygon) of the parent near a box of the child, both in its coordinates, without this placement of it."""
    layout = parent.top.layout()
    layers = {name: layout.find_layer(*spec) for name, spec in parent.base.tech.layers.items()}
    layers = {name: index for name, index in layers.items() if index is not None}

    def visit(cell, trans, indices, area):
        for name, index in layers.items():
            shapes = cell.shapes(index).each_touching(area) if indices else cell.begin_shapes_rec_touching(index, area)
            for polygon in pya.Region([s.polygon for s in shapes if _solid(s)] if indices else shapes).each():
                yield name, polygon.transformed(trans)
        if not indices:
            return
        for i, (inst, _, step) in enumerate(occurrences.steps(cell)):
            inside = step.inverted() * area
            if i != indices[0]:
                if inst.cell.bbox().touches(inside):
                    yield from visit(inst.cell, trans * step, (), inside)
            elif len(indices) > 1:
                yield from visit(inst.cell, trans * step, indices[1:], inside)

    yield from visit(parent.top, item.transform.inverted(), item.indices, item.transform * box)


def _solid(shape):
    return shape.is_box() or shape.is_polygon() or shape.is_path()
