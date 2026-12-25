# SPDX-License-Identifier: GPL-3.0-or-later
"""#420 Which way round a MOS is comes from what is connected to it, and from nothing else.

The solver is compared with a trial of every combination. Two bare NMOS then follow the same rule while wires
come and go in any order.
"""
# penguin: default devices
from collections import defaultdict
from itertools import permutations, product
from pathlib import Path
import os
import random
import sys
import tempfile
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent), str(here.parent / "xschem")]
import examples
import plain_circuits as plain
from penguin import schematic, terminal_swap as swap
from penguin.physical import Anchor, Physical
from test_shared_diffusion import empty, nmos_pair


def nets_of(anchors, keys, turned):
    found = defaultdict(set)
    for a, key in zip(anchors, keys):
        if key is not None:
            found[key].add(a.other if a.other and swap.unit(a.label) in turned else a.net)
    return found


def shorts(found):
    return any(len(nets) > 1 for nets in found.values())


def opens(found, keys):
    names = [next(iter(nets)) for nets in found.values()]
    return None in keys or len(names) > len(set(names))


def ways(units):
    return ({name for name, bit in zip(units, bits) if bit} for bits in product((0, 1), repeat=len(units)))


def circuit(rng):
    """Up to five devices with pads and pieces of metal, wired right most of the time."""
    nets = [f"n{i}" for i in range(rng.randint(2, 5))]
    pieces = {net: [10 * i + j for j in range(rng.choice([1, 1, 1, 2]))] for i, net in enumerate(nets)}
    right = rng.random() < .7

    def key(net):
        if right and rng.random() < .97:
            return rng.choice(pieces[net])
        return rng.randrange(0, len(nets) * 10, rng.choice([1, 10]))
    anchors, keys = [], []
    for i in range(rng.randint(1, 5)):
        drain, source = rng.sample(nets, 2)
        turned = rng.random() < .5
        for pin in ("S", "D") + (("S[1]",) if rng.random() < .2 else ()):
            net, other = (source, drain) if pin[0] == "S" else (drain, source)
            anchors.append(Anchor(net, "M1", pya.Point(), f"M{i}.{pin}", other))
            keys.append(key(other if turned else net))
    for i in range(rng.randint(0, 3)):
        net = rng.choice(nets)
        anchors.append(Anchor(net, "M1", pya.Point(), f"port.{net}{i}"))
        keys.append(key(net))
    return nets, anchors, keys


class Metal(Physical):
    """An extraction in which the x of an anchor is its piece of metal."""

    def __init__(self, anchors, keys):
        self._conductors = {"M1"}
        self._bind([a._replace(point=pya.Point(key, 0)) for a, key in zip(anchors, keys)])

    def _cluster(self, layer, point):
        return point.x


class Solver(unittest.TestCase):
    def test_against_every_combination(self):
        """No short and no open if any combination has none. What it leaves undecided can take both nets, all else cannot."""
        rng, seen = random.Random(420), defaultdict(int)
        for trial in range(4000):
            nets, anchors, keys = circuit(rng)
            units = sorted({swap.unit(a.label) for a in anchors if a.other})
            tried = [nets_of(anchors, keys, turned) for turned in ways(units)]
            free = any(not shorts(found) for found in tried)
            done = any(not shorts(found) and not opens(found, keys) for found in tried)
            solver = swap.Swap(anchors, keys)
            turned, undecided = solver.settle()
            found = nets_of(anchors, keys, turned)
            self.assertEqual((not shorts(found), not shorts(found) and not opens(found, keys)), (free, done), (anchors, keys))
            seen[free, done] += 1
            # Metal that a drawing joins gives what an extraction with that drawing gives.
            known = sorted({key for key in keys if key is not None})
            joined = rng.sample(known, min(len(known), rng.randint(1, 3)))
            merged = [min(joined) if key in joined else key for key in keys]
            self.assertEqual(solver.settle(joined), swap.Swap(anchors, merged).settle())
            if not free:
                continue
            for key, owners in found.items():
                either = {*owners, *undecided.get(key, ())[1:]}
                for net in nets:
                    pad = [*anchors, Anchor(net, "M1", pya.Point(), "pad")]
                    possible = any(not shorts(nets_of(pad, [*keys, key], turned)) for turned in ways(units))
                    self.assertEqual(possible, net in either, (anchors, keys, key, net))
        self.assertTrue(all(seen[case] > 200 for case in ((True, True), (True, False), (False, False))), dict(seen))

    def test_drawing(self):
        """A drawing sees a short if no combination allows it, and else just the nets and the metal that it can be connected to."""
        rng, seen = random.Random(7), defaultdict(int)
        while sum(seen.values()) < 3000:
            nets, anchors, keys = circuit(rng)
            units = sorted({swap.unit(a.label) for a in anchors if a.other})

            def possible(keys, *pads):
                pads = [Anchor(net, "M1", pya.Point(), "pad") for net in pads]
                return any(not shorts(nets_of([*anchors, *pads], [*keys, *[joined[0]] * len(pads)], turned)) for turned in ways(units))
            known = sorted(set(keys))
            joined = rng.sample(known, min(len(known), rng.randint(1, 3)))
            state = Metal(anchors, keys)
            if not possible(keys) or not state._open:
                continue
            merged = [joined[0] if key in joined else key for key in keys]
            view = state.joined(joined)
            self.assertEqual(view.shorted, not possible(merged), (anchors, keys, joined))
            seen[view.shorted] += 1
            self.assertGreater(len(set().union(*(view._owners[key] for key in joined))), view.shorted)
            if view.shorted:
                continue
            self.assertEqual(view.names, {net for net in nets if possible(merged, net)}, (anchors, keys, joined))
            for key in set(known) - set(joined):
                self.assertEqual(view._owners[key] == view._owners[joined[0]],
                                 possible([joined[0] if k == key else k for k in merged]), (anchors, keys, joined, key))
        self.assertGreater(min(seen.values()), 500, dict(seen))

    def test_any_order(self):
        """The order in which wires and devices were added does not change what is connected or undecided."""
        rng = random.Random(1)
        for trial in range(1500):
            _, anchors, keys = circuit(rng)
            results = set()
            order = list(range(len(anchors)))
            for _ in range(4):
                turned, undecided = swap.Swap([anchors[i] for i in order], [keys[i] for i in order]).settle()
                found = nets_of(anchors, keys, turned)
                results.add((shorts(found), frozenset((key, frozenset(found[key])) for key in found if key not in undecided
                                                      and len(found[key]) == 1 and not shorts(found)),
                             frozenset((key, frozenset(value[1:])) for key, value in undecided.items()) if not shorts(found) else None))
                rng.shuffle(order)
            self.assertEqual(len(results), 1, (anchors, keys, results))

    def test_long_chain(self):
        """A stack of 400 devices follows from one end. The time grows with the number of devices, not of combinations."""
        anchors, keys = [], []
        for i in range(400):
            anchors += [Anchor(f"n{i}", "M1", pya.Point(), f"M{i}.D", f"n{i + 1}"), Anchor(f"n{i + 1}", "M1", pya.Point(), f"M{i}.S", f"n{i}")]
            keys += [i, i + 1]
        turned, undecided = swap.Swap(anchors, keys).settle()
        self.assertEqual((turned, undecided), (set(), {}))
        # In parallel nothing tells the first one. All follow the schematic, and one wire turns all of them.
        anchors = [Anchor(net, "M1", pya.Point(), f"M{i}.{pin}", other)
                   for i in range(400) for pin, net, other in (("D", "Y", "G"), ("S", "G", "Y"))]
        keys = [0, 1] * 400
        solver = swap.Swap(anchors, keys)
        turned, undecided = solver.settle()
        self.assertEqual((turned, {key: value[1:] for key, value in undecided.items()}), (set(), {0: ("Y", "G"), 1: ("G", "Y")}))
        self.assertEqual(len(solver.settle([0], "G")[0]), 400)


class Pair(unittest.TestCase):
    """Y A GND GND and Y B GND GND, both with the drain at the same side."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="swap-", dir=os.environ.get("PENGUIN_RESULTS")))
        sheet = examples._Sheet(dict.fromkeys(("A", "B", "Y", "GND"), "iopin"))
        sheet.nmos(0, 0, "M1", "Y", "A", "GND")
        sheet.nmos(260, 0, "M2", "Y", "B", "GND")
        cls.project = schematic.read(sheet.write(cls.folder / "Pulldown.sch"))

    def layout(self):
        self.held, top = empty(self.project)
        nmos_pair(top, self.project, dict(M1=(0, 0), M2=(12, 0)), [], dict(A=(-10, 9), B=(22, 9), Y=(30, 19), GND=(-20, -10)),
                  [], [], (6, -20))
        return top

    def state(self, top):
        return Physical(top, schematic.anchors(top, self.project))

    @staticmethod
    def at(top, x, y=0):
        return pya.DPoint(x, y).to_itype(top.layout().dbu)

    def wire(self, top, *points):
        return plain.layer(top, "M1").insert(pya.DPath([pya.DPoint(*p) for p in points], 1.8, .9, .9))

    def look(self, top):
        """The choices at both ends of M1 and of M2 from left to right, and the rules in the report."""
        state = self.state(top)
        return [set(state.choices("M1", self.at(top, x))) for x in (-2, 2, 10, 14)], {v.rule for v in state.report()}

    def test_one_end_decides(self):
        both = {"Y", "GND"}
        top = self.layout()
        self.assertEqual(self.look(top)[0], [both] * 4)
        labels = sorted(a.label for a in self.state(top).anchors if a.label.startswith("M1"))
        for x, net, rest in ((-2, "Y", "GND"), (-2, "GND", "Y"), (2, "Y", "GND"), (2, "GND", "Y")):
            with self.subTest(x=x, net=net):
                pad = (30, 19) if net == "Y" else (-20, -10)
                shape = self.wire(top, (x, 0), (x, pad[1]), pad)
                left, right = ({net}, {rest}) if x < 0 else ({rest}, {net})
                self.assertEqual(self.look(top)[0], [left, right, both, both])
                self.assertNotIn("SHORT", self.look(top)[1])
                state = self.state(top)
                self.assertEqual(sorted(a.label for a in state.anchors if a.label.startswith("M1")), labels)
                # Each name is the pin of the schematic that this end now is.
                self.assertEqual({a.net for a in state.anchors if a.label == "M1.S"}, {"GND"})
                self.assertEqual({a.net for a in state.anchors if a.label == "M1.D"}, {"Y"})
                second = self.wire(top, (0 - x, 0), (0 - x, pad[1]), pad)
                self.assertIn("SHORT", self.look(top)[1])  # One net at both ends.
                second.delete()
                shape.delete()
                self.assertEqual(self.look(top)[0], [both] * 4)

    def test_order_of_wires(self):
        """M1 and M2 share a net, one goes to GND and one to Y. All orders of drawing and erasing go through the same states."""
        parts = dict(shared=[(2, 0), (10, 0)], ground=[(2, 0), (2, -10), (-20, -10)], out=[(14, 0), (14, 19), (30, 19)],
                     last=[(-2, 0), (-2, 19), (14, 19)])
        seen = {}
        for order in permutations(parts):
            top, drawn = self.layout(), {}
            for name in order:
                drawn[name] = self.wire(top, *parts[name])
                key = frozenset(drawn)
                self.assertEqual(seen.setdefault(key, self.look(top)), self.look(top), order)
                self.assertNotIn("SHORT", self.look(top)[1])
            for name in order:
                drawn.pop(name).delete()
                self.assertEqual(seen.setdefault(frozenset(drawn), self.look(top)), self.look(top), order)
        self.assertEqual(len(seen), 16)
        self.assertEqual(seen[frozenset(parts)][0], [{"Y"}, {"GND"}, {"GND"}, {"Y"}])

    def test_other_nets(self):
        """A gate, another net and a hand-drawn device with reviewed terminals stay as strict as before."""
        for x in (-2, 2):
            top = self.layout()
            self.wire(top, (x, 0), (x, 9), (-10, 9))
            self.assertIn("SHORT", self.look(top)[1])
        top = self.layout()
        anchors = [Anchor(*a) for a in schematic.anchors(top, self.project)]
        anchors = [a._replace(other="") if a.label.startswith("M1.") else a for a in anchors]
        self.wire(top, (2, 0), (2, -10), (-20, -10))
        self.assertIn("SHORT", {v.rule for v in Physical(top, anchors).report()})
        self.assertNotIn("SHORT", self.look(top)[1])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Terminal swap failed")
