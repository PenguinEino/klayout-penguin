# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the metal of shorted nets meets.

The extraction only says that two nets are one. Give each drawn shape the net that it had for
itself, from its tag or the terminal of its device, and look where shapes of different nets touch.
A shape without either keeps the net that it had before the edit, also if the edit moved or
stretched it. Used for the marks after an edit. trace finds which shape to remove, for the verification.
"""
from collections import Counter, defaultdict, deque

from . import schematic
from .tech import pya

LIMIT = 2000  # Shapes around one short. Beyond that the caller keeps its single place.


def _own(anchors, layer, polygon, unit):
    """The nets of the terminals of ``unit`` in this shape, or of labels and ports without a unit."""
    box = polygon.bbox()
    return {a.net for a in anchors.get((layer, unit), ()) if box.contains(a.point) and polygon.inside(a.point)}


def _before(prior, layer, polygon):
    """The one net of metal that already was in this place."""
    if prior is None or layer not in prior._conductors:
        return set()
    owners = prior.probe(layer, polygon.point_hull(0))
    return set(owners) if len(owners) == 1 and (pya.Region(polygon) - prior._conductors[layer]).is_empty() else set()


def drawn(top, tech):
    """A copy of the shapes and the places of the cells in ``top``, to compare with after an edit."""
    shapes = {}
    for layer, pair in tech.layers.items():
        number = top.layout().find_layer(*pair)
        if number is not None:
            shapes[layer] = pya.Shapes()
            shapes[layer].insert(top.shapes(number))
    return shapes, Counter(map(_cell, top.each_inst()))


def _cell(inst):
    """Equal for a cell that was only moved, and its place."""
    t = inst.cplx_trans
    return (inst.cell_index, inst.na, inst.nb, str(inst.a), str(inst.b), t.angle, t.is_mirror(), t.mag), \
        (inst.trans.disp.x, inst.trans.disp.y)


def _solid(shapes):
    return Counter(str(s.polygon) for s in shapes.each() if s.is_box() or s.is_polygon() or s.is_path())


def changed(top, tech, old):
    """{layer: shapes} of all that an edit moved, changed or added in ``top``. ``old`` is from drawn()."""
    shapes, cells = old
    layout, found = top.layout(), {}
    new = Counter(map(_cell, top.each_inst())) - cells
    moved = [i for i in top.each_inst() if _cell(i) in new] if new else []
    for layer, pair in tech.layers.items():
        number = layout.find_layer(*pair)
        if number is None:
            continue
        here = found[layer] = pya.Shapes()
        for text in _solid(top.shapes(number)) - (_solid(shapes[layer]) if layer in shapes else Counter()):
            here.insert(pya.Polygon.from_s(text))
        for inst in moved:
            region = pya.Region(inst.cell.begin_shapes_rec(number))
            for trans in inst.cell_inst.each_cplx_trans() if not region.is_empty() else ():
                here.insert(region.transformed(trans))
    return found


class Edit:
    """Which shape before the edit is which one now."""
    def __init__(self, top, tech, old):
        shapes, cells = old
        self.old = shapes
        new, gone = defaultdict(list), defaultdict(list)
        now = Counter(map(_cell, top.each_inst()))
        for kind, at in now - cells:
            new[kind].append((at, (kind, at)))
        for kind, at in cells - now:
            gone[kind].append((at, None))
        for layer, before in shapes.items():
            here, there = _solid(top.shapes(top.layout().find_layer(*tech.layers[layer]))), _solid(before)
            for side, texts in ((new, here - there), (gone, there - here)):
                for text in texts:
                    polygon = pya.Polygon.from_s(text)
                    at = polygon.bbox().p1
                    side[layer, str(polygon.moved(-at.x, -at.y))].append(((at.x, at.y), (layer, polygon)))
        # What moved together has one distance. Two equal wires may only be told apart by it.
        ways = Counter((a[0] - b[0], a[1] - b[1]) for kind in new for a, _ in new[kind] for b, _ in gone.get(kind, ()))
        self.moved, self.loose, rest = {}, set(), []
        for kind, items in new.items():
            left = gone.get(kind, [])
            for (x, y), what in sorted(items, key=lambda i: -max((ways[i[0][0] - b[0], i[0][1] - b[1]]
                                                                 for b, _ in left), default=0)):
                name = what if isinstance(what[1], tuple) else (what[0], str(what[1]))
                if left:
                    source = max(left, key=lambda b: ways[x - b[0][0], y - b[0][1]])
                    left.remove(source)
                    self.moved[name] = x - source[0][0], y - source[0][1]
                else:
                    rest.append((name, what))
        # A stretched shape still covers most of itself.
        self.stretched = {}
        for name, (layer, polygon) in rest:
            if isinstance(polygon, tuple):
                self.loose.add(name)  # A new cell.
                continue
            hits = [(sum(p.area() for p in (pya.Region(p[1]) & pya.Region(polygon)).each()), str(p[1]), p[1])
                    for items in gone.values() for _, p in items if p and p[0] == layer]
            best = max(hits, default=(0,), key=lambda h: h[:2])
            if best[0]:
                self.stretched[name] = best[2]
            else:
                self.loose.add(name)

    def source(self, layer, polygon, inst):
        """The polygon before the edit, or None if it is new."""
        name = _cell(inst) if inst else (layer, str(polygon))
        if name in self.moved:
            x, y = self.moved[name]
            return polygon.moved(-x, -y)
        return None if name in self.loose else self.stretched.get(name, polygon)


def find(top, state, key, nets, tag, prior=None, kept=None, edit=None):
    """[(layer, box)] for the cluster ``key`` of ``state``. Empty if there is no clear place.

    ``prior`` is the layout before the edit and ``edit`` tells what moved. ``kept`` remembers the nets of loose shapes while
    a short lasts, because the next edit has a shorted layout before it.
    """
    kept = {} if kept is None else kept
    layout, nets = top.layout(), set(nets)
    layers = [k for k, region in state._conductors.items()
              if k in state.layers and state.layers[k] is region and k in state.tech.layers]
    net = state._circuit.net_by_cluster_id(key)
    units = {schematic.instance_name(i) for i in top.each_inst()} - {None}
    anchors = defaultdict(list)
    for a in state.anchors:
        if a.label != "wire" and a.net in nets:
            head = a.label.split("/", 1)[0].split(".", 1)[0]
            anchors[a.layer, head if head in units else ""].append(a)
    shapes, index, late = [], {}, set()
    simple = None
    for layer in layers:
        number = layout.find_layer(*state.tech.layers[layer])
        metal = state._ext.shapes_of_net(net, state._conductors[layer], True)
        if number is None or metal.is_empty():
            continue
        # A net can cross the whole layout but touch just a few scattered
        # cuts. Keep the same traversal order and cluster test, narrowing
        # the search only where every box transforms exactly in both directions.
        search = metal.bbox()
        if 1 < metal.count() <= LIMIT:
            if simple is None:
                simple = all(not i.is_complex() for c in [top.cell_index(), *top.called_cells()]
                             for i in layout.cell(c).each_inst())
            if simple:
                search = metal.extents()
        box, near = pya.Shapes(), pya.RecursiveShapeIterator(layout, top, number, search, False)
        while not near.at_end():
            shape = near.shape()
            if not (shape.is_box() or shape.is_polygon() or shape.is_path()):
                near.next()
                continue
            polygon = shape.polygon.transformed(near.trans())
            if state._cluster(layer, polygon.point_hull(0)) != key:
                near.next()
                continue
            path = near.path()
            near.next()
            unit = (schematic.instance_name(path[0].inst()) or f"cell {len(shapes)}") if path else ""
            own = {tag(shape)} & nets if not path else set()
            own = own or _own(anchors, layer, polygon, unit)
            if not own and unit not in units:
                source = edit.source(layer, polygon, path[0].inst() if path else None) if edit else polygon
                if source is not None:
                    own = {kept.get((layer, str(source)))} - {None} or _before(prior, layer, source) & nets
                if not own and (source is None or source != polygon):
                    late.add(len(shapes))
            box.insert(polygon, pya.Layout.properties_id({1: len(shapes)}))
            shapes.append((layer, polygon, unit, own))
            if len(shapes) > LIMIT:
                return []
        index[layer] = box
    found, owners = _meet(shapes, index, state, late)
    kept.update({(layer, str(polygon)): min(own) for (layer, polygon, unit, _), own in zip(shapes, owners)
                 if unit not in units and len(own) == 1})
    return found


def _meet(shapes, index, state, late):
    def touching(i):
        layer, polygon, _, _ = shapes[i]
        for other in state._neighbors[layer]:
            for s in index[other].each_touching(polygon.bbox()) if other in index else ():
                j = s.property(1)
                if j != i and s.polygon.touches(polygon):
                    yield j

    near = {}
    nets = [set(s[3]) for s in shapes]
    # A contact belongs to its own device before the wire that lies on it. Then a loose shape
    # belongs to the net next to it, and one that the edit brought comes last.
    for within, wait in ((True, late), (False, late), (False, ())):
        queue = deque(i for i, own in enumerate(nets) if len(own) == 1)
        fixed = set(i for i, own in enumerate(nets) if own)
        while queue:
            i = queue.popleft()
            if i not in near:
                near[i] = list(touching(i))
            for j in near[i]:
                if j in fixed or j in wait or within and not (shapes[i][2] and shapes[i][2] == shapes[j][2]):
                    continue
                fixed.add(j)
                nets[j] = set(nets[i])
                queue.append(j)
    found, crossed = [], []
    for i, own in enumerate(nets):
        for j in near.get(i, ()):
            if j > i and own and nets[j] and own.isdisjoint(nets[j]):
                a, b = pya.Region(shapes[i][1]), pya.Region(shapes[j][1])
                hits = a & b
                hits = (a.sized(1) & b if hits.is_empty() else hits).merged()
                same = shapes[i][0] == shapes[j][0]
                (found if same else crossed).extend((shapes[i][0], p.bbox()) for p in hits.each())
    found = _joined(found)
    # A cut below two wires that overlap tells nothing new.
    return found + [c for c in _joined(crossed) if not any(c[1].touches(box) for _, box in found)], nets


def _joined(found):
    """Overlapping hits on one layer are one place."""
    result = []
    for layer in dict.fromkeys(k for k, _ in found):
        result += [(layer, p.bbox()) for p in pya.Region([b for k, b in found if k == layer]).merged().each()]
    return result
