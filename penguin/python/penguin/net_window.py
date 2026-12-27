# SPDX-License-Identifier: GPL-3.0-or-later
"""Judge moved or resized wires from their own nets and surroundings.

A full trial extracts the whole layout for each pointer motion. Only the nets
that an edit touches, before or after it, can gain or lose a connection, and a
design rule only reaches a known distance. Both states are extracted from this
part and go through the same comparison as a full trial, so rules, messages
and markers stay the same. Whatever is wrong only because the rest is missing
is wrong in both states and cancels out.

This is for previews. The final check before a click and the transaction guard
read the complete layout.
"""
from types import SimpleNamespace

from . import editor, schematic
from .physical import Anchor, Physical, _near, _windows
from .tech import pya


class Unproven(Exception):
    """The part does not decide this edit. Check the whole layout."""


class _Pieces:
    """Stand in for the wire records, which cover the complete hierarchy."""
    @staticmethod
    def transfers(current, previous, affected):
        for net in affected:
            for layer in current.tech.routing:
                lost = previous.region(net, layer) - current.region(net, layer)
                for poly in (lost & current._conductors[layer]).each_merged():
                    if not current.follows(previous, layer, poly.point_hull(0)):
                        raise Unproven
        return ()


class Part(Physical):
    """An extraction of selected nets, with the masks for the rules around the edit."""

    def __init__(self, base, drawn, connected, anchors, far, inherited, edited):
        self._edited = [k for k in base.rules if k in edited]
        self.tech, self.dbu, self.grid, self.rules = base.tech, base.dbu, base.grid, base.rules
        self.layers = drawn
        # Completion follows whole nets. Dimensions only need the surroundings.
        self.process = self.tech.rules_type(SimpleNamespace(
            layers=connected, rules=self.rules, grid=self.grid, dbu=self.dbu, tech=self.tech))
        self.process.__dict__.update(inherited)
        self.process.texts = base.process.texts
        self._extract()
        # Whether metal is part of a device depends on the whole masks below it.
        self._raw = self._index.copy()
        for k in {k for masks in self.process.terminal_masks.values() for k in masks}:
            if k in self.process.scope_masks:
                self._raw[k] = base._raw[k]
            else:
                self._raw[k] = pya.Shapes()
                self._raw[k].insert(connected[k])
        self.unknown_labels, self.witnesses = base.unknown_labels, ()
        self.allowed_labels, self.bodies = base.allowed_labels, base.bodies
        # Terminals elsewhere keep the connected metal that they have.
        self.given, self._cache, self._shorts = anchors, {}, {}
        self._keys = [self._cluster(a.layer, a.point) if key is None else ("far", key) for a, key in zip(anchors, far)]
        self._missing = [a for a, key in zip(anchors, self._keys) if key is None]
        self._settle()
        self._wires = _Pieces

    def _dimensions(self):
        # Every rule without an edited layer finds the same in both states.
        yield from self.process.drc(self.layers, self._edited)
        yield from self.process.wired_device_drc()

    def region(self, net, layer):
        result = pya.Region()
        for cluster in self._groups.get(net, {}):
            if not isinstance(cluster, tuple):
                result += self._ext.shapes_of_net(self._circuit.net_by_cluster_id(cluster),
                                                  self._conductors[layer], True)
        return result


def _cached(base, key, make):
    if key not in base._cache:
        base._cache[key] = make()
    return base._cache[key]


def _remaining(ed, changes):
    """Old and new area by layer, and what other shapes keep of the old area."""
    layout = ed.top.layout()
    selected = {}
    for layer, _, _, identity in changes:
        selected.setdefault(layer, set()).add(identity)
    result, nets = {}, {}
    for key, new in changes.items():
        layer, old, prop_id, identity = key
        if not new.num_points_hull() or not new.area():
            raise Unproven
        removed, added, others = result.setdefault(layer, (pya.Region(), pya.Region(), pya.Region()))
        found = False
        it = ed.top.begin_shapes_rec_touching(layout.find_layer(*ed.base.tech.layers[layer]), old.bbox())
        try:
            while not it.at_end():
                shape = it.shape()
                if shape.is_box() or shape.is_path() or shape.is_polygon():
                    if it.path() or hash(shape) not in selected[layer]:
                        others.insert(it.itrans() * shape.polygon)
                    elif hash(shape) == identity:
                        found = shape.prop_id == prop_id and shape.polygon == old
                        nets[key] = editor.tag(shape, editor.NET)
                        # A port pad must also keep its label and its place.
                        if shape.property(schematic._ID) is not None:
                            raise Unproven
                it.next()
        finally:
            # An active iterator keeps the live layout locked.
            it._destroy()
        if not found:
            raise Unproven
        removed.insert(old)
        added.insert(new)
    return {k: (a.merged(), b.merged(), (a & c).merged()) for k, (a, b, c) in result.items()}, nets


def _bridges(base):
    """Clusters that the antenna check joins through a resistor."""
    result = []
    for layer, contact in base.process.antenna_bridges:
        for poly in base.layers[layer].each():
            piece = pya.Region(poly)
            cuts = _near(base._index[contact], [poly.bbox()]).interacting(piece)
            result.append((layer, poly, {base._cluster(contact, p.point_hull(0)) for p in cuts.each()}))
    return result


def _affected(base, areas):
    clusters = set()
    for layer, (removed, added, _) in areas.items():
        region = removed + added
        windows = _windows(region.merged())
        for k in base._neighbors[layer]:
            for poly in _near(base._index[k], windows).interacting(region).each():
                clusters.add(base._cluster(k, poly.point_hull(0)))
    clusters.discard(None)
    bridges = _cached(base, "antenna bridges", lambda: _bridges(base))
    crossed, grown = [], bool(bridges)
    while grown:
        grown = False
        for item in bridges:
            if item not in crossed and not item[2].isdisjoint(clusters):
                crossed.append(item)
                clusters |= item[2]
                grown = True
    clusters.discard(None)
    return clusters, crossed


def _net_masks(base, cluster):
    """The drawn masks that conduct for one cluster, as whole merged polygons."""
    net = base._circuit.net_by_cluster_id(cluster)
    result = {}
    for role, conductor in base._conductors.items():
        part = base._ext.shapes_of_net(net, conductor, True)
        if part.is_empty():
            continue
        mask = base.process.role_masks.get(role, role)
        if mask in base.process.split_masks:
            # The part next to a gate or a well edge needs the original mask.
            part = _near(base._raw[mask], [p.bbox() for p in part.each()]).interacting(part)
            for divider in base.process.split_masks[mask]:
                near = _near(base._raw[divider], [p.bbox() for p in part.each()]).interacting(part)
                result[divider] = result.get(divider, pya.Region()) + near
        result[mask] = result.get(mask, pya.Region()) + part
        # Any of these below the metal makes it a part of a device.
        found = {k: _near(base._raw[k], [p.bbox() for p in part.each()]).interacting(part)
                 for k in base.process.terminal_masks.get(role, ()) if k not in base.process.scope_masks}
        for k, region in found.items():
            if region.is_empty():
                continue
            result[k] = result.get(k, pya.Region()) + region
            for divider in base.process.split_masks.get(k, ()):
                near = _near(base._raw[divider], [p.bbox() for p in region.each()]).interacting(region)
                result[divider] = result.get(divider, pya.Region()) + near
    return result


def _surroundings(base, areas):
    """The masks that rules around the edit read, with everything on their cuts and devices."""
    drawn = base._drc_context({k: (removed + added).merged() for k, (removed, added, _) in areas.items()})
    halo = base._u(base.tech.halo_um)
    # A marker describes the whole cut or resistor, also its end far from the edit.
    windows = [p.bbox().enlarged(halo) for k in base.process.whole_masks for p in drawn[k].each()]
    if not windows:
        return drawn
    windows = [p.bbox() for p in pya.Region(windows).merged().each()]
    return {k: (region + _near(base._raw[k], windows)).merged() for k, region in drawn.items()}


def _edited(region, area):
    removed, added, kept = area
    return ((region - removed) + kept + added).merged()


def _moved_anchors(base, changes, nets):
    """The tag of a wire lies on its outline and travels with it."""
    anchors = base.given
    gone, new = set(), []
    for key, poly in changes.items():
        if not nets[key]:
            continue
        layer, old, _, _ = key
        value = Anchor(nets[key], layer, old.point_hull(0), "wire")
        at = next((i for i, a in enumerate(anchors) if a == value and i not in gone), None)
        if at is None:
            raise Unproven
        gone.add(at)
        moved = value._replace(point=poly.point_hull(0))

        def rank(a):
            return a.point.x, a.point.y, a.net

        def wire(i):
            return 0 <= i < len(anchors) and anchors[i].label == "wire" and anchors[i].layer == layer

        # Local tags are sorted by position. Reports depend on that order.
        place = at
        while wire(place - 1) and rank(anchors[place - 1]) > rank(moved):
            place -= 1
        if place == at:
            while wire(place + 1) and rank(anchors[place + 1]) < rank(moved):
                place += 1
            place += 1
        new.append((place - .5, moved))
    return gone, new


def trial(ed, changes):
    """Both states around these ``{source: polygon}`` changes, and the replacements.

    None means that only the complete layout decides.
    """
    base = ed.base
    process = base.process
    layers = {key[0] for key in changes}
    if (ed.parent or ed.stale or ed.internal or base.witnesses or hasattr(base, "device_fault")
            or not layers <= process.local_layers or not layers.isdisjoint(process.shape_layers)):
        # These parts contain merged masks, so only edits that leave all
        # individual-shape checks unchanged can be decided here.
        return None
    if ed.warned and not layers.isdisjoint(process.device_layers):
        return None  # Only the complete trial knows which device changes are confirmed.
    try:
        areas, nets = _remaining(ed, changes)
        bounds = pya.Box()
        for removed, added, _ in areas.values():
            bounds += removed.bbox() + added.bbox()
        inherited = process.beyond(bounds)
        if inherited is None:
            return None
        clusters, crossed = _affected(base, areas)
        gone, moved = _moved_anchors(base, changes, nets)
    except Unproven:
        return None
    connected = {k: pya.Region() for k in base.layers}
    for cluster in clusters:
        for k, region in _cached(base, ("masks", cluster), lambda: _net_masks(base, cluster)).items():
            connected[k] += region
    for layer, poly, _ in crossed:
        connected[layer].insert(poly)
    for layer, (_, added, _) in areas.items():
        # The edit can also bring its metal onto a device.
        for k in process.terminal_masks.get(layer, ()):
            if k not in process.scope_masks:
                region = _near(base._raw[k], _windows(added)).interacting(added)
                connected[k] += region
                for divider in process.split_masks.get(k, ()):
                    connected[divider] += _near(base._raw[divider], [p.bbox() for p in region.each()]).interacting(region)
    if not process.decided_near(areas, connected):
        return None
    for k, region in _cached(base, "guard masks", process.guard_masks).items():
        connected[k] += region
    for k in process.scope_masks:
        connected[k] = base.layers[k]
    connected = {k: region if region is base.layers[k] else region.merged() for k, region in connected.items()}
    drawn = _surroundings(base, areas)

    # The touched metal is extracted again. Its connections decide ownership.
    far = [None if key in clusters else key for key in base._keys]
    before = Part(base, drawn, connected, base.given, far, inherited, areas)
    # The nets stay the same for many positions. Their gates are only checked again if any mask differs.
    if "last part" in base._cache:
        before.process.reuse_checks(base._cache["last part"])
    base._cache["last part"] = before.process
    anchors = base.given
    if moved:
        rows = [(i, a, key) for i, (a, key) in enumerate(zip(anchors, far)) if i not in gone]
        rows = sorted(rows + [(i, a, None) for i, a in moved], key=lambda r: r[0])
        anchors, far = [a for _, a, _ in rows], [key for *_, key in rows]
    after = Part(base, {k: _edited(v, areas[k]) if k in areas else v for k, v in drawn.items()},
                 {k: _edited(v, areas[k]) if k in areas else v for k, v in connected.items()},
                 anchors, far, inherited, areas)
    return before, after, [(key[0], key[1], new, nets[key]) for key, new in changes.items()]
