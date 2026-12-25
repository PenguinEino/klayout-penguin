# SPDX-License-Identifier: GPL-3.0-or-later
"""Protected Qt Box Diff and Mask, including ownership through Undo/Redo.

On 17ea56c, Mask on a Demo M1 port from (-1.2, -1.2) to (+1.2, +1.2)
um relative to its center wrongly rejected the rectangular result as
"move the port pad and label together" in all three modes. The same port
must remain bound after Undo/Redo and GDS/OASIS readback.
"""
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, streams, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_boolean as stock
from test_move_veto import Witness
from test_stock_boolean import B, P, R, LEFT, RIGHT, BRIDGE, gui, state, window


class BooleanGuards(unittest.TestCase):
    mouse = stock.Boolean.mouse
    design = stock.Boolean.design

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        stock.dock.timer.stop()  # No timer-driven recovery of a missed early veto.
        cls.addClassCleanup(stock.dock.timer.start, 160)

    def live_state(self):
        manager = window.manager()
        return (verify.revision(self.top), self.view.is_dirty(), self.view.active_cellview().is_dirty(),
                self.ed.dirty, manager.has_undo(), manager.has_redo())

    def draw(self, operation, box):
        witness = Witness()
        witness.watch(self.top.layout())
        self.view.on_geometry_changed += witness.changed
        try:
            self.live_before = self.live_state()
            # The stock helper captures the immediate diagnostic passed to
            # the real panel, which consumes it during the final click.
            stock.Boolean.draw(self, operation, box)
            self.events = witness.counts()
        finally:
            self.view.on_geometry_changed -= witness.changed
            witness.detach()

    def veto(self):
        stock.Boolean.veto(self)
        self.assertEqual(self.events, (0, 0, 0))
        self.assertEqual(self.live_state(), self.live_before)
        self.assertIsNotNone(self.fault)
        self.assertIn(self.reason, stock.dock.status.text)
        gui.record(veto=self.reason, events=self.events, status=stock.dock.status.text)

    def ownership(self, samples):
        current = editor.snapshot(self.top, self.ed.project)
        for p, net in samples:
            expected = {net} if net else set()
            self.assertEqual(current.probe("M1", p), expected, str(p))
            self.assertEqual(current.has_conductor("M1", p), bool(net), str(p))
            self.assertEqual(self.ed.base.probe("M1", p), expected, str(p))
        self.assertFalse([v for v in current.report(True) if v.rule != "OPEN"])
        return current

    def accepted(self, expected):
        starts, changes, checks = self.events
        self.assertEqual((starts, checks), (1, 1))
        self.assertGreater(changes, 0)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertFalse(self.ed.rejected)
        self.assertTrue((R(self.metal) ^ expected).is_empty(), str(R(self.metal)))
        self.assertNotEqual(state(self.top), self.before)

    def roundtrip(self, old, new):
        after = state(self.top)
        for command, shapes, samples in ((window.cm_undo, self.before, old),
                                          (window.cm_redo, after, new)):
            command()
            gui.settle()
            stock.dock.tick()
            self.assertEqual(state(self.top), shapes)
            self.ownership(samples)

    def test_diff_bridge(self):
        # Give both sides a tab above y=0. Diff removes the two tabs but
        # leaves the new untagged center sharing 3 um of edge on each side.
        # Both pre-existing text anchors are outside the operation.
        tool = B(-4000, -3000, 4000, 4000)
        for mode in editor.MODES:
            for right in ("A", "B"):
                with self.subTest(mode=mode, right=right), self.design(mode, right, ("both", "both")):
                    original = R(LEFT) | R(RIGHT)
                    stepped = original.dup()
                    for tab in (B(-6000, 0, -2000, 4000), B(2000, 0, 6000, 4000)):
                        self.draw("merge", tab)
                        stepped |= R(tab)
                        self.accepted(stepped)
                        self.before = state(self.top)
                    sides = [(P(-14000, 0), "A"), (P(5000, 0), right)]
                    old = sides + [(P(-3000, 2000), "A"), (P(3000, 2000), right), (P(), None)]
                    self.ownership(old)
                    self.draw("diff", tool)
                    if right == "B":
                        self.veto()
                        self.assertEqual(self.fault.rule, "SHORT", self.reason)
                        self.assertEqual(set(self.fault.nets), {"A", "B"})
                        self.assertTrue(self.fault.box.touches(tool))
                        self.ownership(old)
                    else:
                        self.accepted(stepped ^ R(tool))
                        self.assertEqual(self.metal.size(), 3)
                        for shape in self.metal.each():
                            self.assertEqual(shape.properties(), {} if shape.bbox().contains(P())
                                             else stock.attributes("A"))
                        new = sides + [(P(-3000, 2000), None), (P(3000, 2000), None), (P(), "A")]
                        self.assertEqual(self.ownership(new).report(True), [])
                        self.roundtrip(old, new)

    def test_diff_corner_bridge(self):
        # The original unprotected Diff fixture leaves only point contacts.
        for mode in editor.MODES:
            with self.subTest(mode=mode), self.design(mode):
                old = [(LEFT.center(), "A"), (RIGHT.center(), "B"), (P(), None)]
                self.ownership(old)
                self.draw("diff", BRIDGE)
                self.veto()
                self.assertEqual(self.fault.rule, "SHORT", self.reason)
                self.assertEqual(set(self.fault.nets), {"A", "B"})
                self.ownership(old)

    def reopen(self, uid, clip, point, name):
        anchors = schematic.anchors(self.top, self.ed.project)
        with tempfile.TemporaryDirectory() as folder:
            for fmt in ("gds", "oas"):
                path = Path(folder) / ("masked." + fmt)
                streams.export(self.ed, path)
                layout = pya.Layout()
                layout.read(str(path))
                top = layout.top_cell()
                project = schematic.load(streams.sidecar(path), top)
                self.assertEqual(project, self.ed.project)
                self.assertEqual(schematic.anchors(top, project), anchors)
                metal = top.shapes(layout.find_layer(*editor.LAYERS["M1"]))
                pads = [s for s in metal.each() if s.property(schematic._ID) == uid]
                self.assertEqual(len(pads), 1)
                self.assertTrue((R(pads[0].polygon) ^ R(clip)).is_empty())
                self.assertEqual(editor.snapshot(top, project).probe("M1", point), {name})
                gui.record(reopened=fmt, port=uid, owner=name, pad=str(clip))

    def test_mask_port(self):
        for mode in editor.MODES:
            for case in ("remove", "detach", "notch", "trim"):
                with self.subTest(mode=mode, case=case), self.design(mode, project=True):
                    uid, label = next(iter(schematic._ports(self.top, self.ed.project).items()))
                    pad = next(s.bbox() for s in self.metal.each() if s.property(schematic._ID) == uid)
                    point, name = label.text.trans.disp.to_p(), label.text_string
                    self.assertEqual(pad.center(), point)
                    self.view.zoom_box(pad.to_dtype(self.ed.dbu).enlarged(4))
                    original = R(self.metal)
                    edge = P(pad.right - 100, point.y)
                    old = [(point, name), (edge, name)]
                    self.ownership(old)
                    # Edge-touching Mask leaves no pad. A detached rectangle
                    # and a notch leaving the label inside the bbox must also
                    # fail. A centered 2.4 um rectangle keeps the same pin.
                    clip = {"remove": B(pad.right, pad.bottom, pad.right + 2000, pad.top),
                            "detach": B(point.x + 300, pad.bottom, pad.right, pad.top),
                            "notch": B(point.x + 800, point.y + 800, pad.right + 500, pad.top + 500),
                            "trim": B(point, point).enlarged(1200)}[case]
                    self.draw("erase" if case == "notch" else "mask", clip)
                    if case != "trim":
                        self.veto()
                        reason = ("missing its corresponding M1 pad" if case == "remove"
                                  else "move the port pad and label together")
                        self.assertIn(reason, self.reason)
                        self.ownership(old)
                    else:
                        self.accepted((original - R(pad)) | R(clip))
                        self.assertEqual([s.bbox() for s in self.metal.each()
                                          if s.property(schematic._ID) == uid], [clip])
                        new = [(point, name), (edge, None)]
                        self.ownership(new)
                        self.roundtrip(old, new)
                        self.reopen(uid, clip, point, name)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BooleanGuards)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Protected Boolean regression")
