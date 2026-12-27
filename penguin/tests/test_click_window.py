# SPDX-License-Identifier: GPL-3.0-or-later
"""The check around a drawing never reports what the check of the whole layout does not."""
from collections import Counter
import os
from pathlib import Path
import random
import unittest
from unittest.mock import patch

import pya
from penguin import click_window, editor, schematic, stock_delete, stock_draw, verify

B, P, T = pya.Box, pya.Point, pya.Trans
CELLS = Path(os.environ["PDK_ROOT"]) / "TR-1um/STDLIB/LogicCells/gds/DFFS.gds"
LAYERS = ("M1", "M1", "M2", "M2", "V1", "CO", "GC", "AN", "AP", "WN", "AR", "AC", "GR", "ESD")


class ClickWindowTest(unittest.TestCase):
    def setUp(self):
        window = pya.MainWindow.instance()
        self.cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view, self.layout = window.current_view(), self.cv.layout()
        self.project = None

    def root(self, cell=None):
        self.top = self.cv.cell = cell or self.layout.create_cell("TOP")

    def add(self, net, box, layer="M1"):
        shape = self.top.shapes(self.layout.layer(*editor.LAYERS[layer])).insert(box)
        if net:
            shape.set_property(editor.NET, editor.PREFIX + net)

    def attach(self, **options):
        self.ed = editor.Editor(self.view, self.top, self.project, **options)
        self.addCleanup(self.ed.close)

    def compare(self, layer, *shapes):
        """Local and complete result for the same shapes. They must agree."""
        self.assertTrue(stock_delete.ready(self.ed))
        container = pya.Shapes()
        added = [container.insert(s) for s in shapes]
        index = self.layout.layer(*editor.LAYERS[layer])
        local = click_window.faults(self.ed, layer, added)
        full, _ = stock_delete.shape_faults(
            self.ed, lambda top: stock_draw._apply(self.ed, top, layer, index, [], added), preview=False)
        full = [v for v in full if v.rule not in self.ed.base.process.remote_rules]
        where = layer, [str(s) for s in shapes], self.ed.mode
        if local:
            # The same violations with the same text, place and edges.
            self.assertEqual(Counter(local) - Counter(full), Counter(), where)
            self.assertEqual(local[0], full[0], where)
        return local, full

    def fuzz(self, seed, count, field, least, layers=LAYERS):
        rng, tally = random.Random(seed), Counter()
        original = verify.revision(self.top)
        for i in range(count):
            self.ed.mode = editor.MODES[i % 7 % 3]  # Mostly, but not always, with all rules.
            layer = rng.choice(layers)
            x, y = (rng.randrange(a // 50, b // 50) * 50 for a, b in ((field.left, field.right), (field.bottom, field.top)))
            if i % 3 == 0:
                points = [P(x, y)]
                for k in range(rng.randrange(1, 4)):
                    step = rng.randrange(-200, 200) * 50
                    points.append(points[-1] + (pya.Vector(step, 0) if k % 2 else pya.Vector(0, step)))
                shape = pya.Path(points, rng.choice((1000, 1800, 2000, 3000, 12000)))
            else:
                size = rng.choice((1000, 1400, 1800, 4000, 12000, 50000))
                shape = B(x, y, x + size, y + rng.choice((size, 1000, 1400, 6000)))
            if not (shape.polygon() if isinstance(shape, pya.Path) else shape).area():
                continue
            local, full = self.compare(layer, shape)
            tally[bool(local), bool(full)] += 1
        self.assertEqual(verify.revision(self.top), original)
        self.assertEqual(tally[True, False], 0)
        print(f"local={tally[True, True]} whole layout={tally[False, True]} legal={tally[False, False]}", flush=True)
        self.assertGreater(tally[False, False], 0)
        # Fast is the rule and not the exception.
        self.assertGreater(tally[True, True], least * tally[False, True])

    def cells(self):
        self.root()
        self.layout.read(str(CELLS))
        child = self.layout.cell("DFFS")
        for i in range(4):
            self.top.insert(pya.CellInstArray(child.cell_index(), T(0, bool(i % 2), 130000 * (i % 2), 160000 * (i // 2))))

    def test_random_edits_on_cells(self):
        self.cells()
        box = self.top.bbox()
        for i, y in enumerate(range(box.bottom, box.top, 23000)):
            self.add(("A", "Y", "")[i % 3], B(box.left - 20000, y, box.right, y + 3000), "M2")
            self.add(("A", "Y", "")[i % 3], B(box.left - 20000, y, box.left - 10000, y + 3000))
        self.attach()
        self.fuzz(18501, 200, box.enlarged(20000), 1)
        # Turn wells into those of a resistor or capacitor.
        self.fuzz(29501, 150, box.enlarged(20000), 0, ("WN", "AR", "AC", "GC", "AN"))

    def test_random_edits_on_wires(self):
        """Contacts, vias, poly, holes, equal names far away, and violations that exist already."""
        self.root()
        rng = random.Random(18502)
        for i in range(60):
            x, y = 14000 * (i % 10), 14000 * (i // 10)
            net = rng.choice(("A", "B", "C", ""))
            self.add(net, B(x, y, x + 9000, y + 4000))
            if i % 2:
                self.add("", B(x + 1300, y + 1300, x + 2700, y + 2700), "V1")
                self.add("", B(x, y, x + 4000, y + 10000), "M2")
            elif i % 4:
                self.add("", B(x + 1500, y + 1500, x + 2500, y + 2500), "CO")
                self.add("", B(x, y, x + 4000, y + 10000), "GC")
        self.add("A", B(24000, 1000, 25000, 40000))  # Too narrow, and too close to others.
        ring = pya.Region(B(-20000, -20000, 160000, 100000)) - pya.Region(B(-14000, -14000, 154000, 94000))
        editor.put(self.top, "B", {"M1": ring})
        self.attach()
        self.fuzz(18503, 260, B(-22000, -22000, 162000, 102000), 1)

    def test_random_edits_on_a_schematic(self):
        self.project = schematic.read(Path(os.environ["PDK_ROOT"]) / "TR-1um" / editor.PROCESS.demo_schematic)
        self.root(self.layout.create_cell(self.project["cell"]))
        schematic.apply(self.top, self.project)
        self.attach()
        self.fuzz(18504, 120, self.top.bbox().enlarged(5000), 1, ("M1", "M1", *LAYERS))
        # The user has been warned about every device and may change it now.
        self.ed.warned.update(self.ed.base.bodies.keys.values())
        self.fuzz(18505, 80, self.top.bbox().enlarged(5000), 1, ("M1", "CO", "AN", "AP", "GC"))

    def pair(self):
        """Two wires. Joining them is refused near them."""
        self.root()
        self.add("A", B(0, 0, 4000, 4000))
        self.add("B", B(20000, 0, 24000, 4000))

    BRIDGE, CLOSE, CLEAR = B(4000, 1000, 20000, 3000), B(4000, 1000, 18650, 3000), B(4000, 1000, 18600, 3000)

    def bridge(self):
        shapes = pya.Shapes()
        return click_window.faults(self.ed, "M1", [shapes.insert(self.BRIDGE)])

    def test_plain_wires(self):
        self.pair()
        self.attach()
        for mode in editor.MODES:
            self.ed.mode = mode
            for shape, rule in ((self.BRIDGE, "SHORT"), (self.CLOSE, "M1.S1"), (self.CLEAR, None)):
                local, full = self.compare("M1", shape)
                expected = [rule] if rule == "SHORT" or rule and mode == "Enforce" else []
                self.assertEqual([v.rule for v in local], expected)
                self.assertEqual(local, full)

    def only_whole(self, layer="M1", shape=None):
        """The complete check decides, although the wires look the same."""
        local, full = self.compare(layer, shape or self.BRIDGE)
        self.assertEqual(local, [])
        return full

    def test_process_can_require_the_whole_layout(self):
        self.pair()
        self.attach()
        self.assertEqual([v.rule for v in self.bridge()], ["SHORT"])
        with patch.object(self.ed.base.process, "click_context", return_value=None):
            self.assertEqual([v.rule for v in self.only_whole()], ["SHORT"])

    def test_joined_far_away(self):
        """The same two wires are one shorted net already, through a path around."""
        self.pair()
        self.add("", B(1000, 4000, 3000, 90000))
        self.add("", B(1000, 88000, 23000, 90000))
        self.add("", B(21000, 4000, 23000, 90000))
        self.attach()
        self.assertEqual(self.only_whole(), [])

    def test_conditions_for_the_whole_layout(self):
        def pad():
            self.add("", B(-90000, -90000, -10000, -10000), "PO")
            self.add("A", B(-95000, -95000, 4000, 0))

        def die():
            ring = pya.Region(B(-400000, -400000, 400000, 400000)) - pya.Region(B(-390000, -390000, 390000, 390000))
            self.top.shapes(self.layout.layer(*editor.LAYERS["SCRB"])).insert(ring)

        def label():
            self.top.shapes(self.layout.layer(*editor.LABELS["M1"])).insert(pya.Text("C", T(12000, 2000)))

        for change in (pad, die, label):
            with self.subTest(change=change.__name__):
                self.pair()
                change()
                self.attach()
                self.assertIn("SHORT", [v.rule for v in self.only_whole()])
                self.ed.close()
                self.layout.clear_layer(self.layout.layer(*editor.LAYERS["M1"]))

    def test_changed_layout_and_child(self):
        self.pair()
        self.attach()
        self.ed.invalidate()
        self.assertEqual(self.bridge(), [])
        self.ed.refresh()
        self.assertTrue(self.bridge())
        with patch.object(self.ed, "parent", self.ed):
            self.assertEqual(self.bridge(), [])
        with patch.object(click_window, "LIMIT", 1):
            self.assertEqual(self.bridge(), [])

    def test_resistors(self):
        """A valid resistor activates the contact rules on another one far away."""
        self.root()
        self.add("", B(0, 0, 40000, 6000), "GR")
        self.attach()
        bad = B(1000, 100, 2000, 1100)
        local, full = self.compare("CO", bad)
        self.assertTrue(local)
        self.assertEqual(local, full)
        self.add("", B(300000, 0, 340000, 6000), "GR")
        self.ed.refresh()
        self.assertTrue(self.only_whole("CO", bad))
        self.assertTrue(self.only_whole("GR", B(38000, 0, 42010, 6000)))
        # Metal above does not change a resistor.
        self.assertTrue(self.compare("M1", B(1000, 0, 2000, 9000))[0])

    def test_new_gate_cuts_diffusion(self):
        """Its contact is far away. The metal keeps its net, whichever piece is drawn over."""
        self.root()
        self.add("", B(0, 0, 90000, 6000), "AN")
        self.add("", B(2000, 2500, 3000, 3500), "CO")
        self.add("A", B(1000, 1500, 4000, 4500))
        self.attach()
        for x in range(0, 90000, 15000):
            self.only_whole("GC", B(x + 5000, -4000, x + 7000, 10000))

    def test_cut_diffusion(self):
        """Source and drain are apart only because of a gate far from the drawing."""
        self.root()
        self.add("", B(0, 0, 90000, 6000), "AN")
        self.add("", B(44000, -4000, 46000, 10000), "GC")
        for x, net in ((2000, "A"), (86000, "B")):
            self.add("", B(x, 2500, x + 1000, 3500), "CO")
            self.add(net, B(x - 1000, 1500, x + 2000, 4500))
        self.attach()
        cut = B(20000, 2500, 21000, 3500)
        for net, expected in (("A", False), ("B", True)):
            self.add(net, B(19000, 1500, 22000, 4500))
            self.ed.refresh()
            local, full = self.compare("CO", cut)
            self.assertEqual("SHORT" in [v.rule for v in full], expected)
            self.assertEqual("SHORT" in [v.rule for v in local], expected)
            shapes = self.top.shapes(self.layout.layer(*editor.LAYERS["M1"]))
            next(s for s in shapes.each() if s.bbox().left == 19000).delete()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ClickWindowTest)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Click window tests failed")
