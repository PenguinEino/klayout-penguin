# SPDX-License-Identifier: GPL-3.0-or-later
"""Let the wires follow a native Move, from the hover to the final transaction.

wire_follow proposes the new wires. This module decides when it applies, shows
the result to the ordinary checks and hands the accepted wires to the editor
guard. The guard installs them within the same Undo step and compares the
connections once more on the real layout.
"""
from collections import defaultdict

from . import editor, schematic, wire_follow
from .tech import Violation, pya
from .wording import pick


def _connections(state, project, points):
    """Everything that must stay together, by a name that survives the move."""
    names = schematic.terminal_map(project) if project else {}
    items = {("pin", given.label): (a.layer, a.point, a.net) for given, a in zip(state.given, state.anchors)
             if given.label in names}
    items.update((("wire", k, p.x, p.y), (k, p, "")) for k, p in points)
    return {key: (state._cluster(k, p), k, p, net) for key, (k, p, net) in items.items()}


def broken(before, after, project, points):
    """The first terminal or wire that the edit would cut off from its group."""
    old, new = (_connections(state, project, points) for state in (before, after))
    groups = defaultdict(list)
    for key, (cluster, *_) in old.items():
        if cluster is not None:
            groups[cluster].append(key)
    for keys in groups.values():
        kept = defaultdict(list)
        for key in keys:
            kept[new[key][0] if key in new else None].append(key)
        if len(kept) < 2:
            continue
        lost = min(kept.items(), key=lambda item: (item[0] is not None, len(item[1])))[1]
        key = min(lost, key=lambda k: k[0] != "pin")
        _, layer, point, _ = new.get(key, old[key])
        net = next((old[k][3] for k in keys if old[k][3]), "")
        where = before.pin(key[1]).label if key[0] == "pin" else pick(f"{layer} の配線", f"a wire on {layer}")
        box = pya.Box(point, point).enlarged(before.grid)
        return Violation("INVALID", pick(f"{net or layer} のつながりが切れます · {where}",
                                         f"This would disconnect {where} from {net or layer}"),
                         layer, box, (net,) if net else ())
    return None


def _points(top, tech, skip=()):
    """One witness on every drawn wire, also on a branch without a terminal."""
    for layer, shapes in editor.layers(top, {k: tech.layers[k] for k in tech.routing}):
        for s in shapes.each():
            if (wire_follow._geometry(s)
                    and s.property(schematic._ID) is None and (layer, hash(s)) not in skip):
                yield layer, s.polygon.point_hull(0)


class Proposal:
    """The wires for one position of the moving metal."""

    def __init__(self, ed, rig, trans, uids):
        self.rig, self.trans, self.uids = rig, trans, uids
        self.cell = ed.top.name
        self.plan = rig.plan(trans)
        self.kept = rig.kept(self.plan)
        self.points = [(k, wire_follow._polygon(value).point_hull(0)) for k in rig.routing
                       for value, prop, _ in rig.shapes[k]
                       if not any(e.layer == k and (wire_follow._polygon(value), prop) in e.dropped
                                  for e in self.plan.edits)]
        self.sources = {uid: inst.cplx_trans.dup() for uid, inst in
                        schematic._instances(ed.top, ed.project).items() if uid in uids}

    def install(self, top):
        wire_follow.install(top, self.plan)

    def mark(self, state):
        state.rewired = {self.cell: self.kept}
        return state

    def fault(self, before, after, project):
        return broken(before, after, project, self.points)

    def explain(self, faults):
        """Say which wire is in the way when its new metal causes the fault."""
        result = []
        for fault in faults:
            for layer, net, region in self.plan.lines:
                if (net and layer == fault.layer and not fault.message.startswith(net + " ")
                        and not region.interacting(pya.Region(fault.box.enlarged(self.rig.grid))).is_empty()):
                    fault = fault._replace(message=pick(f"{net} の {layer} 配線が通れません", f"The {layer} wire of {net} cannot follow")
                                           + " · " + fault.message)
                    break
            result.append(fault)
        return result

    def commit(self, ed):
        """Draw the wires next to the instances that KLayout has just moved.

        False if this is some other edit, after a Move that never started.
        """
        units = schematic._instances(ed.top, ed.project)
        if all(uid in units and units[uid].cplx_trans == source for uid, source in self.sources.items()):
            return False
        if any(uid not in units or units[uid].cplx_trans != self.trans * source
               for uid, source in self.sources.items()):
            raise ValueError(pick("素子の位置が検査した位置と違います。もう一度動かしてください",
                                  "The devices are not where they were checked. Move them again"))
        self.install(ed.top)
        return True


class Unchecked:
    """A Move without usable wires. It may pass only if nothing opens."""

    def __init__(self, ed, skip=()):
        self.points = list(_points(ed.top, ed.base.tech, skip))

    def commit(self, ed):
        return True

    def mark(self, state):
        return state

    def fault(self, before, after, project):
        return broken(before, after, project, self.points)


class Follower:
    """Reads the wires once per gesture and proposes them for each position."""

    def __init__(self, ed):
        self.ed = ed
        self.rig = self.last = self.base = None

    def propose(self, instances, changes, edits, *, fresh=False):
        ed = self.ed
        transforms = [move.applied for move in instances.values()] + [edits[key][1] for key in changes]
        first = transforms[0]
        if first is None or any(t is None or t != first for t in transforms):
            raise ValueError(pick("選んだ物の動きがそろっていません", "The selection does not move as one"))
        if first == pya.ICplxTrans():
            return None
        uids = frozenset(instances)
        selected = frozenset((key[0], key[3]) for key in changes)
        if fresh or self.base is None or self.base[:2] != (ed.base, ed.geometry_generation):
            state = ed.read() if (ed.dirty if fresh else ed.stale) else ed.base
            self.base = ed.base, ed.geometry_generation, state
            self.rig = None
        key = uids, selected
        if self.rig is None or self.rig[0] != key:
            self.rig = key, wire_follow.Rig(ed, uids, selected, self.base[2])
            self.last = None
        if self.last is None or self.last.trans != first:
            self.last = Proposal(ed, self.rig[1], first.dup(), uids)
        return self.last
