# SPDX-License-Identifier: GPL-3.0-or-later
"""Find the drawn shapes that join nets.

The extraction says which nets share metal, not where they meet. Walk the
individual shapes instead: a wire that joins GND to Y is the shape whose
removal separates them again while each net stays connected.
"""
from collections import deque
from typing import NamedTuple

from . import schematic
from .tech import pya

LIMIT = 20000  # Shapes of one shorted net. Larger nets keep the two-net display.
_CUTS = 16  # Separate places where the same nets meet.
_TRIES = 24  # Choices of cuts to compare when a wire turns out to be needed.


class Node(NamedTuple):
    layer: str
    polygon: pya.Polygon
    owner: str = ""  # Device or port that the shape belongs to, e.g. x1/M2 or port.A.
    scope: str = ""  # Occurrence path of the block that contains the shape.
    source: tuple = ()  # Definition and polygon there, equal in repeated blocks.
    derived: bool = False


class Contact(NamedTuple):
    """One place where the nets meet."""
    nodes: tuple  # Drawn shapes to show.
    nets: tuple = ()  # The nets that meet here.
    parties: tuple = ()  # The devices or ports that touch, when no wire joins them.
    substrate: bool = False
    needed: tuple = ()  # Nets that also need this shape, so it must not be deleted.
    unsure: tuple = ()  # Nets here that end up in pieces. The shape may be theirs, or they are open anyway.


class Cause(NamedTuple):
    contacts: tuple
    sides: dict  # net -> remaining shapes of that net


class _Cut(NamedTuple):
    removed: frozenset  # Shape numbers, and pairs of owners that are kept apart.
    nodes: tuple  # Numbers, or Nodes that are not part of the walk.
    parties: tuple = ()
    substrate: bool = False


class _Choice(NamedTuple):
    cuts: list
    needed: list  # For each cut, the nets that lose a connection of their own.
    harm: int  # Separate pieces of all nets afterwards.
    broken: frozenset  # Nets in more than one piece.


def _removed(cuts, skip=None):
    return frozenset().union(*(cut.removed for cut in cuts if cut is not skip))


class Shapes:
    def __init__(self, top, physical, terminals):
        self.top, self.physical, self.terminals = top, physical, terminals
        self.nodes, self._index, self._near, self._ids = [], {}, {}, {}
        for layer, region in physical._conductors.items():
            index = self._index[layer] = pya.Shapes()
            if physical.layers.get(layer) is region:
                for node in self._drawn(layer, layer):
                    self._add(index, node)
            else:
                # Diffusion and taps are derived. A drawn active shape runs
                # through the channel and would join source to drain.
                for polygon in region.each_merged():
                    self._add(index, Node(layer, polygon, derived=True))
        # Every P+ tie meets in the substrate, which has no shape of its own.
        self._hubs = {}
        for layer in physical.tech.globals:
            self._hubs[len(self.nodes)] = [i for i, n in enumerate(self.nodes) if n.layer == layer]
            self.nodes.append(Node(layer, pya.Polygon(), derived=True))
        self._shared = {self.nodes[hub].layer: hub for hub in self._hubs}
        taps = getattr(schematic.process, "TAPS", {}).values()
        self._base = {tap.role: tap.active for tap in taps}

    def _drawn(self, layer, name, box=None):
        number = self.top.layout().find_layer(*self.physical.tech.layers[layer])
        if number is None:
            return
        walk = (self.top.begin_shapes_rec(number) if box is None
                else self.top.begin_shapes_rec_touching(number, box))
        while not walk.at_end():
            shape = walk.shape()
            if shape.is_box() or shape.is_polygon() or shape.is_path():
                owner, scope = self.terminals.owner([step.inst() for step in walk.path()], shape)
                source = (walk.cell_index(), layer, str(shape.polygon))
                yield Node(name, shape.polygon.transformed(walk.trans()), owner, scope, source)
            walk.next()

    def _add(self, index, node):
        # KLayout keeps property sets for ever. Dense numbers reuse the same few.
        number = pya.Layout.properties_id({1: len(self.nodes)})
        self._ids[number] = len(self.nodes)
        index.insert(node.polygon, number)
        self.nodes.append(node)

    def _touching(self, layer, polygon):
        for shape in self._index[layer].each_touching(polygon.bbox()):
            if shape.polygon.touches(polygon):
                yield self._ids[shape.prop_id]

    def at(self, layer, point):
        for shape in self._index[layer].each_touching(pya.Box(point, point)):
            if shape.polygon.inside(point):
                yield self._ids[shape.prop_id]

    def near(self, i):
        if i in self._hubs:
            return self._hubs[i]
        if i not in self._near:
            node = self.nodes[i]
            found = {j for layer in self.physical._neighbors[node.layer]
                     for j in self._touching(layer, node.polygon)}
            if node.layer in self._shared:
                found.add(self._shared[node.layer])
            self._near[i] = sorted(found - {i})
        return self._near[i]

    def reach(self, starts, removed=frozenset(), goal=None):
        """Shortest walk to a goal shape, or everything reachable."""
        pairs = {r for r in removed if isinstance(r, frozenset)}
        before = {i: None for i in starts if i not in removed}
        queue = deque(before)
        while queue:
            i = queue.popleft()
            if goal is not None and i in goal:
                path = []
                while i is not None:
                    path.append(i)
                    i = before[i]
                return path[::-1]
            for j in self.near(i):
                if j in before or j in removed:
                    continue
                if pairs and frozenset((self.nodes[i].owner, self.nodes[j].owner)) in pairs:
                    continue
                before[j] = i
                queue.append(j)
            if len(before) > LIMIT:
                raise ValueError("Shorted net too large to trace")
        return None if goal is not None else set(before)

    def _parts(self, starts, removed=frozenset()):
        """How many separate pieces do the terminals of one net fall into?"""
        pending = [s for s in (set(s) - removed for s in starts) if s]
        count = 0
        while pending:
            found = self.reach(pending.pop(), removed)
            pending = [s for s in pending if not s & found]
            count += 1
        return count

    def _path(self, terminals, removed):
        nets = list(terminals)
        for k, net in enumerate(nets):
            goal = set().union(*(s for other in nets[k + 1:] for s in terminals[other]))
            path = goal and self.reach(set().union(*terminals[net]), removed, goal)
            if path:
                return path
        return None

    def cause(self, anchors):
        """anchors maps each shorted net to the (layer, point) of its terminals."""
        terminals = {net: [set(self.at(*a)) for a in places] for net, places in anchors.items()}
        if any(not all(starts) for starts in terminals.values()):
            return None
        # Of several wires that join the nets, one may be needed. That shows
        # only once the nets are apart: the others may still connect its ends.
        kept, best, tries = frozenset(), self._judge(terminals, frozenset()), 1
        while best and tries < _TRIES and (any(best.needed) or best.harm > len(terminals)):
            # A net in pieces without a needed cut can be open anyway, or lost its middle to the other net.
            wires = [i for cut, nets in zip(best.cuts, best.needed) if nets or not any(best.needed)
                     for i in cut.nodes if isinstance(i, int) and i not in kept]
            better = None
            for keep in dict.fromkeys((frozenset(wires), *(frozenset((i,)) for i in wires))):
                option, tries = self._judge(terminals, kept | keep), tries + 1
                if option and option.harm < (better or best).harm:
                    better, chosen = option, kept | keep
                if better and better.harm <= len(terminals) or tries >= _TRIES:
                    break
            if not better:
                break
            best, kept = better, chosen
        if not best:
            return None
        cuts = best.cuts
        sides = {net: self.reach(set().union(*starts), _removed(cuts)) - self._hubs.keys()
                 for net, starts in terminals.items()}
        return Cause(tuple(self._contact(cut, nets, best.broken, terminals, sides, _removed(cuts, cut))
                           for cut, nets in zip(cuts, best.needed)),
                     {net: [self.nodes[i] for i in sorted(side)] for net, side in sides.items()})

    def _judge(self, terminals, kept):
        """Cut the nets apart without these shapes if possible, and see what else that breaks."""
        cuts = self._cuts(terminals, kept)
        if not cuts:
            return None
        gone = _removed(cuts) | self._hubs.keys()
        parts = {net: self._parts(starts, gone) for net, starts in terminals.items()}
        joint = self._joint(terminals, cuts, gone, parts)
        needed = [self._split(terminals, cut, _removed(cuts, cut)) for cut in cuts]
        needed = [tuple(net for net in terminals if net in nets or k in joint.get(net, ()))
                  for k, nets in enumerate(needed)]
        return _Choice(cuts, needed, sum(parts.values()), frozenset(n for n, count in parts.items() if count > 1))

    def _joint(self, terminals, cuts, gone, parts):
        """Cuts in one wire hide each other: with one end gone, the other end no longer matters."""
        drawn = [k for k, cut in enumerate(cuts) if not cut.parties and not cut.substrate
                 and all(isinstance(i, int) for i in cut.nodes)]
        broken = [net for net, count in parts.items() if count > 1]
        if len(drawn) < 2 or not broken:
            return {}
        sides = {net: self.reach(set().union(*starts), gone) for net, starts in terminals.items()}
        found = {}
        for net in broken:
            # The pieces must meet without a detour through the other nets.
            fixed = set().union(self._hubs, *(side for other, side in sides.items() if other != net),
                                *(cut.removed for k, cut in enumerate(cuts) if k not in drawn))

            def joined(restored):
                removed = fixed.union(*(cuts[k].removed for k in drawn if k not in restored))
                return self._parts(terminals[net], removed) < parts[net]
            wires = set(drawn)
            if joined(wires):
                for k in drawn:
                    if joined(wires - {k}):
                        wires.discard(k)
                found[net] = wires
        return found

    def _cuts(self, terminals, kept):
        """Places to cut until the nets are apart, or None if there are too many."""
        cuts = []
        while (path := self._path(terminals, _removed(cuts))) is not None:
            if len(cuts) == _CUTS:
                return None
            cuts.append(self._cut(path, terminals, _removed(cuts), kept))
        # A later cut may have made an earlier one unnecessary.
        for cut in cuts[:]:
            if len(cuts) > 1 and self._path(terminals, _removed(cuts, cut)) is None:
                cuts.remove(cut)
        return cuts

    def _split(self, terminals, cut, others):
        """The nets that lose a connection of their own with this drawn shape."""
        if cut.parties or cut.substrate or not all(isinstance(i, int) for i in cut.nodes):
            return ()
        # A tie to the substrate does not replace a wire.
        others |= self._hubs.keys()
        return tuple(net for net, starts in terminals.items()
                     if self._parts(starts, others | cut.removed) > self._parts(starts, others))

    def _cut(self, path, terminals, removed, kept):
        """Separate the nets on this walk, at a shape that a user has drawn if possible."""
        free = [i for i in path if not self.nodes[i].derived and not self.nodes[i].owner]
        free = [i for i in free if i not in kept] or free
        if free:
            hubs = frozenset(self._hubs)

            def cost(i):
                damage = sum(self._parts(starts, hubs | {i}) for starts in terminals.values())
                return damage, self._path(terminals, removed | {i}) is not None, self.nodes[i].polygon.area()
            i = min(free, key=cost)
            tie = self._grounded(path, i)
            return _Cut(frozenset((i,)), (i,), substrate=tie)
        solid = [k for k, i in enumerate(path) if not self.nodes[i].derived]
        for j, k in zip(solid, solid[1:]):
            first, second = self.nodes[path[j]], self.nodes[path[k]]
            if first.owner == second.owner:
                continue
            parties, between = (first.owner, second.owner), path[j + 1:k]
            if not between:
                return _Cut(frozenset((frozenset(parties),)), (path[j], path[k]), parties)
            if any(i in self._hubs for i in between):
                ties = [i for i in (path[j], *between, path[k]) if i not in self._hubs]
                return _Cut(frozenset(i for i in between if i not in self._hubs), tuple(ties), parties, True)
            return self._diffusion(between, first, second, parties)
        inside = [i for i in path if self.nodes[i].derived and i not in self._hubs]
        if inside:
            node = self.nodes[path[solid[0]]]
            return self._diffusion(inside, node, node, (node.owner,))
        return _Cut(frozenset((path[len(path) // 2],)), tuple(path), (self.nodes[path[0]].owner,))

    def _diffusion(self, between, first, second, parties):
        """The drawn shapes that make up a piece of diffusion shared by two devices."""
        removed = frozenset(between)
        for i in between:
            node = self.nodes[i]
            layer = self._base.get(node.layer, node.layer)
            if layer not in self.physical.tech.layers:
                continue
            drawn = [n for n in self._drawn(layer, node.layer, node.polygon.bbox()) if n.polygon.touches(node.polygon)]
            if first.owner != second.owner:
                for a in (n for n in drawn if n.owner == first.owner):
                    for b in (n for n in drawn if n.owner == second.owner):
                        if a.polygon.touches(b.polygon):
                            return _Cut(removed, (a, b), parties)
            extra = tuple(n for n in drawn if not n.owner)
            if extra:
                return _Cut(removed, extra)
        return _Cut(removed, tuple(between), parties)

    def _grounded(self, path, cut):
        """Do the nets meet in the substrate rather than at this shape?"""
        routing = self.physical.tech.routing
        for k in (k for k, i in enumerate(path) if i in self._hubs):
            for side in (path[:k][::-1], path[k + 1:]):
                # Two nets on ties of their own, up to the first metal.
                if cut in side:
                    return any(self.nodes[i].layer not in routing for i in side)
        return False

    def _ties(self, cut, others):
        """Every tie that brings the wrong net into the substrate, with its contacts."""
        wiring = self.reach(cut.removed, others | self._hubs.keys())
        ties = {i for hub in self._hubs.values() for i in hub} & wiring
        contacts = {j for i in ties for j in self.near(i) if j in wiring
                    and self.nodes[j].layer not in self.physical.tech.routing}
        return tuple(sorted(ties | contacts))

    def _contact(self, cut, needed, broken, terminals, sides, others):
        if cut.substrate and not cut.parties:
            cut = cut._replace(nodes=self._ties(cut, others))
        touched = {j for i in (*cut.nodes, *cut.removed) if isinstance(i, int) for j in (i, *self.near(i))}
        nets = tuple(net for net, side in sides.items() if touched & side)
        nets = nets if len(nets) > 1 else tuple(terminals)
        return Contact(tuple(self.nodes[i] if isinstance(i, int) else i for i in cut.nodes), nets,
                       cut.parties, cut.substrate, needed, tuple(n for n in nets if n in broken))
