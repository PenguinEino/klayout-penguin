# SPDX-License-Identifier: GPL-3.0-or-later
"""Flight lines that follow the devices held by the native Move.

Extract once per gesture, with the held devices and shapes lifted out of the
layout. A motion then only transforms the lifted metal, finds what it lands on
and rebuilds the trees of its nets. Wires that follow the devices are lifted too
and extracted again in their new shape. The result is the tree that
Physical.flightlines gives after the drop, by the rule of air_lines.
"""
from collections import Counter, defaultdict
from math import sqrt

from . import air_lines, editor, ratsnest, schematic, stock_candidate, wire_follow, wording
from .physical import Physical, _near, _windows
from .terminal_swap import Swap, unit
from .tech import pya



def _side(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _cross(a, b, c, d):
    return (max(a[0], b[0]) > min(c[0], d[0]) and max(c[0], d[0]) > min(a[0], b[0])
            and max(a[1], b[1]) > min(c[1], d[1]) and max(c[1], d[1]) > min(a[1], b[1])
            and _side(a, b, c) * _side(a, b, d) < 0 and _side(c, d, a) * _side(c, d, b) < 0)


class Carried:
    """The held devices, their wires and the rest of the layout, extracted separately.

    With the rig of Keep connected, lines() also takes the plan for its pose.
    """
    def __init__(self, ed, moves, edits, rig=None):
        own, held, order = self._split(ed, moves, edits)
        self.nets = {net for a in held for net in (a.net, a.other) if net}
        layout = editor._trial_layout(ed.top)
        top = layout.cell(ed.top.cell_index())
        lifted = layout.create_cell("penguin-held")
        units = schematic._instances(top, ed.project)
        for uid in moves:
            lifted.insert(units[uid].cell_inst)
            units[uid].delete()
        for key, shape in stock_candidate._sources(ed.top, top, edits, edits).items():
            lifted.shapes(layout.layer(*ed.base.tech.layers[key[0]])).insert(shape.polygon)
            shape.delete()
        self.attached = rig.attached() if rig else {}
        self.layout, self.wired = layout, layout.create_cell("penguin-wires")
        own = self._lift(top, own)
        self.fixed = Physical(top, own, ed.base.tech)
        self.held = Physical(lifted, held, ed.base.tech)
        self.shapes = {}  # What to draw for the links between metal that stays.
        self.outlines = {}  # (side, cluster) -> (layer, polygon) of what a line may end on.
        # Every terminal, in the order of the schematic. What the held metal lands on can turn a MOS.
        self.pins = sorted(((order.get(a.label, 0), (side, key), a)
                            for side, state in (("fixed", self.fixed), ("held", self.held))
                            for a, key in zip(state.given, state._keys) if key is not None), key=lambda pin: pin[0])
        self.swaps = any(a.other for _, _, a in self.pins)
        self.turns = {}  # The contacts of a pose -> the pieces of each net.
        self.trees = {}  # (net, pieces that stay) -> what _standing has found.
        at_rest = self._nets(air_lines.Sets(), None)
        self.standing = {net: self._standing(net, at_rest[net]) for net in self.nets}
        self.apart = {}  # (pieces, changed ones) -> the same without these, for _apart.
        # Pieces without M1 and M2, and the device layers in the hand that change where a wire lands on them.
        self.bare = air_lines.Field(air_lines.parts_of(self.fixed, (
            (key, *item) for keys, plain, _, _ in self.standing.values()
            for key in keys if key not in plain for item in self._outline(*key))))
        self.shades = [s.polygon.bbox() for layer in {k for v in self.fixed.process.terminal_masks.values() for k in v}
                       for s in self.held._raw[layer].each()]
        self.metal = {key: list(self._metal(self.held, key)) for key in self.held._owners}
        # A global conductor such as the substrate joins without touching.
        self.shared = [("fixed", self.fixed._cluster(k, p.point_hull(0)))
                       for k in self.fixed.tech.globals for p in self.fixed._conductors[k].each()][:1]
        for layer in {layer for metal in self.metal.values() for layer, _ in metal}:
            # Index the components now, not while the pointer first crosses them.
            for k in self.fixed._neighbors[layer]:
                self.fixed._cluster(k, pya.Point())

    def _lift(self, top, own):
        """Take the attached wires out. Return the anchors that stay without them."""
        layers = editor.current(top).layers
        wires, gone = Counter(), {}
        for layer, items in self.attached.items():
            shapes = top.shapes(self.layout.layer(*layers[layer]))
            gone[layer] = pya.Region()
            for value, prop, net in items:
                polygon = wire_follow._polygon(value)
                next(s for s in shapes.each_touching(polygon.bbox()) if s.prop_id == prop
                     and wire_follow._geometry(s) and s.polygon == polygon).delete()
                gone[layer].insert(polygon)
                if net:
                    wires[layer, polygon.point_hull(0), net] += 1
        stay, self.labels = [], []
        for a in own:
            key = a.layer, a.point, a.net
            if a.label == "wire" and wires[key]:
                wires[key] -= 1
                continue
            spot = pya.Region(pya.Box(a.point, a.point).enlarged(1))
            # A label on nothing but a lifted wire belongs to that wire.
            if (a.label != "wire" and a.layer in gone and not gone[a.layer].interacting(spot).is_empty()
                    and not next(top.shapes(self.layout.layer(*layers[a.layer])).each_touching(spot.bbox()), None)
                    and a.label.startswith("label.")):
                self.labels.append(a)
            else:
                stay.append(a)
        return stay

    def _wires(self, plan):
        """The wires of this pose as one more extracted state, or None."""
        items = wire_follow.redrawn(self.attached, plan) if plan else self.attached
        if not items:
            return None
        self.wired.clear_shapes()
        anchors = list(self.labels)
        for layer, values in items.items():
            shapes = self.wired.shapes(self.layout.layer(*self.fixed.tech.layers[layer]))
            for value, _, net in values:
                polygon = wire_follow._polygon(value)
                shapes.insert(polygon)
                if net:
                    anchors.append(editor.Anchor(net, layer, polygon.point_hull(0), "wire"))
        return Physical(self.wired, anchors, self.fixed.tech)

    @staticmethod
    def _split(ed, moves, edits):
        """Tell the anchors that travel from those that stay."""
        units = schematic._instances(ed.top, ed.project)
        labels = {uid: label + "." for uid, _, label in schematic._devices(ed.project)}
        blocks = {schematic._uid(b["name"], "block"): b for b in ed.project.get("blocks", [])}
        labels.update((uid, b["name"] + "/") for uid, b in blocks.items())
        prefixes = tuple(labels[uid] for uid in moves)
        inner = Counter()
        for uid in moves:
            inst, block = units[uid], blocks.get(uid)
            if not (inst.cell.is_library_cell() or inst.cell.is_pcell_variant()):
                for a in editor._hierarchy_anchors(inst.cell, block and block["project"], {}):
                    if a.layer is not None:
                        inner[a.layer, inst.cplx_trans * a.point, a.label] += 1
        for layer, polygon, _, _ in edits:
            inner[layer, polygon.point_hull(0), "wire"] += 1
        # schematic.anchors come first, then labels and tagged wires.
        anchors = editor.anchors(ed.top, ed.project)
        pins = schematic.count_terminals(schematic.terminal_map(ed.project), anchors)
        own, held, order = [], [], {a.label: i for i, a in enumerate(anchors[:pins])}
        for i, a in enumerate(anchors):
            key = a.layer, a.point, a.label
            if i < pins:
                travels = a.label.startswith(prefixes)
            else:
                travels = inner[key] > 0
                inner[key] -= travels
            (held if travels else own).append(a)
        return own, held, order

    def _outline(self, side, key):
        if (side, key) not in self.outlines:
            self.outlines[side, key] = air_lines.outline(self.fixed if side == "fixed" else self.held, key)
        return self.outlines[side, key]

    def _nets(self, contacts, wires):
        """The pieces of each net in this pose, see terminal_swap."""
        joined = [(key, contacts.find(key)) for key in contacts.parent] if self.swaps else ()
        pins = [(("wire", key), a) for a, key in zip(wires.given, wires._keys) if key is not None] if wires else []
        pose = frozenset(joined), frozenset((contacts.find(key), a.net) for key, a in pins) if self.swaps else None
        if pose not in self.turns:
            if len(self.turns) >= 100:
                self.turns.clear()
            anchors = [a for _, _, a in self.pins] + [a for _, a in pins]
            turned = self.swaps and Swap(anchors, [contacts.find(key) for _, key, _ in self.pins]
                                         + [contacts.find(key) for key, _ in pins]).settle()[0]
            found = self.turns[pose] = defaultdict(dict)
            for _, key, a in self.pins:
                found[a.other if turned and a.other and unit(a.label) in turned else a.net][key] = None
        return self.turns[pose]

    def _standing(self, net, pieces):
        """The metal that stays and its tree. Pieces with only poly or less depend on what lands on them."""
        keys = tuple(key for key in pieces if key[0] == "fixed")
        if (net, keys) not in self.trees:
            self.trees[net, keys] = self._tree(keys)
        return self.trees[net, keys]

    def _tree(self, keys):
        plain = {key for key in keys if self._reachable(self._outline(*key))}
        masks = air_lines.masks_of(self.fixed)
        items = [(key, *item) for key in keys for item in (
            self._outline(*key) if key in plain else [(k, p) for k, p, _ in air_lines.landings(
                self.fixed.tech, self.fixed.process.terminal_masks, [(*i, key) for i in self._outline(*key)], masks)])]
        field = air_lines.Field(air_lines.parts_of(self.fixed, items))
        return keys, plain, field, air_lines.tree([field])

    def _apart(self, standing, changed):
        """The metal that stays and its tree without some pieces.

        A link of the whole tree between two other pieces stays the shortest one without them.
        So only the gaps that they leave are searched.
        """
        keys, _, field, still = standing
        if not changed:
            return field, still
        key = keys, frozenset(changed)
        if key not in self.apart:
            field = air_lines.Field(part for part in field.parts if part.key not in changed)
            still = [link for link in still if link[3].key not in changed and link[4].key not in changed]
            sets = air_lines.Sets()
            for link in still:
                sets.join(link[3].key, link[4].key)
            still = sorted(still + air_lines.tree([field], sets), key=lambda link: link[0])
            if len(self.apart) >= 100:
                self.apart.clear()
            self.apart[key] = field, still
        return self.apart[key]

    def _covered(self, applied):
        """Poly that stays, under a device layer of the held devices: it lands elsewhere now."""
        return {part.key for box in self.shades for part in self.bare.near(box.transformed(applied))}

    def _reachable(self, items):
        return any(layer in self.fixed.tech.labels for layer, _ in items)

    @staticmethod
    def _metal(state, key):
        net = state._circuit.net_by_cluster_id(key)
        for layer, conductor in state._conductors.items():
            region = state._ext.shapes_of_net(net, conductor, True)
            if not region.is_empty():
                yield layer, region

    def _contacts(self, applied, wires=None):
        """Union each held component with the metal under its new position."""
        sets = air_lines.Sets()
        held = [(key, layer, region.transformed(applied)) for key, metal in self.metal.items() for layer, region in metal]
        self._join(sets, "held", held, "fixed", self.fixed)
        if wires:
            self._join(sets, "held", held, "wire", wires)
            # An untagged wire has no terminal of its own, but it still connects.
            keys = {wires._cluster(k, p.point_hull(0)) for k in wires.tech.routing for p in wires.layers[k].each()}
            metal = [(key, layer, region) for key in keys for layer, region in self._metal(wires, key)]
            self._join(sets, "wire", metal, "fixed", self.fixed)
        return sets

    def _join(self, sets, name, metal, other, state):
        for key, layer, region in metal:
            windows = _windows(region)
            for k in self.fixed._neighbors[layer]:
                for p in _near(state._index[k], windows).interacting(region).each():
                    sets.join((name, key), (other, state._cluster(k, p.point_hull(0))))
            if layer in self.fixed.tech.globals:
                for shared in self.shared:
                    sets.join((name, key), shared)

    def lines(self, applied, plan=None):
        """(net, start, end, held) for the nets of the held terminals."""
        return [(net, (p.x, p.y), (q.x, q.y), held) for net, (_, p, q, _, _), held in self.links(applied, plan)]

    def shape(self, link):
        """What to draw. Metal that stays is measured once, not at every motion."""
        _, p, q, a, b = link
        if a.key[0] != "fixed" or b.key[0] != "fixed":
            return air_lines.shape(link, self.fixed.grid)
        key = a.key, b.key, p, q
        if key not in self.shapes:
            self.shapes[key] = air_lines.shape(link, self.fixed.grid)
        return self.shapes[key]

    def links(self, applied, plan=None):
        """(net, link of the tree, held) for the nets of the held terminals."""
        wires = self._wires(plan)
        contacts = self._contacts(applied, wires)
        touched = {*contacts.parent, *contacts.parent.values()}
        still_masks, held_masks, back = air_lines.masks_of(self.fixed), air_lines.masks_of(self.held), applied.inverted()

        def masks(layer, box):
            return still_masks(layer, box) + held_masks(layer, box.transformed(back)).transformed(applied)
        touched_bare, nets = touched | self._covered(applied), self._nets(contacts, wires)
        result = []
        for net in sorted(self.nets):
            tree = keys, plain, _, _ = self._standing(net, nets[net])
            changed = {key for key in keys if key in touched_bare} - plain
            standing, still = self._apart(tree, changed)
            known = {key for key in keys if key not in changed}
            sets = air_lines.Sets(dict(contacts.parent))
            keys = {*keys, *nets[net]}
            if wires:
                keys.update(("wire", key) for key in wires._groups.get(net, {}))
            roots = {sets.find(key) for key in keys}
            # Metal of any other owner is part of the piece once it touches.
            keys.update(key for key in touched if sets.find(key) in roots)
            pieces = defaultdict(list)
            for side, key in sorted(keys - known):
                items = air_lines.outline(wires, key) if side == "wire" else self._outline(side, key)
                if side == "held":
                    items = [(layer, polygon.transformed(applied)) for layer, polygon in items]
                pieces[sets.find((side, key))] += [(layer, polygon, (side, key)) for layer, polygon in items]
            wired = {sets.find(key) for key in plain}
            moving = []
            for root, items in pieces.items():
                if root in wired:
                    items = [item for item in items if item[0] in self.fixed.tech.labels]
                moving += air_lines.parts_of(self.fixed, ((key, k, p) for k, p, key in air_lines.landings(
                    self.fixed.tech, self.fixed.process.terminal_masks, items, masks)))
            for link in air_lines.extend(standing, still, moving, sets):
                result.append((net, link, any(part.key[0] != "fixed" for part in link[3:])))
        return result


def crossings(lines, others=()):
    """Crossings of the lines at held terminals with any line of another net."""
    count = 0
    for i, (net, a, b, held) in enumerate(lines):
        if held:
            count += sum(net != name and _cross(a, b, c, d) for name, c, d in others)
            count += sum(net != name and not (also and j < i) and _cross(a, b, c, d)
                         for j, (name, c, d, also) in enumerate(lines))
    return count


class Guides:
    """Show the lines for the live Move and give the dock its own back."""
    def __init__(self, panel):
        self.panel = panel
        self.markers = []
        self.taken = None  # The flight lines of the dock while they are dimmed.
        self.clear()

    def clear(self):
        self.panel.clear(self.markers)
        self.key = self.carried = self.pose = self.plan = None
        self.others = self.measured = None
        self.lines, self.text = [], ""
        self._restore()

    def _restore(self):
        taken, self.taken = self.taken, None
        panel = self.panel
        if taken is not None:
            panel.emphasize()
        # Any repaint in the meantime has already replaced these lines.
        if taken is None or taken is not panel.flights or panel.ed is None or panel.ed.view._destroyed():
            return
        panel.lines[:] = [m for m in panel.lines if not m._destroyed()]
        panel.flights = []
        for net, edge, marker in taken:
            if marker._destroyed():
                panel.fly(net, edge, marker.shape)
            else:
                panel.flights.append((net, edge, marker))

    def _dim(self, nets):
        if self.taken is self.panel.flights:
            return
        # A dock repaint can replace the stationary lines at an unchanged pose.
        self.others = self.measured = None
        self.taken = self.panel.flights
        self.panel.emphasize(dim=True)
        for net, _, marker in self.taken:
            if net in nets:
                marker._destroy()  # Redrawn at the pointer.

    def _carry(self, ed, moves, edits, rig=None):
        # A schematic revision alone cannot identify the metal left behind.
        sources = tuple((uid, m.index, m.prop_id, m.source) for uid, m in moves.items())
        key = ed.base, ed.geometry_generation, ed.revision, id(ed.project), sources, tuple(edits), rig
        if key != self.key:
            self.clear()
            self.carried = Carried(ed, moves, edits, rig)
            self.key = key

    def prepare(self, ed, moves, edits):
        """Read the layout before the first motion. Shows nothing."""
        if moves and self.panel.lines_on.checked and ed is self.panel.ed and not ed.stale:
            self._carry(ed, moves, edits)

    def update(self, ed, move):
        """Return a short remark for the message of the current motion."""
        batch = move.final if move is not None else None
        if not batch or not batch[1] or not self.panel.lines_on.checked or ed is not self.panel.ed:
            self.clear()
            return ""
        _, moves, _, edits = batch
        # An edge that only stretches does not travel with the devices.
        edits = {key: value for key, value in edits.items() if value[1] is not None}
        poses = {str(item.applied) for item in moves.values()} | {str(value[1]) for value in edits.values()}
        if len(poses) != 1:
            self.clear()
            return ""
        rig = move.follower.rig[1] if move.follows() and move.follower.rig else None
        self._carry(ed, moves, edits, rig)
        pose, = poses
        self._dim(self.carried.nets)
        plan = move.wires.plan if rig and move.wires else None
        if pose != self.pose or plan is not self.plan:
            self.pose, self.plan, self.measured = pose, plan, None
            links = self.carried.links(next(iter(moves.values())).applied, plan)
            self.lines = [(net, (p.x, p.y), (q.x, q.y), held) for net, (_, p, q, _, _), held in links]
            ratsnest.show(self.markers, ed.view, [
                (self.carried.shape(link).to_dtype(ed.dbu), ratsnest.ACTIVE if held else self.panel.level(net))
                for net, link, held in links])
        else:
            for (net, _, _, held), marker in zip(self.lines, self.markers):
                if not held:
                    marker.level = self.panel.level(net)
        self.text = self._details(ed.dbu) if self.lines and self.panel.details.checked else ""
        return self.text

    def _details(self, dbu):
        if self.others is None:
            self.others = [(net, (e.x1, e.y1), (e.x2, e.y2))
                           for net, e, _ in self.taken if net not in self.carried.nets]
        if self.measured is None:
            length = sum(sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) for _, a, b, _ in self.lines)
            self.measured = length * dbu, crossings(self.lines, self.others)
        length, count = self.measured
        return wording.pick(f"補助線 {length:.1f} µm · 交差 {count}", f"Flight lines {length:.1f} µm · {count} crossings")
