# SPDX-License-Identifier: GPL-3.0-or-later
"""Which way round each MOS is connected.

The source and the drain of a MOS are the same to the official LVS. Both ends of
an unwired device can take either of its two nets. What is wired at one of them
decides the device, and the other end takes the rest.

Nothing here is stored. Every extraction decides again from the metal alone, so an
erased wire, Undo and a reopened file all give the same answer, and the order in
which something was drawn does not count.
"""
from collections import defaultdict


def unit(label):
    """The device of a terminal label: X1/M1[0].S[1] gives X1/M1[0]."""
    return label.rpartition(".")[0]


def turn(anchor):
    """The same terminal if its device is the other way round. It is then the other pin of the schematic."""
    name, _, pin = anchor.label.rpartition(".")
    return anchor._replace(net=anchor.other, other=anchor.net, label=f"{name}.{other_pin(pin)}")


def other_pin(pin):
    return {"S": "D", "D": "S"}.get(pin[:1], pin[:1]) + pin[1:]


class Swap:
    """The devices of one extraction, and what they are connected to.

    keys has the connected metal of each anchor, None without any.
    """

    def __init__(self, anchors, keys):
        self.fixed, self.units, self.at = {}, {}, defaultdict(list)
        for a, key in zip(anchors, keys):
            if not a.other:
                if key is not None:
                    self.fixed.setdefault(key, set()).add(a.net)
            elif key is not None:
                name = unit(a.label)
                self.units.setdefault(name, []).append((key, a.net, a.other))
                self.at[key].append(name)

    def settle(self, joined=(), net=None):
        """(devices that are turned, metal that can still take another net).

        joined is metal to regard as one piece, with this net if there is one.
        The second result has {key: (group, net, other net)}. Everything in one
        group changes together.

        Each round looks at all devices beside new facts before it adds what
        they say, so the result does not depend on any order.
        """
        units, at, facts = self.units, self.at, dict(self.fixed)
        first = min(joined) if joined else None
        if joined:
            known = set().union(*(facts.pop(key, ()) for key in joined), (net,) if net else ())
            if known:
                facts[first] = known
            here = sorted((name for key in joined for name in at.get(key, ())), key=list(units).index)
            units, at = dict(units), {**at, first: here}
            for name in here:
                units[name] = [(first if key in joined else key, *nets) for key, *nets in units[name]]
            for key in joined:
                if key != first:
                    at.pop(key, None)
        for key, names in at.items():
            if key not in facts and len(names) > 1:
                # Two devices in series share one net, whatever else they are connected to.
                common = set.intersection(*({a, b} for name in names for k, a, b in units[name] if k == key))
                if len(common) == 1:
                    facts[key] = common
        way, fresh = {}, list(facts)
        while fresh:
            decided = {}
            for name in {name for key in fresh for name in at.get(key, ()) if name not in way}:
                wrong = [0, 0]
                for key, *nets in units[name]:
                    if key in facts:
                        for i in range(2):
                            wrong[i] += nets[i] not in facts[key]
                if wrong[0] != wrong[1]:
                    decided[name] = wrong[1] < wrong[0]
            way.update(decided)
            grown = {}
            for name, turned in decided.items():
                for key, *nets in units[name]:
                    if key not in facts:
                        grown.setdefault(key, set()).add(nets[turned])
            facts.update(grown)
            fresh = list(grown)
        return self._groups(units, at, facts, way)

    @staticmethod
    def _groups(units, at, facts, way):
        """The rest are as in the schematic, where the devices that are joined to each other allow it."""
        free, open_ = dict.fromkeys(name for name in units if name not in way), {}
        for group, start in enumerate(free):
            if start in way:
                continue
            way[start], stack, members, nets = False, [start], [start], {}
            while stack:
                name = stack.pop()
                for key, net, other in units[name]:
                    if key in facts or key in nets:
                        continue
                    here, there = (other, net) if way[name] else (net, other)
                    nets[key] = here, there
                    for beside in at[key]:
                        if beside not in way:
                            pair = next(rest for k, *rest in units[beside] if k == key)
                            if set(pair) == {here, there}:
                                way[beside] = pair[1] == here
                                stack.append(beside)
                                members.append(beside)
            if 2 * sum(way[name] for name in members) > len(members):
                way.update((name, not way[name]) for name in members)
                nets = {key: pair[::-1] for key, pair in nets.items()}
            for key, pair in nets.items():
                if all(rest[::-1 if way.get(name) else 1] == [*pair]
                       for name in at[key] for k, *rest in units[name] if k == key):
                    open_[key] = (group, *pair)
        return {name for name, turned in way.items() if turned}, open_
