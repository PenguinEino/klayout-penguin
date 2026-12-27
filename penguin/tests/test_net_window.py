# SPDX-License-Identifier: GPL-3.0-or-later
"""Trials on the touched nets must agree with a trial on the whole layout."""
from collections import Counter
import os
from pathlib import Path
import random
import unittest

import pya
from penguin import editor, net_window, schematic, stock_move

B, P, Poly = pya.Box, pya.Point, pya.Polygon
ROOT = Path(os.environ["PDK_ROOT"]) / "TR-1um"
SEED = int(os.environ.get("NET_WINDOW_SEED", 185))
ROUNDS = int(os.environ.get("NET_WINDOW_ROUNDS", 1))


class NetWindowTest(unittest.TestCase):
    def open(self):
        self.window = pya.MainWindow.instance()
        cv = self.window.create_layout("TR-1um", 1)
        self.addCleanup(self.window.close_current_view)
        self.layout, self.view = cv.layout(), self.window.current_view()
        self.top = self.layout.create_cell("NETS")
        cv.cell = self.top

    def attach(self, project=None):
        self.ed = editor.Editor(self.view, self.top, project)
        self.addCleanup(self.ed.close)
        self.move = stock_move.MoveSession(self.ed)
        self.addCleanup(self.move.close)
        self.used = self.whole = 0
        self.rules = Counter()

    def add(self, net, geometry, layer="M1"):
        shape = self.top.shapes(self.layout.layer(*editor.LAYERS[layer])).insert(geometry)
        if net:
            shape.set_property(editor.NET, editor.PREFIX + net)
        return shape

    def key(self, layer, shape):
        return layer, shape.polygon.dup(), shape.prop_id, hash(shape)

    def compare(self, changes, local=None):
        changes = {k: Poly(v) if isinstance(v, B) else v for k, v in changes.items()}
        near = net_window.trial(self.ed, changes)
        if near is not None:
            try:
                before, current, wires = near
                actual = self.move._compare(before, current, wires)
            except net_window.Unproven:
                near = None
        if local is not None:
            self.assertEqual(near is not None, local)
        if near is None:
            self.whole += 1
            return None
        self.used += 1
        reference = self.reference(changes)
        note = [(k[0], str(k[1]), str(v)) for k, v in changes.items()], self.ed.mode
        extra, lost = Counter(actual) - Counter(reference), Counter(reference) - Counter(actual)
        self.assertFalse(extra or lost, (note, "only local", [str(v) for v in extra], "only whole", [str(v) for v in lost]))
        self.assertEqual([v.rule for v in actual], [v.rule for v in reference], note)
        self.assertEqual(actual[:1], reference[:1], note)
        self.rules.update({v.rule for v in actual} or {"clean"})
        return actual

    def reference(self, changes):
        """The complete trial, with the ordinary extraction of both states."""
        trial = net_window.trial
        net_window.trial = lambda *args: None
        try:
            return self.move._evaluate_full(changes)
        finally:
            net_window.trial = trial

    def shapes(self):
        result = []
        for layer in ("M1", "V1", "M2", "CO"):
            index = self.layout.find_layer(*editor.LAYERS[layer])
            if index is not None:
                result += [(layer, s) for s in self.top.shapes(index).each()
                           if s.is_box() or s.is_polygon() or s.is_path()]
        return result

    def propose(self, rng, shape):
        """Move, or drag one edge, by a distance of the order of the rules."""
        def step():
            return rng.choice((-1, 1)) * rng.choice((50, 200, 600, 1000, 1400, 2000, 4000, 9000, 20000))
        poly = shape.polygon
        if not shape.is_box() or rng.random() < .5:
            return poly.moved(rng.choice((0, step())), rng.choice((0, step())))
        b = poly.bbox()
        sides = [b.left, b.bottom, b.right, b.top]
        sides[rng.randrange(4)] += step()
        return Poly(B(*sides))

    def fuzz(self, count, *, commit=.15):
        rng = random.Random(SEED)
        for i in range(count * ROUNDS):
            self.ed.mode = editor.MODES[i % len(editor.MODES)] if i % 4 == 0 else "Enforce"
            shapes = self.shapes()
            chosen = rng.sample(shapes, min(len(shapes), rng.choice((1, 1, 1, 2, 3))))
            changes = {self.key(layer, s): self.propose(rng, s) for layer, s in chosen}
            faults = self.compare(changes)
            if faults == [] and rng.random() < commit * 3:
                # Go on from the edited layout.
                self.ed.protect = False
                self.view.transaction("Fuzz")
                for (layer, s), new in zip(chosen, changes.values()):
                    s.polygon = new
                self.view.commit()
                self.ed.protect = True
                self.ed.refresh()

    def test_metal_and_vias(self):
        """Loops, islands, tagged and bare wires, equal names on separate wires."""
        self.open()
        rng = random.Random(SEED)
        for i in range(7):
            for j in range(4):
                x, y = 9000 * i, 9000 * j
                net = rng.choice(("A", "B", "C", "", ""))
                self.add(net, B(x, y, x + rng.choice((4000, 9000, 14000)), y + 4000))
                if rng.random() < .6:
                    self.add("", B(x + 1300, y + 1300, x + 2700, y + 2700), "V1")
                    self.add(rng.choice(("", "", "D")), B(x, y, x + 4000, y + rng.choice((4000, 13000))), "M2")
        self.top.shapes(self.layout.layer(*editor.LABELS["M1"])).insert(pya.Text("E", 9500, 500))
        self.attach()
        self.fuzz(120)
        self.assertGreater(self.used, 100)
        for rule in ("SHORT", "UNKNOWN", "M1.S1", "V1.M1", "clean"):
            self.assertGreater(self.rules[rule], 0, self.rules)

    def test_library_cell(self):
        """Contacts, diffusion, gates and taps of a real standard cell, drawn flat."""
        self.open()
        self.layout.read(str(ROOT / "STDLIB/LogicCells/gds/DFFS.gds"))
        cell = self.layout.cell("DFFS")
        cell.flatten(-1, True)
        for i in self.layout.layer_indices():
            self.top.shapes(i).insert(cell.shapes(i))
        self.attach()
        self.fuzz(50, commit=.05)
        self.assertGreater(self.used, 40)
        self.assertGreater(self.rules["CO.Z3"] + self.rules["GC.ANT"] + self.rules["M1.CO"], 0, self.rules)

    def test_move_beside_split_electrode(self):
        """Moving metal leaves both sets of AC checks alone, even when they disagree."""
        for active in (False, True):
            with self.subTest(active=active):
                self.open()
                if active:
                    self.add("", B(25000, 25000, 55000, 55000), "AC")
                leg = self.add("", B(0, 10000, 72200, 12200), "GC")
                self.add("", B(70000, 12200, 72200, 70000), "GC")
                source = self.add("A", B(0, 0, 6000, 4000))
                self.add("B", B(10000, 0, 16000, 4000))
                self.attach()
                self.ed.mode = "Enforce"
                for left, bad_left in ((0, 0), (2000, 3000)):  # drag the right edge, then move the box
                    key = self.key("M1", source)
                    self.assertFalse(self.compare({key: B(left, 0, 8000, 4000)}, local=True))
                    faults = self.compare({key: B(bad_left, 0, 9000, 4000)}, local=True)
                    self.assertIn("M1.S1", [v.rule for v in faults])
                # Even if local checks cover GC, the merged part does not know the original partition.
                self.ed.base.process.local_layers |= {"GC"}
                self.compare({self.key("GC", leg): leg.bbox().moved(50, 0)}, local=False)
                self.doCleanups()

    def test_schematic(self):
        """Bound devices and ports. Cutting a gate wire loses its discharge path."""
        self.open()
        project = schematic.read(ROOT / editor.PROCESS.demo_schematic)
        schematic.apply(self.top, project)
        self.attach(project)
        rng = random.Random(SEED)
        # Run a stub from every terminal, so that wires reach the devices.
        self.ed.protect = False
        self.view.transaction("Wires")
        for a in self.ed.base.anchors:
            if a.layer == "M1" and a.label != "wire":
                x, y = a.point.x // 50 * 50, a.point.y // 50 * 50
                self.add(a.net, B(x - 1000, y - 1000, x + rng.choice((1000, 9000)), y + 1000))
        self.view.commit()
        self.ed.protect = True
        self.ed.refresh()
        self.fuzz(70)
        self.assertGreater(self.used, 40)

    def test_confirmed_device_change_reads_the_whole_layout(self):
        """Only the complete trial marks the devices whose change is confirmed."""
        self.open()
        project = schematic.read(ROOT / editor.PROCESS.demo_schematic)
        schematic.apply(self.top, project)
        wire = self.add("A", B(200000, 0, 205000, 8000))
        cut = self.add("", B(202000, 3000, 203000, 4000), "CO")
        self.attach(project)
        contact = {self.key("CO", cut): B(202500, 3000, 203500, 4000)}
        metal = {self.key("M1", wire): B(201000, 0, 206000, 8000)}
        self.compare(contact, local=True)
        self.ed.warned.add(next(iter(self.ed.base.bodies.keys.values())))
        self.compare(contact, local=False)
        self.compare(metal, local=True)

    def test_poly_without_a_net(self):
        """Such poly may wait for its wire, unless a device mask lies below it."""
        self.open()
        rng = random.Random(SEED)
        for i in range(24):
            x, y = 16000 * (i % 6), 24000 * (i // 6)
            self.add("", B(x, y, x + 3000, y + 12000), "GC")
            self.add(rng.choice(("", "", "A", "B")), B(x, y, x + 3000, y + 3000))
            self.add("", B(x + 1000, y + 1000, x + 2000, y + 2000), "CO")
            mask = ("", "", "AN", "AP", "AC", "GR", "AR")[i % 7]
            if mask:
                y += rng.choice((6000, 14000))
                self.add("", B(x - 2000, y, x + 6000, y + 4000), mask)
                if rng.random() < .5:
                    self.add("", B(x + 4000, y + 1000, x + 5000, y + 2000), "CO")
                    self.add("", B(x + 3500, y, x + 5500, y + 3000))
        self.attach()
        self.fuzz(120)
        self.assertGreater(self.used, 60)  # Contacts on a resistor need the whole layout.
        self.assertGreater(self.rules["GA.CO"] + self.rules["GC.ANT"], 0, self.rules)

    def test_antenna_bridge_uses_declared_contact_layer(self):
        self.open()
        self.add("", B(-2000, -2000, 42000, 2000), "GR")
        for net, x in (("G", 0), ("R", 40000)):
            self.add(net, B(x - 1500, -1500, x + 1500, 1500))
        self.attach()
        base = self.ed.base
        self.assertEqual(net_window._bridges(base)[0][2], set())  # No CO.
        # Synthetic rule with terminals directly on metal.
        base.process.antenna_bridges = (("GR", "M1"),)
        ends = {base._cluster("M1", P(x, 0)) for x in (0, 40000)}
        self.assertEqual(len(ends), 2)
        self.assertEqual(net_window._bridges(base)[0][2], ends)

    def test_resistor_joins_the_antenna_check(self):
        """A gate can discharge through a resistor that separates two nets."""
        self.open()
        for net, x in (("G", 0), ("R", 40000)):
            self.add(net, B(x - 1500, -1500, x + 1500, 1500))
            self.add("", B(x - 500, -500, x + 500, 500), "CO")
        self.add("", B(-2000, -2000, 42000, 2000), "GR")
        # The gate hangs on G. Only R reaches diffusion.
        self.add("", B(-1500, -1500, 1500, 21500))
        self.add("", B(-500, 19500, 500, 20500), "CO")
        self.add("", B(-1500, 18500, 1500, 30000), "GC")
        wire = self.add("", B(38500, -1500, 41500, 21500))
        self.add("", B(39500, 19500, 40500, 20500), "CO")
        self.add("", B(38000, 18000, 42000, 22000), "AN")
        self.attach()
        self.assertNotIn("GC.ANT", {v.rule for v in self.ed.base.report(True)})
        # Contacts decide whether there is a resistor at all.
        cut = next(s for layer, s in self.shapes() if layer == "CO" and s.bbox().left == 39500 and s.bbox().bottom < 0)
        self.compare({self.key("CO", cut): B(39500, 500, 40500, 1500)}, local=False)
        source = self.key("M1", wire)
        faults = self.compare({source: B(38500, -1500, 41500, 15000)}, local=True)
        self.assertIn("GC.ANT", {v.rule for v in faults})
        self.assertNotIn("GC.ANT", {v.rule for v in self.compare({source: B(38500, -1500, 41500, 22000)}, local=True)})

    def test_far_pad_and_near_pad(self):
        self.open()
        self.add("", B(0, 0, 80000, 80000), "PO")
        self.add("", B(5000, 5000, 75000, 75000), "V1")
        for layer in ("M1", "M2"):
            self.add("PAD", B(-15000, -15000, 95000, 95000), layer)
        far = self.add("A", B(300000, 0, 305000, 8000))
        near = self.add("A", B(120000, 0, 125000, 8000))
        self.attach()
        self.compare({self.key("M1", far): B(301000, 0, 306000, 8000)}, local=True)
        self.compare({self.key("M1", near): B(105000, 0, 110000, 8000)}, local=False)

    def test_scribe_ring(self):
        self.open()
        ring = Poly(B(-60000, -60000, 160000, 160000))
        ring.insert_hole(B(-50000, -50000, 150000, 150000))
        self.add("", ring, "SCRB")
        wire = self.add("A", B(0, 0, 5000, 8000))
        self.attach()
        source = self.key("M1", wire)
        self.assertEqual(self.compare({source: B(-49000, 0, -44000, 8000)}, local=True), [])
        self.assertTrue(self.compare({source: B(-58000, 0, -47000, 8000)}, local=True))

if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    loader.testNamePatterns = [f"*{name}*" for name in os.environ.get("NET_WINDOW_TESTS", "").split()] or None
    suite = loader.loadTestsFromTestCase(NetWindowTest)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Net window tests failed")
