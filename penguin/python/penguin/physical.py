# SPDX-License-Identifier: GPL-3.0-or-later
"""TR-1um interactive routing checks, with all coordinates in top-cell DBU.

Build a new Physical after an edit. A preview reuses the immutable extraction
and its spatial indexes. No preview writes to the layout. The process adapter
lists the official rules without a local check. The deck remains the signoff.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import copy
from functools import cached_property
import re
from typing import NamedTuple
import weakref

from . import air_lines, device_edit
from .tech import current, detached as _detached, same_polygons as _same_polygons, Reads, Violation, pya
from .retained import Wires, owned_array
from .terminal_swap import Swap, turn, unit

# Compatibility for TR-1um scripts. Extraction always uses its own profile.
from .tr1um import LAYERS


class Anchor(NamedTuple):
    net: str
    layer: str
    point: pya.Point
    label: str = ""
    other: str = ""  # The net if its MOS is the other way round, see terminal_swap


class Rule(NamedTuple):
    width: int
    space: int


def _same_area(merged, other):
    # A different polygon decomposition can still cover the same area.
    return _same_polygons(merged, other) or (merged ^ other).is_empty()


def _excess(issues, known):
    """Unmatched occurrences, retaining the order and the actual new markers."""
    remaining = Counter(known)
    for issue in issues:
        if remaining[issue]:
            remaining[issue] -= 1
        else:
            yield issue


def _windows(region, margin=0):
    """Only inspect the corridors occupied by a bent route, not its interior."""
    if region.is_box():
        return [region.bbox().enlarged(margin)]
    parts = region.decompose_trapezoids_to_region()
    # A shape with many holes can span thousands of overlapping search boxes.
    if parts.count() > 64:
        return [region.bbox().enlarged(margin)]
    return [part.bbox().enlarged(margin) for part in parts.each()]


def _near(shapes, windows, unions=None):
    if shapes.is_empty():
        return pya.Region()
    if unions is not None and len(windows) > 1:
        # The next via may see the same polygons. Search every window
        # again. Reuse only the union of identical hits on this mask.
        hits = tuple(s for box in windows for s in shapes.each_touching(box))
        saved = unions.get(shapes)
        if saved is not None and saved[0] == hits:
            return saved[1]
        result = pya.Region([s.polygon for s in hits]).merged()
        unions[shapes] = hits, result
        return result
    result = pya.Region()
    for box in windows:
        for shape in shapes.each_touching(box):
            result.insert(shape.polygon)
    return result.merged() if len(windows) > 1 else result


def _square(point, radius):
    return pya.Region(pya.Box(point, point).enlarged(radius))


def _nets(anchors):
    """Count nets by their anchors, regardless of occurrence numbers.

    Numbers are ignored as names only. Anchors that shared a net must still
    share one, so a renamed wire can never hide a new conflict.
    """
    members = defaultdict(Counter)
    for a in anchors:
        members[a.net][a.layer, a.point.x, a.point.y, a.label] += 1
    return Counter((re.sub(r"\[\d+\]/", "/", net), frozenset(items.items()))
                   for net, items in members.items())


class Physical:
    allowed_labels = None
    rewired = {}  # By cell and layer, drawn metal that Keep connected left alone.
    bodies = None  # Devices of the linked schematic, see device_edit
    _measured = None  # Copies of what _dimensions has found.
    _matched_tree = None  # Exact records of a repeated hierarchy already compared with the flattened regions.
    tolerates_shorts = False  # Read in a mode where edits may leave shorts, see open_edits
    _whole, tied, names, shorted = None, frozenset(), frozenset(), False  # Of a drawing, see joined

    def __init__(self, top, anchors, tech=None):
        self.tech = tech or current(top)
        layout = top.layout()
        self.dbu = layout.dbu
        self.grid = self.tech.grid(self.dbu)
        self.rules = {k: Rule(self._u(w), self._u(s))
                      for k, (w, s) in self.tech.widths_spaces.items()}
        self.layers = {}
        for k, spec in self.tech.layers.items():
            i = layout.find_layer(*spec)
            self.layers[k] = (pya.Region() if i is None else
                              pya.Region(top.begin_shapes_rec(i)).merged())
        self.process = self.tech.rules_type(self)
        self.process.texts = self.process.text_inputs(top)
        self.process.shapes = self.process.shape_inputs(top)
        self._extract()
        self.unknown_labels = getattr(anchors, "unknown_labels", ())
        self.witnesses = getattr(anchors, "witnesses", ())
        self._bind(anchors)
        self._wires = Wires(top, self.tech)

    def _bind(self, anchors):
        self.given = [Anchor(*a) for a in anchors]
        self._keys, self._missing, self._cache, self._shorts = [], [], {}, {}
        self._standing = {}  # The faults around the last drawing on some layers, see local_drc().
        self._alternate = None
        for a in self.given:
            if not a.net or a.layer not in self._conductors:
                raise ValueError(f"Invalid anchor: {a}")
            self._keys.append(self._cluster(a.layer, a.point))
            if self._keys[-1] is None:
                self._missing.append(a)
        self._settle()

    def _settle(self, joined=(), net=None):
        """Take the nets that the terminals have with this metal, see terminal_swap."""
        turned, self._open = (), {}
        if any(a.other for a in self.given):
            if "swap" not in self._cache:
                self._cache["swap"] = Swap(self.given, self._keys)
            turned, self._open = self._cache["swap"].settle(joined, net)
        self.anchors = [turn(a) if a.other and unit(a.label) in turned else a
                        for a in self.given] if turned else self.given
        self._own()

    def _own(self):
        self._owners = defaultdict(set)
        self._groups = defaultdict(lambda: defaultdict(list))
        for a, key in zip(self.anchors, self._keys):
            if key is not None:
                self._owners[key].add(a.net)
                self._groups[a.net][key].append(a)

    @property
    def whole(self):
        """The extraction of the layout, without the drawing of joined()."""
        return self._whole or self

    @property
    def name(self):
        """The net of the drawing. While it can still take two, the one that the schematic has there."""
        return self._name if self.tied else None

    def joined(self, keys):
        """What a drawing that connects these pieces of metal sees.

        Its own metal and everything that it can still be connected to have one net,
        so nothing of that is in its way. A MOS that it already touches is decided,
        see terminal_swap. Without an undecided MOS this is the extraction itself.
        """
        base = self.whole
        if not base._open:
            return base
        # Which piece of a net it is does not matter once that net is decided.
        tied = self.tied.union(base._settled(key) for key in keys if key in base._owners)
        if not tied:
            return base
        views = base._cache.setdefault("joined", {})
        if tied not in views:
            if len(views) >= 64:
                views.clear()
            views[tied] = base._joined(tied)
        return views[tied]

    def _settled(self, key):
        """The first piece of the same net, or this piece if it is shorted or can still take two nets."""
        if key in self._open or len(self._owners[key]) > 1:
            return key
        net, = self._owners[key]
        first = self._cache.setdefault("settled", {})
        if net not in first:
            first[net] = min(k for k in self._groups[net] if k not in self._open and len(self._owners[k]) == 1)
        return first[net]

    def joined_by(self, additions):
        """joined() with everything that these additions touch."""
        base = self.whole
        if not base._open:
            return self
        asked = tuple((layer, *(p.dup() for p in region.each())) for layer, region in additions.items())
        found = base._cache.setdefault("joined_by", {})  # One motion asks for the same shape several times.
        if asked not in found:
            if len(found) >= 256:
                found.clear()
            found[asked] = frozenset(self._cluster(k, p.point_hull(0)) for layer, region in additions.items()
                                     for k, p, _ in self._touches(layer, region))
        return self.joined(found[asked])

    def _joined(self, tied):
        view = copy(self)
        view._whole, view.tied, view._shorts = self, tied, {}
        view._cache = {key: value for key, value in self._cache.items() if key == "swap" or key[0] == "off_device"}
        nets = set().union(*(self._owners[key] for key in tied))
        if len(nets) > 1 or not self._open.keys().isdisjoint(tied):
            view._settle(tied)
            now = set().union(*(view._owners[key] for key in tied))
            # What cannot be connected can also show as a short at the other end of a device.
            if len(now) > 1 or len(nets) > 1 and view._conflicts() > self._conflicts():
                view.anchors, view._open, view._owners, view._groups = self.anchors, self._open, self._owners, self._groups
                view._name, view.names, view.shorted = min(nets), frozenset(nets), len(nets) > 1
                view.pieces = frozenset(view._groups[view._name])
                return view  # Nothing else is for it.
            nets = now
        else:
            view._own()
        own = view._open.get(min(tied))
        view._open.update((key, own) for key in tied if own)
        view._name, view.names = own[1] if own else min(nets), frozenset(own[1:] if own else nets)
        view.pieces, view.shorted = frozenset(view._groups[view._name]), False
        for key in list(view._owners if own else view._open):
            owners = view._owners[key]
            group, *choice = view._open.get(key, (None, *owners))
            if (owners != nets and len(owners) == 1 and not view.names.isdisjoint(choice)
                    and not (own and group == own[0])):
                net, = owners
                view._groups[view._name][key] += [a._replace(net=view._name) for a in view._groups[net].pop(key)]
                view._owners[key] = nets
        return view

    def _conflicts(self):
        return sum(len(owners) > 1 for owners in self._owners.values())

    def agree(self, pairs):
        """Can all of these pieces of metal meet without a short? Each pair is (layer, point, point)."""
        found = [tuple(self._cluster(layer, p) for p in both) for layer, *both in pairs]
        owners = [[self._owners.get(key) for key in both] for both in found]
        if not all(a and b for a, b in owners):
            return False
        if all(a == b for a, b in owners) or not self._open:
            return all(a == b for a, b in owners)
        key = "agree", frozenset(found)
        if key not in self._cache:
            sets, nets = air_lines.Sets(), defaultdict(set)
            for both in found:
                sets.join(*both)
            keys = [None if k is None else sets.find(k) for k in self._keys]
            turned, _ = Swap(self.given, keys).settle()
            for a, k in zip(self.given, keys):
                nets[k].add(a.other if a.other and unit(a.label) in turned else a.net)
            self._cache[key] = all(len(nets[sets.find(a)]) == 1 for a, _ in found)
        return self._cache[key]

    def pin(self, label):
        """The terminal at this place of a device, with the net that it has now."""
        return next(a for given, a in zip(self.given, self.anchors) if given.label == label)

    def _placements(self, top, binding):
        layout = top.layout()
        layers = {k: layout.find_layer(*spec) for k, spec in self.tech.layers.items()}
        definitions, children, transforms = {}, {}, Counter()
        for index in [top.cell_index(), *top.called_cells()]:
            cell = layout.cell(index)
            children[index] = Counter()
            for k, li in layers.items():
                if li is not None and not cell.shapes(li).is_empty():
                    definitions[index, k] = pya.Region(cell.shapes(li)).merged()
            for inst in cell.each_inst():
                ident = binding(inst)
                trans = inst.cplx_trans
                if ident and not inst.is_regular_array() and trans.mag == 1 and trans.angle % 90 == 0:
                    children[index][inst.cell_index, ident] += 1
                    transforms[index, ident, owned_array(inst)] += 1
                else:
                    children[index][owned_array(inst)] += 1
        return definitions, children, transforms

    def capture_placements(self, top, binding):
        """Remember definitions once per cell, independent of occurrence count.

        Only rigid transforms of already identified instances may vary. Keep
        unbound child transforms so that changing an internal PCell or contact
        cannot be hidden by moving an unrelated placed device.
        """
        self._definitions, self._children, self._transforms = self._placements(top, binding)
        self._root = top.cell_index()
        return self

    def _repeated_tree(self, top):
        """Read each definition once, including all occurrences. Keep no live shape or array handles."""
        if not top.child_instances():
            return None
        layout = top.layout()
        children, count = {}, 0
        for index in [top.cell_index(), *top.called_cells()]:
            children[index] = []
            for inst in layout.cell(index).each_inst():
                # owned_array copies single placements and regular grids. It
                # cannot describe the other offsets of an OASIS repetition.
                size = inst.size()
                if inst.is_complex() or (size != 1 and not inst.is_regular_array()):
                    return None
                children[index].append(owned_array(inst))
                count += size
        if count < len(children):  # Each cell is used just once.
            return None
        layers = {k: layout.find_layer(*spec) for k, spec in self.tech.layers.items()}
        records = {}
        for index in children:
            cell = layout.cell(index)
            for k, li in layers.items():
                if li is not None and not cell.shapes(li).is_empty():
                    records[index, k] = tuple(p.dup() for p in pya.Region(cell.shapes(li)).each())
        return top.cell_index(), children, records

    def matches(self, top, anchors, binding=None, *, identities=False):
        """Is this still the exact physical baseline for a new editor transaction?

        Check fresh anchors including labels and properties, not cached revision
        counters. Compare local polygons and every transform in a linked design
        so repeated instances need no second flattened extraction.
        """
        layout = top.layout()
        if (layout.dbu != self.dbu or list(anchors) != self.given
                or getattr(anchors, "unknown_labels", ()) != self.unknown_labels
                or getattr(anchors, "witnesses", ()) != self.witnesses):
            return False
        if (self.process.text_inputs(top) != self.process.texts
                or self.process.shape_inputs(top) != self.process.shapes):
            return False
        if identities and not self._wires.matches(Wires(top, self.tech)):
            return False
        if binding is not None:
            if not hasattr(self, "_children"):
                return False
            definitions, children, transforms = self._placements(top, binding)
            return (children == self._children and transforms == self._transforms
                    and definitions.keys() == self._definitions.keys()
                    and all(_same_area(v, self._definitions[k]) for k, v in definitions.items()))
        if hasattr(self, "_children"):
            return False
        # An unchanged tree gives exactly the same input to every recursive
        # iterator. A reordered or repartitioned layout can still match by area.
        tree = self._repeated_tree(top)
        if tree is not None and tree == self._matched_tree:
            return True
        for k, spec in self.tech.layers.items():
            i = layout.find_layer(*spec)
            if i is None:
                if not self.layers[k].is_empty():
                    return False
            else:
                live = pya.Region(top.begin_shapes_rec(i))
                # Compare the actual records before paying for a union.
                # Restore default semantics for the original XOR fallback.
                live.merged_semantics = False
                if _same_polygons(self.layers[k], live):
                    continue
                live.merged_semantics = True
                if not (self.layers[k] ^ live).is_empty():
                    return False
        self._matched_tree = tree
        return True

    def after_rollback(self, top):
        """Restore the wire lookup after native undo may have changed shape IDs.

        Preserve the previous baseline for any existing readers. Display and
        edit start still compare all geometry and anchors against the live DB.
        """
        wires = Wires(top, self.tech)
        if wires.indices != self._wires.indices:
            return None
        if self._wires.matches(wires):
            return self
        if not self._wires.matches(wires, identities=False):
            return None
        restored = copy(self)
        restored._wires = wires
        restored._cache = self._cache.copy()
        return restored

    def _placement_error(self, previous):
        if getattr(self, "_children", None) != getattr(previous, "_children", None):
            return Violation("UNSUPPORTED", "Protected device hierarchy changed during placement",
                             "", pya.Box())
        if hasattr(self, "_definitions"):
            here, old = self._definitions, previous._definitions
            for key in {**old, **here}:
                _, k = key
                if k not in self.tech.movable and k not in self.tech.internal:
                    continue
                a, b = here.get(key, pya.Region()), old.get(key, pya.Region())
                if _same_area(a, b):
                    continue
                # Shapes beside the devices can move along with them.
                if key[0] == self._root and not any(
                        state.bodies.changed(k, a ^ b) for state in (previous, self) if state.bodies):
                    continue
                return Violation("UNSUPPORTED", f"Protected device layer {k} changed during placement",
                                 k, (self.layers[k] ^ previous.layers[k]).bbox())

    def _material(self, index, k):
        """One layer of a definition with its children, from the captured values."""
        found = self._definitions.get((index, k))
        result = pya.Region() if found is None else found.dup()
        for array in self._arrays(index):
            self._place(result, array, k)
        return result

    def _place(self, result, array, k):
        child = self._material(array.cell_index, k)
        if not child.is_empty():
            for trans in array.each_cplx_trans():
                result += child.transformed(trans)

    def _arrays(self, index):
        for key in self._children[index]:
            if not isinstance(key, tuple):
                yield key
        yield from (array for parent, _, array in self._transforms if parent == index)

    def _moved_only(self, previous, k, part):
        """One moved device can take the place of another, as in a swap.

        That metal carries the binding of its own device. Nothing was retained
        unless a shape or device that stayed also covers it.
        """
        if not hasattr(self, "_children") or not hasattr(previous, "_children"):
            return False
        root = next(iter(self._children))
        moved = [array for index, _, array in self._transforms - previous._transforms if index == root]
        now, fixed = pya.Region(), pya.Region()
        for array in self._arrays(root):
            self._place(now if array in moved else fixed, array, k)
        kept = self.rewired.get(self._wires.root)
        if kept is not None:
            # Wires that follow a move are redrawn. Only the others stayed.
            now += self._definitions.get((root, k), pya.Region())
            fixed += kept.get(k, pya.Region())
        else:
            for state in (self, previous):
                if (root, k) in state._definitions:
                    fixed += state._definitions[root, k]
        part = pya.Region(part)
        return (part - now).is_empty() and (part & fixed).is_empty()

    def _u(self, um):
        return round(um / self.dbu)

    def _extract(self):
        r = self.layers
        self._conductors = self.process.conductors()
        self._ext = pya.LayoutToNetlist("penguin", self.dbu)
        self._neighbors = defaultdict(list)
        for k, reg in self._conductors.items():
            self._ext.register(reg, k)
            self._ext.connect(reg)
            self._neighbors[k].append(k)
        for a, b in self.tech.connections:
            self._ext.connect(self._conductors[a], self._conductors[b])
            self._neighbors[a].append(b)
            self._neighbors[b].append(a)
        for k, name in self.tech.globals.items():
            self._ext.connect_global(self._conductors[k], name)
        self._ext.extract_netlist()
        self._circuit = self._ext.netlist().top_circuit()
        self._cluster_index = {}
        self._cluster_ids = {}
        self._index = {}
        for k, region in {**r, **self._conductors}.items():
            shapes = pya.Shapes()
            shapes.insert(region)
            self._index[k] = shapes
        self._raw = self._index.copy()
        self._masks = tuple(k for k in r if k not in self._conductors and not r[k].is_empty())
        for k in r.keys() & self._conductors.keys():
            if r[k] is not self._conductors[k]:
                shapes = pya.Shapes()
                shapes.insert(r[k])
                self._raw[k] = shapes

    def _cluster(self, layer, point):
        # L2N probe_net uses a ±1 DBU test shape and also hits connected
        # layers. A net tag must instead land on this exact closed mask.
        conductor = self._conductors[layer]
        if conductor.is_empty():
            return None
        if layer not in self._cluster_index:
            # This is a flat, immutable extraction. Keep synthetic properties
            # off the layout and the untagged index used for rule checks.
            if not self._cluster_ids:
                # KLayout interns property sets globally. Dense ordinals
                # reuse those sets across layers, layouts and revisions.
                for i, net in enumerate(self._circuit.each_net()):
                    self._cluster_ids[pya.Layout.properties_id({1: i})] = net.cluster_id
            shapes = pya.Shapes()
            for prop_id, key in self._cluster_ids.items():
                net = self._circuit.net_by_cluster_id(key)
                self._ext.shapes_of_net(net, conductor, True, shapes, prop_id)
            self._cluster_index[layer] = shapes
        for shape in self._cluster_index[layer].each_touching(pya.Box(point, point)):
            if shape.polygon.inside(point):
                return self._cluster_ids[shape.prop_id]
        return None

    def probe(self, layer, point):
        """A conflict returns *all* owners. No owner is not permission to route."""
        return frozenset(self._owners.get(self._cluster(layer, point), ()))

    def choices(self, layer, point):
        """The owners, with the other net that metal beside an undecided MOS can still take."""
        key = self._cluster(layer, point)
        return frozenset((*self._owners.get(key, ()), *self._open.get(key, ())[1:]))

    def follows(self, previous, layer, point, old=None):
        """Does this retained metal have another net only because a MOS on it is now the other way round?"""
        old = old or point
        now, was = self.probe(layer, point), previous.probe(layer, old)
        return bool(now) and now <= previous.claims(layer, old) or bool(was) and was <= self.choices(layer, point)

    def claims(self, layer, point):
        """The owners, and the nets that they would be if each MOS here were the other way round."""
        key = self._cluster(layer, point)
        if "claims" not in self._cache:
            found = self._cache["claims"] = defaultdict(set)
            for a, cluster in zip(self.anchors, self._keys):
                if a.other:
                    found[cluster].add(a.other)
        return self._owners.get(key, set()) | self._cache["claims"].get(key, set())

    def off_devices(self, layer, region):
        """No part of this conductor can be a pad, a gate or a terminal of a device to protect.

        With a schematic, only its own devices and cells that are not bound are
        protected. A device drawn by hand beside them is wired like plain metal.
        Without one, any device may be an imported one.
        """
        masks = self.process.terminal_masks.get(layer)
        drawn = self.process.device_masks if self.bodies is not None else ()
        if masks is None:
            # Diffusion, a tap or a well. The shared substrate has every NMOS in it.
            if not drawn or layer in self.tech.globals:
                return False
            # A new device may sit in the well of another one without touching its terminals.
            masks = drawn if layer == "WN" else [k for k in drawn if k != "WN"]
        windows = _windows(region)
        return all((self.bodies.protected(k) if k in drawn else _near(self._raw[k], windows))
                   .interacting(region).is_empty() for k in masks)

    def off_device(self, cluster):
        """The same for a whole extracted component, on all layers."""
        key = ("off_device", cluster)
        if key not in self._cache:
            net = self._circuit.net_by_cluster_id(cluster)
            if "device_layers" not in self._cache:
                # On imported layouts any diffusion or well rules out loose
                # metal immediately. Look there before tracing cut enclosures.
                layers = [k for k, r in self._conductors.items() if not r.is_empty()]
                if self.bodies is None:
                    layers.sort(key=self.process.terminal_masks.__contains__)
                self._cache["device_layers"] = layers
            shapes = ((k, self._ext.shapes_of_net(net, self._conductors[k], True))
                      for k in self._cache["device_layers"])
            self._cache[key] = all(r.is_empty() or self.off_devices(k, r) for k, r in shapes)
        return self._cache[key]

    def loose(self, layer, point):
        """Plain metal without a net. It may take the net of whatever joins it."""
        cluster = self._cluster(layer, point)
        return cluster is not None and not self._owners.get(cluster) and self.off_device(cluster)

    def _stands_alone(self, previous, layer, point):
        """Is this a new device beside the schematic, or a new tap, that touches nothing older?"""
        cluster = self._cluster(layer, point)
        if self.bodies is None or cluster is None:  # The rounded corner of a slanted shape can be beside its metal.
            return False
        net = self._circuit.net_by_cluster_id(cluster)
        shapes = ((k, self._ext.shapes_of_net(net, r, True)) for k, r in self._conductors.items())
        return all(r.is_empty() or next(previous._touches(k, r), None) is None for k, r in shapes)

    def has_conductor(self, layer, point):
        return self._cluster(layer, point) is not None

    def region(self, net, layer):
        """All metal claimed by net, including shorts. Empty net means unbound."""
        key = (net, layer)
        if key not in self._cache:
            result = pya.Region()
            if net:
                for cluster in self._groups.get(net, {}):
                    n = self._circuit.net_by_cluster_id(cluster)
                    result += self._ext.shapes_of_net(n, self._conductors[layer], True)
            else:
                for p in self._conductors[layer].each_merged():
                    if not self.probe(layer, p.point_hull(0)):
                        result.insert(p)
            self._cache[key] = result
        return self._cache[key].dup()

    def flightlines(self, net=None, joined=(), drawn=None):
        """(net, start, end) of every missing connection, see air_lines."""
        return [(name, p, q) for name, p, q, _ in self.flights(net, joined, drawn)]

    def flights(self, net=None, joined=(), drawn=None):
        """The same with the shape to draw."""
        found = []
        for name in self._groups if net is None else (net,):
            key = "flightlines", name, frozenset(joined), drawn
            if key not in self._cache:
                self._cache[key] = air_lines.drawing(self, name, self._groups.get(name, {}), joined, drawn)
            found += [(name, *item) for item in self._cache[key]]
        return found

    def report(self, drc=False):
        if self.tied:
            return self.whole.report(drc)
        cache_key = ("report", drc)
        if cache_key in self._cache:
            return self._cache[cache_key].copy()
        issues = []
        for a in self.unknown_labels:
            # A conflicting label still identifies a short at this point,
            # even though it cannot grant ownership to unassigned metal.
            owners = self.probe(a.layer, a.point) - {a.net}
            names = tuple(sorted(owners | {a.net}))
            reason = f"{a.layer} label {a.net} is not a schematic net. Use a schematic name or an annotation layer"
            if owners:
                reason = "Short: " + ", ".join(names) + ". " + reason
            elif self.allowed_labels and a.net in self.allowed_labels:
                reason = f"{a.layer} label {a.net} and the port label differ in case. Write both the same way"
            issues.append(Violation("SHORT" if owners else "UNKNOWN", reason,
                                    a.layer, pya.Box(a.point, a.point), names))
        untied = defaultdict(list)
        for a in self._missing:
            if a.layer in self.process.body_layers:
                untied[a.net].append(a)  # No well or tap yet. That is a connection to draw.
                continue
            issues.append(Violation("MISSING", f"{a.label or a.net} has no {a.layer}",
                                    a.layer, pya.Box(a.point, a.point), (a.net,)))
        for key, owners in self._owners.items():
            if key in self._shorts:
                issues.append(self._shorts[key])
            elif len(owners) > 1:
                names = tuple(sorted(owners))
                box = pya.Box()
                for name in names:
                    for a in self._groups[name][key]:
                        box += a.point
                # Keep the actual report object for each extracted component.
                # Even the names, layer and terminal extent can all coincide.
                fault = Violation("SHORT", "Short: " + ", ".join(names),
                                  self._groups[names[0]][key][0].layer, box, names)
                self._shorts[key] = fault
                issues.append(fault)
        completion = list(self.process.completion(self)) if drc else []
        for name in dict.fromkeys((*self._groups, *untied)):
            groups, bodies = self._groups.get(name, {}), untied.get(name, [])
            if len(groups) > 1 or bodies:
                box = pya.Box()
                for group in (*groups.values(), *([a] for a in bodies)):
                    box += group[0].point
                first = next(iter(groups.values()))[0] if groups else bodies[0]
                text = f"{name}: {len(groups) + len(bodies)} components"
                if bodies:
                    text += " · no " + ", ".join(f"{self.process.body_layers[k]} for " + ", ".join(
                        a.label for a in bodies if a.layer == k) for k in dict.fromkeys(a.layer for a in bodies))
                if drc and name in self.process.pending:
                    text += " · " + self.process.pending[name]
                issues.append(Violation("OPEN", text, first.layer, box, (name,)))
        if drc:
            issues.extend(self._dimensions())
            issues.extend(completion)
            if self.process.shapes and self._shape_issues:
                issues.extend(_detached(_excess(self._shape_issues, issues)))
        self._cache[cache_key] = issues.copy()
        return issues

    def take_checks(self, previous):
        """Take over the checks of the extraction before. They only count for exactly the same masks."""
        if previous is self or previous.tech is not self.tech or ("report", True) in self._cache:
            return
        self.process.reuse_checks(previous.process)
        if (previous._measured is not None and self.dbu == previous.dbu
                and self.process.texts == previous.process.texts
                and all(_same_polygons(self.layers[k], old) for k, old in previous.layers.items())):
            self._measured = previous._measured

    def _dimensions(self):
        """The rules that only read the masks and the texts. Nothing changes these after the extraction."""
        if self._measured is None:
            found = [*self.process.drc(self.layers, self.rules), *self.process.device_drc()]
            self._measured = _detached(found)
            return found
        return _detached(self._measured)

    @cached_property
    def _shape_issues(self):
        # Never carried over by take_checks: a new partition can leave every
        # merged mask unchanged, even when the deck finds new edges.
        return _detached(self.process.shape_drc())

    def _compare_shapes(self, previous, existing):
        """Only the increase within each check counts. Show a shared marker once."""
        drawn, old = Counter(self._shape_issues), Counter(previous._shape_issues)
        if not drawn and not old:
            return

        def merged(state):
            return Counter(v for v in state.whole._measured if v in drawn or v in old)

        # Subtract before combining. An old merged marker cannot pay for a
        # new drawn one, or vice versa. The report contains the larger count.
        now = merged(self)
        for v, added in ((drawn - old) | (now - merged(previous))).items():
            existing[v] = max(drawn[v], now[v]) - added

    def same_inputs(self, previous, *, ignore_anchor_order=False):
        # Reassigning properties may change the native iterator order. That
        # also renumbers the unlinked child occurrences in local net names.
        # The anchors that share a net still identify each occurrence.
        anchors_match = self.given == previous.given
        if ignore_anchor_order and not anchors_match:
            anchors_match = _nets(self.given) == _nets(previous.given)
        return (anchors_match and self.process.texts == previous.process.texts
                and self.process.shapes == previous.process.shapes
                and self.unknown_labels == previous.unknown_labels
                and self.witnesses == previous.witnesses
                and all(_same_area(self.layers[k], old) for k, old in previous.layers.items()))

    def new_issues(self, previous, drc, *, all_blocking=False, undo=False):
        """Compare complete reports, allowing pending wires but no lost discharge.

        Undo of a legal route returns its gates to the pending state they were
        in, and may restore a stale label. A complete net without a discharge
        path and a short are still reported.
        """
        # Coincident labels can produce identical violations. Each old
        # occurrence excuses only one match. Keep the actual current objects
        # and report order for short localization and the first UI diagnostic.
        # Where edits may leave a short, its marker grows with every shape added
        # to either net. The nets that it joins tell whether it is a new one.
        def key(state, v):
            if v.rule in state.process.completion_rules:
                site = state.process.completion_identity(v)
                if site:
                    return v.rule, v.layer, site
            return ("SHORT", v.nets) if self.tolerates_shorts and v.rule == "SHORT" else v

        existing = Counter(key(previous, v) for v in previous.report(drc))
        if drc:
            self.take_checks(previous)
        issues = []
        report = self.report(drc)
        if drc and self.process.shapes:
            self._compare_shapes(previous, existing)
        for v in report:
            identity = key(self, v)
            if undo and v.rule in self.process.completion_rules and identity is v and not existing[v]:
                # Undoing a wire extension changes the marker's whole outline.
                # Charge the corresponding old marker once, just like an exact match.
                added, removed = self._mask_changes(previous)
                if not added and removed == {v.layer}:
                    identity = self.process.extended_completion(v, self, previous) or v
            if all_blocking and v.blocking:
                issues.append(v)
            elif existing[identity]:
                existing[identity] -= 1
            elif v.rule != "OPEN" and not (undo and v.rule == "UNKNOWN"):
                issues.append(v)
        if drc and not undo:
            issues.extend(self.process.lost_connections(previous.process))
        return issues

    def lasting(self, issues, previous, *, undo=False):
        """Only what no other shape can still complete. The rest stays in the list."""
        fixed, result = None, []
        for v in issues:
            if v.blocking or not self._awaits(v, previous, undo):
                result.append(v)
            elif previous is not None and self.process.shapes and v.edges and v in self._shape_issues:
                # The edit can also change unrelated masks. An edge that
                # appears even with the old coverage is not a missing part.
                if fixed is None:
                    fixed = Counter(self.process.repartitioned_drc(previous.process)) - Counter(previous._shape_issues)
                if fixed[v]:
                    result.append(v)
                    fixed[v] -= 1
        return result

    def _mask_changes(self, previous):
        if not hasattr(self, "_grown") or self._grown[0]() is not previous:
            added, removed = set(), set()
            for k, region in self.layers.items():
                old = previous.layers[k]
                if not _same_polygons(region, old):
                    if not (region - old).is_empty():
                        added.add(k)
                    if not (old - region).is_empty():
                        removed.add(k)
            self._grown = weakref.ref(previous), (added, removed)
        return self._grown[1]

    def _awaits(self, fault, previous, undo):
        """Another shape can still complete this. Undo may return to such a state."""
        site = fault.rule in self.process.completion_rules and self.process.completion_identity(fault)
        if undo and not site:
            return self.process.awaits(fault, {None}, set()) or self._unfinished(fault)
        added, removed = self._mask_changes(previous)
        if site:
            # A rigid move already matched its own earlier marker. Another
            # device losing its contact must not borrow that one's allowance.
            if undo:
                return not added and self.process.completion_step(fault, previous, undo=True)
            return (not removed and self.process.awaits(fault, added, removed)
                    and self.process.completion_step(fault, previous, undo=False))
        if removed:
            # Moving an unfinished shape leaves as much unfinished as before.
            rest = [sum(v.rule == fault.rule for v in state.report(True)) for state in (previous, self)]
            if rest[1] <= rest[0]:
                removed = set()
        if not removed and self._unfinished(fault):
            return True
        return bool(added) and self.process.awaits(fault, added, removed)

    def _unfinished(self, fault):
        """Poly without a net may wait for its contact and wire, even with a landing."""
        if fault.rule not in self.process.completion_rules or fault.layer not in self.tech.routing or not fault.residual:
            return False
        # The box shows only a part of a bent outline. The residual has its exact edges.
        x, y, *_ = fault.residual[0]
        return self.loose(fault.layer, pya.Point(x, y))

    def violations_since(self, previous, drc=True, allow_device_moves=False):
        """Validate a stock editor transaction against its last good snapshot.

        New opens are allowed while routing. The caller may opt in to changes
        on transistor layers only after independently validating placement
        changes and confirming device definitions and terminal bindings.
        """
        if self.tech != previous.tech or self.dbu != previous.dbu:
            return [Violation("UNSUPPORTED", "Layout process or DBU changed", "", pya.Box())]
        issues = [v._replace(rule="INVALID") if v.rule == "MISSING" else v
                  for v in self.lasting(self.new_issues(previous, drc), previous)]
        # Compare root labels with multiplicity. Imported legacy names must
        # not freeze unrelated edits or authorize another copy on new metal.
        if self.process.texts != previous.process.texts:
            for layer, x, y, name in Counter(self.process.texts) - Counter(previous.process.texts):
                if not name.strip():
                    return [Violation("INVALID", "Enter a nonblank electrical label",
                                      layer, pya.Box(x, y, x, y))]
                if self.allowed_labels is not None and name.casefold() not in {n.casefold() for n in self.allowed_labels}:
                    issues.append(Violation("INVALID", f"{name} is not a schematic net · use Update or select a known net",
                                            layer, pya.Box(x, y, x, y), (name,)))
        if allow_device_moves:
            mismatch = self._placement_error(previous)
            if mismatch:
                issues.insert(0, mismatch)
        for k in self.layers:
            if k in self.rules or (allow_device_moves and k in self.tech.movable):
                continue
            if _same_polygons(self.layers[k], previous.layers[k]):
                continue
            diff = self.layers[k] ^ previous.layers[k]
            if not diff.is_empty():
                fault = self.process.mask_change(k, previous.process, diff)
                if fault is not None:
                    # Explain the scope change before any resulting DRC.
                    issues.insert(0 if k in self.process.scope_masks else len(issues), fault)
        # Explain the cause before the DRC of the changed device. A short
        # still comes first. Moved devices are compared above.
        first = next((i for i, v in enumerate(issues) if not v.blocking), len(issues))
        moved = self.tech.movable | self.tech.internal | self.rules.keys() if allow_device_moves else ()
        issues[first:first] = device_edit.since(
            previous, self, [k for k in self.process.device_layers
                             if k not in moved and not _same_polygons(self.layers[k], previous.layers[k])])
        # A label explicitly placed on an unassigned component authorizes it.
        # Moving an existing bound terminal onto it must not grant permission.
        bound, adopted = set(), {}
        # Compare them as the schematic has them. A MOS that is now connected the other way round is the same one.
        before, after = set(previous.given), set(self.given)
        # Keep the anchor order. A set of names has another order in each process.
        new_anchors = self._beyond(before)
        if any(v.rule == "SHORT" for v in issues):
            self._localize_shorts(previous, issues, new_anchors)
        lost_anchors = previous._beyond(after)
        affected = {a.net for a in lost_anchors}
        extra = Counter((frozenset((a.net, a.other)), a.label) for a in new_anchors)
        extra.subtract((frozenset((a.net, a.other)), a.label) for a in lost_anchors)
        for a in new_anchors:
            cluster = previous._cluster(a.layer, a.point)
            if cluster is None or previous._owners.get(cluster):
                continue
            # A tagged polygon can be pasted wholly inside old metal. The
            # merged geometry then has no added area to check below.
            if a.label != "wire" and extra[frozenset((a.net, a.other)), a.label] > 0:
                bound.add((a.net, cluster))
            else:
                adopted[a.net, cluster] = a
        for key, a in adopted.items():
            if key not in bound and not previous.off_device(key[1]):
                issues.append(Violation("UNKNOWN", f"Label unassigned {a.layer} before connecting {a.net}",
                                        a.layer, pya.Box(a.point, a.point), (a.net,)))
        # Removing a conductor, moving a complete device, or splitting a net
        # at two bound ends is legitimate. Removing the only label while
        # retaining the conductor at that terminal would silently unbind it.
        for a in lost_anchors:
            if (previous.probe(a.layer, a.point) and self.has_conductor(a.layer, a.point)
                    and not self.probe(a.layer, a.point)):
                issues.append(Violation("UNKNOWN", f"Retained metal lost its {a.net} assignment. "
                                        "Rebind it or delete the conductor with its label",
                                        a.layer, pya.Box(a.point, a.point), (a.net,)))
        for layer in self.rules:
            # Only the two geometric differences are empty. Anchor loss
            # above and retained-wire ownership below remain independent.
            if _same_polygons(self.layers[layer], previous.layers[layer]):
                continue
            added = self.layers[layer] - previous.layers[layer]
            removed = previous.layers[layer] - self.layers[layer]
            if not removed.is_empty():
                for _, _, owners in previous._touches(layer, removed):
                    affected.update(owners)
                # Only components adjacent to the removed path or cut can
                # have lost an indirect binding. Both explicitly bound ends
                # of a partially routed net may remain open.
                for k, poly, owners in self._touches(layer, removed):
                    if len(owners) > 1 or k not in self.tech.routing:
                        continue
                    retained = pya.Region(poly) & _near(previous._index[k], [poly.bbox()])
                    for part in retained.each_merged():
                        old = previous.probe(k, part.point_hull(0))
                        if not old or old & owners or self.follows(previous, k, part.point_hull(0)):
                            continue
                        # Moving a via from one rail to another can silently
                        # switch the entire untagged strap to a different net.
                        if any(a.layer == k and a.net in owners and poly.inside(a.point)
                               for a in new_anchors):
                            continue
                        if allow_device_moves and self._moved_only(previous, k, part):
                            continue
                        names = tuple(sorted(old | owners))
                        msg = f"Retained {k} lost its {', '.join(sorted(old))} assignment"
                        if owners:
                            msg += f" to {next(iter(owners))}"
                        issues.append(Violation("UNKNOWN", msg + ". Label or remove the stub",
                                                k, part.bbox(), names))
                        break
            for poly in added.each():
                owners = self.probe(layer, poly.point_hull(0))
                if not owners and not (allow_device_moves and layer in self.tech.internal):
                    if (self.loose(layer, poly.point_hull(0))
                            or self._stands_alone(previous, layer, poly.point_hull(0))):
                        continue
                    issues.append(Violation("UNKNOWN", f"Unassigned {layer} addition",
                                            layer, poly.bbox()))
                    continue
                if len(owners) != 1:
                    continue
                net, = owners
                for k, other, old in previous._touches(layer, pya.Region(poly)):
                    if old:
                        continue
                    cluster = previous._cluster(k, other.point_hull(0))
                    if (net, cluster) in bound or previous.off_device(cluster):
                        continue
                    # A simultaneous move can remove the former obstacle.
                    retained = pya.Region(other) & self._conductors[k]
                    if not retained.interacting(pya.Region(poly)).is_empty():
                        site = self._contact_box(pya.Region(poly), retained)
                        issues.append(Violation("UNKNOWN", f"Contact with unassigned {k}",
                                                k, site or poly.bbox(), (net,)))
        if affected and not any(v.blocking for v in issues):
            issues.extend(self._wires.transfers(self, previous, affected))
        if (issues and issues[0].rule == "UNKNOWN" and lost_anchors and not new_anchors
                and not allow_device_moves):
            short = self._merged_wire_short(previous, lost_anchors)
            if short:
                issues.insert(0, short)
        # The first one is the reason of a refusal. New metal on a device off the grid only repeats that.
        issues.sort(key=lambda v: v.rule == self.process.grid_rule)
        return issues

    def _beyond(self, known):
        """The anchors that are not in this set, with the nets that they have now."""
        return list(dict.fromkeys(a for given, a in zip(self.given, self.anchors) if given not in known))

    def _merged_wire_short(self, previous, lost):
        """Explain an existing veto when Boolean union discarded conflicting tags."""
        layer = next(iter(lost)).layer
        if layer not in self.tech.routing or any(a.layer != layer or a.label != "wire" for a in lost):
            return
        old, now = previous._conductors[layer], self._conductors[layer]
        if not (old - now).is_empty():
            return  # A cut or a moved wire can invalidate the old attribution.
        contacts, dropped = defaultdict(dict), set()
        for poly in (now - old).each_merged():
            key = self._cluster(layer, poly.point_hull(0))
            if key is None:
                continue
            added = pya.Region(poly)
            for k, neighbor, owners in previous._touches(layer, added):
                if k != layer or len(owners) != 1:
                    continue
                net, = owners
                origin = previous._cluster(layer, neighbor.point_hull(0))
                # Require a real terminal on the touched polygon, still in
                # this component. One side may have kept a text label.
                terminals = previous._groups.get(net, {}).get(origin, ())
                anchors = {a for a in terminals if a.layer == layer and neighbor.inside(a.point)
                           and self._cluster(layer, a.point) == key}
                if not anchors:
                    continue
                site = self._contact_box(added, pya.Region(neighbor))
                if site is not None:
                    contacts[key][net] = site
                    if not anchors.isdisjoint(lost):
                        dropped.add(key)
        for key, sites in contacts.items():
            if key in dropped and len(sites) > 1 and self._owners.get(key, set()) <= sites.keys():
                names = tuple(sorted(sites))
                return Violation("SHORT", "Short: " + ", ".join(names), layer, sites[names[-1]], names)

    @staticmethod
    def _contact_box(added, retained):
        # Same-layer additions have the old metal subtracted. Their shared
        # edge or corner can be recovered by a one-DBU expansion.
        hits = added & retained
        if hits.is_empty():
            hits = added & retained.sized(1)
        for part in hits.each_merged():
            box = part.bbox()
            if part.inside(box.center()):
                return box
            # The bbox center can be in a hole or outside a concave contact.
            point = part.point_hull(0)
            return pya.Box(point, point).enlarged(1)

    def _short_indices(self, issues):
        """Map extracted clusters to their original, still unlocalized reports."""
        indices = {id(v): i for i, v in enumerate(issues) if v.rule == "SHORT"}
        return {key: indices[id(v)] for key, v in self._shorts.items() if id(v) in indices}

    def short_wire_points(self, issues):
        """Tagged wire anchors by issue and routing layer in each shorted cluster."""
        result = {}
        for key, i in self._short_indices(issues).items():
            # _extract has already followed the technology's connections.
            # The first terminal's layer need not contain the actual join.
            points = defaultdict(set)
            for name in issues[i].nets:
                for anchor in self._groups[name][key]:
                    if anchor.label == "wire":
                        points[anchor.layer].add(anchor.point)
            result[i] = {k: points[k] for k in self.tech.routing if k in points}
        return result

    def _localize_shorts(self, previous, issues, new_anchors):
        """Locate new physical joins only on rejection. Leave cached reports intact."""
        pending = self._short_indices(issues)
        best, changed = {}, defaultdict(set)

        def mark(key, rank, layer, box):
            if key not in best or rank < best[key]:
                best[key] = rank
                i = pending[key]
                issues[i] = issues[i]._replace(layer=layer, box=box)

        for a in new_anchors:
            key = self._cluster(a.layer, a.point)
            if key not in pending:
                continue
            changed[key].add(a.net)
            old = previous.probe(a.layer, a.point)
            # A pasted shape or label wholly inside a different conductor
            # can create a short without adding any new flattened area.
            if old and a.net not in old:
                mark(key, 1, a.layer, pya.Box(a.point, a.point).enlarged(1))

        for layer, now in self._conductors.items():
            for poly in (now - previous._conductors[layer]).each_merged():
                key = self._cluster(layer, poly.point_hull(0))
                if key not in pending:
                    continue
                added = pya.Region(poly)
                contacts = []
                adjacent = set()
                for other, neighbor, owners in previous._touches(layer, added):
                    if not owners or not owners & self._owners[key]:
                        continue
                    # A moved obstacle's former position is not a contact.
                    retained = pya.Region(neighbor) & self._conductors[other]
                    site = self._contact_box(added, retained)
                    if site is not None:
                        contacts.append((owners, site))
                        adjacent.update(owners)
                # Prefer joins between two known nets over unrelated cuts in
                # the same edit. Pick the far end of a tagged extension.
                for owners, site in contacts:
                    if len(adjacent) > 1 and layer in self.rules and layer not in self.tech.routing:
                        rank = 0
                    else:
                        rank = 2 if len(adjacent) > 1 else 4
                        rank += int(not changed[key].isdisjoint(owners))
                    display = layer if layer in self.layers else issues[pending[key]].layer
                    mark(key, rank, display, site)

    def landing(self, kind, point):
        if kind not in self.tech.landings:
            raise ValueError(f"{kind} unavailable in {self.tech.name}")
        return {k: _square(point, self._u(s)) for k, s in self.tech.landings[kind]}

    def via(self, point, layer=None):
        return self.landing(self.tech.via_name(layer), point)

    def contact(self, point):
        return self.landing("Contact", point)

    def _touches(self, layer, region):
        """Look up whole connected-component owners for local polygon hits."""
        windows = _windows(region)
        for k in self._neighbors[layer]:
            hits = _near(self._index[k], windows).interacting(region)
            for p in hits.each():
                yield k, p, self.probe(k, p.point_hull(0))

    def _drc_context(self, additions, unions=None):
        """Collect the geometry whose rules can change when the route is merged."""
        if not additions.keys() <= self.rules.keys():
            # Device masks can reclassify geometry outside a routing halo.
            return self.process.device_context(lambda k, boxes: _near(self._raw[k], boxes), additions)
        halo = self._u(self.tech.halo_um)
        corridors = {k: _windows(v, halo) for k, v in additions.items()}
        windows = [b for boxes in corridors.values() for b in boxes]
        before = {}
        for k in self.layers:
            if k in self._masks:
                continue
            search = windows
            if k in additions and k in self.tech.wide:
                # Widening one edge can change the required clearance on the
                # opposite edge. Extend only the affected metal's search.
                width, space = self.tech.wide[k]
                search = _windows(additions[k], max(halo, self._u(width + space)))
                search.extend(b for other, boxes in corridors.items() if other != k for b in boxes)
            before[k] = _near(self._raw[k], search, unions)
        extra = list(self.process.extra_drc_windows(before, additions, self._raw))
        if extra:
            # Also include distant cuts and masks on the same device. Keep
            # wide-metal searches and use the same context for both states.
            windows.extend(extra)
            for k in before:
                before[k] = (before[k] + _near(self._raw[k], extra, unions)).merged()
        if self._masks:
            # Maximum width is evaluated on the whole joined polygon. A pad
            # opening or capacitor mask can exempt metal far from this edge.
            for k in self.tech.labels.keys() & additions.keys():
                touched = before[k].interacting(additions[k])
                if not touched.is_empty():
                    windows.extend(_windows(touched))
            for k in self._masks:
                before[k] = _near(self._raw[k], windows, unions)
        # Resolve dependencies of newly found neighbors once. Do not
        # recursively expand through every device on a long connected net.
        for layer, boxes in self.process.classification_windows(before, additions).items():
            before[layer] = (before[layer] + _near(self._raw[layer], boxes, unions)).merged()
        return before

    def check(self, net, additions, drc=True, *, provisional=False, drawing=False):
        """Every proposed conductor belongs to net, even a detached stub.

        Test all points of contact, including via landings and components that
        extend beyond the preview box. No speculative extraction is needed
        for net ownership because every new island has the same explicit
        owner. Only route search may defer end-of-route conditions.
        A route never forms a device and never claims unconnected metal. A
        drawing by hand may do both, except on a device of the schematic.
        """
        state = self._meeting(net, additions)
        if state is not self:
            return state.check(state.name or net, additions, drc, provisional=provisional, drawing=drawing)
        issues, invalid = self.contact_faults(net, additions, drawing=drawing)
        if drc and not invalid:
            issues.extend(self.local_drc(additions))
            if not provisional:
                issues.extend(self.process.completion(self, additions))
        return issues

    def _meeting(self, net, additions):
        """What this drawing sees at its end. Each contact can be fine alone, but not both ends of one MOS."""
        if not self.tied or net != self.name:
            return self
        return self.whole.joined_by({k: r for k, r in additions.items() if k in self._neighbors})

    def contact_faults(self, net, additions, *, drawing=False):
        """The part of check() before the dimensions, and whether the drawing is invalid as such."""
        if not net:
            return [Violation("UNKNOWN", "Choose a net before routing", "", pya.Box())], True
        state = self._meeting(net, additions)
        if state is not self:
            return state.contact_faults(state.name or net, additions, drawing=drawing)
        issues = []
        box = pya.Box()
        for layer, region in additions.items():
            if layer not in self.rules:
                return [Violation("UNSUPPORTED", f"Cannot route {layer}", layer, region.bbox())], True
            if region.is_empty() or region.area() == 0:
                return [Violation("EMPTY", "Empty route", layer, region.bbox())], True
            if not region.strange_polygon_check().is_empty():
                return [Violation("INVALID", "Self-intersecting polygon", layer, region.bbox())], True
            box += region.bbox()
            issues.extend(device_edit.adding(self, layer, region) if drawing else
                          self.process.routing_errors(layer, region, self.layers[layer]))
            for k, p, owners in self._touches(layer, region):
                if owners == {net} or self.tolerates_shorts and net in owners:
                    continue
                # Include abutting edges. A bbox intersection alone can put
                # the marker far from the contact on non-convex shapes.
                hit = self._contact_box(region, pya.Region(p)) or (p.bbox() & region.bbox())
                if not owners:
                    if not (drawing and self.loose(k, p.point_hull(0))):
                        issues.append(Violation("UNKNOWN", f"Unassigned {k} conductor", layer, hit))
                elif owners != {net}:
                    nets = tuple(sorted(owners | {net}))
                    issues.append(Violation("SHORT", "Short: " + ", ".join(nets), layer, hit, nets))
            for a in self._missing:
                if a.layer == layer and net not in (a.net, a.other) and any(p.inside(a.point) for p in region.each()):
                    issues.append(Violation("SHORT", f"{net} overlaps {a.net} anchor", layer,
                                            pya.Box(a.point, a.point), (net, a.net)))
        if box.empty():
            return [Violation("EMPTY", "Empty route", "", box)], True
        return issues, False

    def local_drc(self, additions):
        """New dimensions on whole nearby polygons, independent of net assignment."""
        return list(self.new_faults(additions))

    @contextmanager
    def alternatives(self, layer):
        """A search on either side of a crossing often goes back to the previous neighbourhood."""
        base = self.whole
        outer, base._alternate = base._alternate, {frozenset((layer,)): None}
        try:
            yield
        finally:
            base._alternate = outer

    def _surroundings(self, names, around):
        """Only the original polygons and the rules independent of the drawing can be reused."""
        kept = self._standing.get(names)
        if kept is None:
            return [around, {}, None]
        if kept[0] == around:
            return kept
        alternate = self.whole._alternate
        if alternate is not None and names in alternate:
            earlier, alternate[names] = alternate[names], kept
            if earlier is not None and earlier[0] == around:
                return earlier
        # A new neighbour need only retire parts that could have read
        # it. Never take the old combined report into another context.
        old, known, _ = kept
        changed = {k for k in old.keys() | around.keys() if old.get(k) != around.get(k)}
        same = {part: (seen, found) for part, (seen, found) in known.items()
                if found is not None and seen.isdisjoint(changed)}
        return [around, same, None]

    def new_faults(self, additions, unions=None):
        """local_drc() one by one, for a caller that needs only the first."""
        before = self._drc_context(additions, unions)
        after = {**before, **{k: (before[k] + v).merged() for k, v in additions.items()}}
        device = not additions.keys() <= self.rules.keys()

        def report(r):
            yield from self.process.drc(r, additions)
            if device:
                yield from self.process.device_drc(r)

        # While a drawing grows, its surroundings are mostly the same as at the last motion.
        names, around = frozenset(additions), {k: list(r.each()) for k, r in before.items()}
        kept = self._standing[names] = self._surroundings(names, around)
        emitted = [] if self.process.shapes and not names.isdisjoint(self.process.shape_layers) else None
        for fault in report(Reads(after, kept[1], names)):
            if kept[2] is None:  # Only now it matters what was wrong before.
                kept[2] = frozenset(report(Reads(before, kept[1], names)))
            if fault not in kept[2]:
                if emitted is not None:
                    emitted.append(fault)
                yield fault
        if emitted is not None:
            new = _excess(self.process.shape_drc(additions), self._shape_issues)
            yield from _excess(new, emitted)

    def near(self, layers, region):
        """Whole polygons beside this drawing."""
        boxes = _windows(region)
        return {k: _near(self._raw[k], boxes) for k in layers}

    def device_shorts(self, layer, region):
        """Nets that a drawing on a device layer would join, e.g. two wells."""
        if layer not in self.process.device_masks:
            return []
        near = self.near(self.process.device_masks, region)
        # What a diffusion is depends on gates and contacts anywhere on it.
        whole = pya.Region()
        for part in near.values():
            whole += part
        near = self.near((*self.process.device_masks, *self.process.role_contacts), whole + region)
        near[layer] = (near[layer] + region).merged()
        issues = []
        for role, area in self.process.roles(near).items():
            for poly in area.interacting(region).each_merged():
                piece, places = pya.Region(poly), []
                for k in self._neighbors[role]:
                    places += [(k, p.point_hull(0)) for p in _near(self._index[k], [poly.bbox()]).interacting(piece).each()]
                if role in self.tech.globals and not self._conductors[role].is_empty():
                    places.append((role, next(self._conductors[role].each()).point_hull(0)))
                state = self.joined(self._cluster(*place) for place in places) if self.whole._open else self
                known = [state.probe(*place) for place in places]
                owners = set().union(*known)
                if len(owners) > 1 and owners not in known:
                    nets = tuple(sorted(owners))
                    hit = self._contact_box(region, piece) or poly.bbox()
                    issues.append(Violation("SHORT", "Short: " + ", ".join(nets), layer, hit, nets))
        return issues

    def clearance(self, layer, wide):
        if wide and layer in self.tech.wide:
            return self._u(self.tech.wide[layer][1])
        return self.rules[layer].space

    def is_wide(self, layer, width):
        # As in ProcessRules.wide_region, the erosion must leave positive area.
        return layer in self.tech.wide and width > self._u(self.tech.wide[layer][0])

    def _keepout(self, net, layer, box, margin, wide=False):
        obstacles = pya.Region()
        space = self.clearance(layer, wide)
        search = box.enlarged(max(space, self.clearance(layer, True)) + margin)
        for k in self._neighbors[layer]:
            for shape in self._index[k].each_touching(search):
                p = shape.polygon
                if self.probe(k, p.point_hull(0)) == {net}:
                    continue
                reg = pya.Region(p)
                obstacles += reg.sized(space + margin)
                if layer == k and k in self.tech.wide and not wide:
                    obstacles += self.process.wide_region(k, reg).sized(self.clearance(k, True) + margin)
        for zone in self.process.mask_keepouts(layer, box, margin, self._index[layer]):
            obstacles += zone
        return obstacles.merged()

    def route_obstacles(self, net, layer, window, width, walk=False):
        """Centerline exclusions shared by snap, clearance guides and detours."""
        half = width // 2
        # Leave one DBU in the walk graph to keep exact-clearance channels
        # open. The router checks the whole polygon before returning it.
        avoid = self._keepout(net, layer, window, half - int(walk), self.is_wide(layer, width))
        # The process clips its inputs before expanding them. Include obstacles
        # just outside a small snap window whose clearance reaches into it.
        search = window.enlarged(half + self._u(self.tech.halo_um))
        avoid += self.process.extra_obstacles(layer, search, half)
        for a in self._missing:
            if a.layer == layer and net not in (a.net, a.other) and search.contains(a.point):
                avoid.insert(pya.Box(a.point, a.point).enlarged(half + 1))
        return avoid.merged()

    def snap(self, net, layer, point, tolerance, margin=0):
        """Nearest edge of the forbidden region, including path half width."""
        if tolerance <= 0:
            return point
        window = pya.Box(point, point).enlarged(tolerance)
        avoid = self.route_obstacles(net, layer, window, 2 * margin)

        def neighbors(value, offset):
            lower = int((value - offset) // self.grid) * self.grid + offset
            return (lower,) if lower == value else (lower, lower + self.grid)

        best, chosen = tolerance**2 + 1, point
        for edge in avoid.edges().each():
            if edge.is_degenerate():
                continue
            dot = (point.x - edge.x1) * edge.dx() + (point.y - edge.y1) * edge.dy()
            t = min(1.0, max(0.0, dot / edge.sq_length()))
            # A route an odd number of grid steps wide needs a half-grid
            # center normal to the edge. Flush ends stay on the regular grid.
            xs = neighbors(edge.x1 + t * edge.dx(), margin if not edge.dx() else 0)
            ys = neighbors(edge.y1 + t * edge.dy(), margin if not edge.dy() else 0)
            for x in xs:
                for y in ys:
                    dist = (x - point.x)**2 + (y - point.y)**2
                    if dist >= best:
                        continue
                    candidate = pya.Point(x, y)
                    # Nearest-grid rounding can put a candidate inside the
                    # contour, including at the inner corner of a notch.
                    if not edge.contains(candidate) and any(p.inside(candidate) for p in avoid.each()):
                        continue
                    best, chosen = dist, candidate
        return chosen
