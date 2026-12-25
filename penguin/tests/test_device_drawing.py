# SPDX-License-Identifier: GPL-3.0-or-later
"""Hand drawing on every device layer: live verdict, commit and extra devices.

test_device_rules compares the full local report with the official deck at
the same boundaries. Here each shape of those devices is drawn last, and the
live check must find exactly what the full report then adds.
"""
from collections import Counter
from pathlib import Path
import sys
import tempfile
import unittest

import pya

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
from test_click_veto import ClickVeto, gui, panel
from test_device_rules import cases, pads, small_pads
from test_well_rules import physical
from penguin import device_edit, editor, schematic, wording
from penguin.physical import LAYERS

B, R, T = pya.Box, pya.Region, pya.Trans
# These follow wires through the whole layout. Only the full report has them.
WHOLE = {"GC.R2", "GC.ANT", "GA.CO", "OPEN", "SHORT", "UNKNOWN", "MISSING"}


class LiveRules(unittest.TestCase):
    def test_same_as_full_report(self):
        different, drawn = [], Counter()
        for d in (-50, 0, 50):
            for name, shapes, *_ in (*cases(d), *pads(d), *small_pads(d)):
                shapes = list(shapes)
                after = physical(shapes).report(True)
                for i, (layer, shape) in enumerate(shapes):
                    if d < 0 and i % 2:
                        continue
                    before = physical(shapes[:i] + shapes[i+1:])
                    old, added = Counter(before.report(True)), set()
                    for v in after:
                        if old[v]:
                            old[v] -= 1
                        else:
                            added.add(v.rule)
                    live = {v.rule for v in before.local_drc({layer: R(shape)})}
                    drawn[layer] += 1
                    if live - WHOLE != added - WHOLE:
                        different.append((d, name, layer, live ^ added))
        self.assertLessEqual({"AN", "AP", "AR", "AC", "GR", "GC", "WN", "ESD", "PO", "CO", "V1"}, drawn.keys())
        # A pad cut 80 µm from the drawn metal is found at commit only.
        self.assertEqual(different, [(-50, "near", "M1", {"ER1811", "ER1812"})])


class Commit(unittest.TestCase):
    def setUp(self):
        self.window = pya.MainWindow.instance()
        cv = self.window.create_layout("TR-1um", 1)
        self.addCleanup(self.window.close_current_view)
        self.layout = cv.layout()
        self.top = self.layout.create_cell("TOP")
        cv.cell = self.top
        self.view = self.window.current_view()

    def protect(self, spec=None):
        self.ed = editor.Editor(self.view, self.top, spec)
        self.addCleanup(self.ed.close)

    def layer(self, name):
        return self.top.shapes(self.layout.layer(*LAYERS[name]))

    def draw(self, *shapes, reject=None):
        self.ed.refresh()
        self.ed.rejected = ""
        state = lambda: {k: sorted(map(str, self.layer(k).each())) for k in LAYERS}
        before = state()
        self.view.transaction("Draw")
        for name, shape in shapes:
            self.layer(name).insert(shape)
        self.view.commit()
        if reject is None:
            self.assertEqual(self.ed.rejected, "")
        else:
            self.assertIn(reject, self.ed.rejected)
            self.assertEqual(state(), before)
        self.ed.refresh()

    def rules(self):
        return {v.rule for v in self.ed.issues}

    def test_legal_and_violating_on_each_layer(self):
        """The rule at each limit is in test_device_rules, against the deck."""
        for layer, setup, good, bad, rule in (
                ("AN", [("AP", B(0, 0, 5000, 5000))], B(7800, 0, 12000, 5000), B(7750, 0, 12000, 5000), "DN.AP"),
                ("AP", [("AN", B(0, 0, 5000, 5000))], B(7800, 0, 12000, 5000), B(7750, 0, 12000, 5000), "DN.AP"),
                ("WN", [("WN", B(0, 0, 20000, 20000))], B(32000, 0, 50000, 20000), B(31950, 0, 50000, 20000), "WN.S7"),
                ("GR", [("AN", B(0, 0, 5000, 5000))], B(7800, 0, 30000, 4000), B(7750, 0, 30000, 4000), "GR.AN"),
                ("AC", [("WN", B(0, 0, 80000, 80000))], B(20000, 20000, 50000, 50000), B(20000, 20000, 48450, 50000),
                 "AC.W1"),
                ("PO", [], B(0, 0, 10000, 10000), B(0, 0, 9950, 10000), "PO.W1"),
                ("ESD", [], B(0, 0, 10000, 10000), B(0, 0, 10010, 10000), None),
                ("PTECT", [("AN", B(0, 0, 5000, 5000))], B(6000, 0, 9000, 5000), B(4000, 0, 9000, 5000), "ERR00")):
            with self.subTest(layer=layer):
                for name in LAYERS:
                    self.layer(name).clear()
                for name, box in setup:
                    self.layer(name).insert(box)
                if not hasattr(self, "ed"):
                    self.protect()
                self.ed.mode = "Enforce"
                live, _ = device_edit.check(editor.snapshot(self.top, None), layer, R(good), True)
                self.assertEqual([v.rule for v in live if not v.later], [])
                if rule:
                    live, _ = device_edit.check(editor.snapshot(self.top, None), layer, R(bad), True)
                    self.assertIn(rule, [v.rule for v in live if not v.later])
                    self.draw((layer, bad), reject=rule)
                    self.ed.mode = "Notify"
                    self.draw((layer, bad))
                    self.assertIn(rule, self.rules())
                    self.window.cm_undo()
                    self.ed.refresh()
                    self.ed.mode = "Enforce"
                self.draw((layer, good))

    def test_transistor_step_by_step(self):
        """Every step is legal. What is still missing stays in the list."""
        self.protect()
        # 3.4 µm of diffusion is less than a diode needs, until the gate comes.
        self.draw(("AN", B(0, 0, 6600, 3400)))
        self.assertIn("DN.W1", self.rules())
        self.layer("M1").insert(B(2000, -6300, 4600, -3700))
        self.top.shapes(self.layout.layer(*editor.LABELS["M1"])).insert(pya.Text("G", 3300, -5000))
        self.draw(("CO", B(2800, -5500, 3800, -4500)))
        self.assertIn("CO.Z1", self.rules())
        self.draw(("GC", pya.Polygon([pya.Point(*p) for p in (
            (2000, -6300), (2000, -3700), (2800, -3700), (2800, 5800), (3800, 5800), (3800, -3700),
            (4600, -3700), (4600, -6300))])))
        self.assertNotIn("DN.W1", self.rules())
        self.assertEqual(self.ed.notices, [], "no schematic to compare with")
        # Undo passes through the unfinished states again.
        for _ in range(3):
            self.window.cm_undo()
            self.assertEqual(self.ed.rejected, "")

    def test_shorts_through_diffusion_and_wells(self):
        for x, net in ((0, "A"), (30000, "B")):
            editor.put(self.top, net, {"M1": R(B(x, 0, x+2600, 2600))})
            self.layer("CO").insert(B(x+800, 800, x+1800, 1800))
            self.layer("AN").insert(B(x, 0, x+2600, 2600))
        self.protect()
        bridge = B(0, 0, 32600, 2600)
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                self.ed.mode = mode
                live, _ = device_edit.check(self.ed.base, "AN", R(bridge), False)
                self.assertEqual([v.nets for v in live if v.rule == "SHORT"], [("A", "B")])
                self.draw(("AN", bridge), reject="Short: A, B")

    def linked(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        spec = schematic.read(examples.make(folder.name)["inv"])
        self.top.name = spec["cell"]
        schematic.apply(self.top, spec)
        self.protect(spec)
        self.addCleanup(setattr, wording, "language", wording.language)
        wording.language = "en"

    def test_extra_device_beside_the_schematic(self):
        self.linked()
        self.assertEqual(self.ed.notices, [])
        device = B(-200000, 0, -193400, 6600)
        live, note = device_edit.check(self.ed.base, "GR", R(B(-200000, 0, -170000, 4000)), True)
        self.assertIn("Not in the schematic · Poly resistor", note)
        self.draw(("AN", device))
        self.assertEqual([v.layer for v in self.ed.notices], ["AN"])
        self.assertIn("Not in the schematic · Diode", self.ed.notices[0].message)
        wording.language = "ja"
        self.ed.refresh()
        self.assertIn("回路図にない素子 · ダイオード", self.ed.notices[0].message)
        self.window.cm_undo()
        self.ed.refresh()
        self.assertEqual(self.ed.notices, [])

    def test_schematic_device_is_named(self):
        self.linked()
        nmos = next(e for e in self.ed.base.bodies._placed if "WN" not in self.ed.base.bodies.body(e))
        active = self.ed.base.bodies.body(nmos)["AN"].bbox()
        gate = B(active.left, active.center().y-500, active.right, active.center().y+500)
        for mode in editor.MODES:
            self.ed.mode = mode
            for layer, box in (("AN", active.enlarged(1000)), ("GC", gate), ("WN", active.enlarged(20000))):
                with self.subTest(mode=mode, layer=layer):
                    live, _ = device_edit.check(self.ed.base, layer, R(box), False)
                    self.assertIn(nmos[0], next(v.message for v in live if v.rule == "DEVICE"))
                    self.ed.warned.clear()
                    self.draw((layer, box), reject="")
                    self.assertNotEqual(self.ed.rejected, "")
        # Wires over the devices are not a change.
        self.assertEqual(device_edit.faults(self.ed.base.bodies, "PTECT", R(active)), [])

    def test_moving_shapes_with_a_device(self):
        self.linked()
        self.draw(("AN", B(-200000, 0, -193400, 6600)))
        self.view.transaction("Move both")
        next(self.top.each_inst()).transform(T(0, 100000))
        next(self.layer("AN").each()).transform(T(0, 100000))
        self.view.commit()
        self.assertEqual(self.ed.rejected, "")


class DeviceClicks(ClickVeto):
    """The click that already fixes a violation, on a device layer."""

    def test_box_start_beside_other_diffusion(self):
        self.top.shapes(self.top.layout().layer(*LAYERS["AN"])).insert(B(-3000, -3000, 3000, 3000))
        self.top.layout().layer(*LAYERS["AP"])
        self.view.add_missing_layers()
        gui.settle()
        panel.tick()
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != LAYERS["AP"]:
            node.next()
        self.view.current_layer = node
        panel.mode.currentText = "Enforce"
        panel.snap.checked = False
        self.mode("box")
        self.before = self.content()
        self.refuse((5, 0), "AP.AN")
        self.accept((7, 0))
        self.mouse(12, 5)
        self.assertNotIn("Rejected", panel.status.text)
        self.assertEqual(self.top.shapes(self.top.layout().layer(*LAYERS["AP"])).size(), 1)


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(map(loader.loadTestsFromTestCase, (LiveRules, Commit)))
    suite.addTest(DeviceClicks("test_box_start_beside_other_diffusion"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device drawing checks failed")
