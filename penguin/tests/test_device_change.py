# SPDX-License-Identifier: GPL-3.0-or-later
"""Changing a schematic device by hand: one warning, a mark, and an LVS mismatch."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock

import pya

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
from test_device_drawing import Commit as Drawing
from test_move_veto import MoveVeto, gui, panel, window
from penguin import device_edit, editor, schematic, stock_delete, stock_draw, stock_move, verify, wording
import channels
import private_copy

B = pya.Box


class DeviceChange(unittest.TestCase):
    setUp, protect, layer = Drawing.setUp, Drawing.protect, Drawing.layer

    def bare(self):
        """The PCell of the PDK, as every new layout has it."""
        form = unittest.mock.patch.dict(os.environ, {"PENGUIN_DEVICES": "plain"})
        form.start()
        self.addCleanup(form.stop)

    def linked(self, route=False):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        spec = schematic.read(examples.make(folder.name)["inv"])
        self.top.name = spec["cell"]
        schematic.apply(self.top, spec)
        if route:
            channels.prepare(self.top, spec)
            channels.apply(self.top, spec, channels.plan(editor.snapshot(self.top, spec)))
        self.protect(spec)
        self.addCleanup(setattr, wording, "language", wording.language)
        wording.language = "en"

    def edit(self, change, reject=None):
        self.ed.refresh()
        self.ed.rejected = ""
        before = verify.revision(self.top)
        self.view.transaction("Edit")
        change()
        self.view.commit()
        if reject is None:
            self.assertEqual(self.ed.rejected, "")
            self.assertNotEqual(verify.revision(self.top), before)
        else:
            self.assertIn(reject, self.ed.rejected)
            self.assertEqual(verify.revision(self.top), before)
        self.ed.refresh()

    def device(self, well=False):
        """Label and the active area of the NMOS, or of the PMOS."""
        bodies = self.ed.base.bodies
        entry = next(e for e in bodies._placed if ("WN" in bodies.body(e)) == well)
        gate = bodies.body(entry)["GC"]
        area = bodies.body(entry)["AP" if well else "AN"]
        return entry[0], area.interacting(gate).bbox()

    def wider(self, active, by=500):
        """More channel at the end where the gate goes on to its contact."""
        return lambda: self.layer("AN").insert(B(active.left, active.bottom, active.right, active.top + by))

    def marks(self):
        return [v for v in self.ed.notices if v.rule == "CHANGED"]

    def test_one_warning_per_device(self):
        self.linked()
        name, active = self.device()
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                self.ed.mode = mode
                self.ed.warned.clear()
                self.edit(self.wider(active), reject=f"This edit changes {name}, a device of the schematic")
                self.assertEqual(self.ed.last_fault.rule, "DEVICE")
                self.assertEqual(self.marks(), [])
                self.edit(self.wider(active))
                mark, = self.marks()
                self.assertIn(f"{name} was changed by hand", mark.message)
                # The mark goes with the edit.
                self.window.cm_undo()
                self.ed.refresh()
                self.assertEqual((self.ed.rejected, self.marks()), ("", []))
                self.window.cm_redo()
                self.ed.refresh()
                self.assertEqual((self.ed.rejected, len(self.marks())), ("", 1))
                # No second warning for this device, even without the session memory.
                self.ed.warned.clear()
                self.edit(self.wider(active, 600))
                self.assertEqual(len(self.marks()), 1)
                for _ in range(2):
                    self.window.cm_undo()
                self.ed.refresh()
                self.assertEqual(self.marks(), [])

    def test_a_warning_renews_the_preview(self):
        """The same motion after the warning is judged again, not from memory."""
        self.linked()
        label, active = self.device()
        self.ed.protect = False
        shape = self.layer("AN").insert(B(active.left, active.bottom - 90000, active.right, active.bottom - 80000))
        self.ed.protect = True
        self.ed.refresh()
        session = stock_move.MoveSession(self.ed)
        self.addCleanup(session.close)
        key = "AN", shape.polygon.dup(), shape.prop_id, hash(shape)

        def preview():
            session.begin_edits()
            moved = B(active.left, active.top - 500, active.right, active.top + 9500)
            session.changes = {key: pya.Polygon(moved)}
            session.edits = {key: (("box", shape.box.dup()), None, ("box", moved))}
            return {f.rule for f in session.end_edits()[0]}
        self.assertIn("DEVICE", preview())
        self.assertIn("DEVICE", preview())
        self.ed.warned.add(self.ed.base.bodies.keys[label])
        self.assertNotIn("DEVICE", preview())

    def test_other_device_is_warned_separately(self):
        self.linked()
        _, active = self.device()
        self.edit(self.wider(active), reject="This edit changes")
        self.edit(self.wider(active))
        other, area = self.device(well=True)
        grow = lambda: self.layer("AP").insert(B(area.left, area.bottom - 500, area.right, area.top))
        self.edit(grow, reject=f"This edit changes {other}")
        self.edit(grow)
        self.assertEqual(len(self.marks()), 2)

    def test_shorts_and_rules_still_stop(self):
        """A confirmed change never excuses a short or a rule violation."""
        self.linked()
        name, active = self.device()
        well = lambda: self.layer("WN").insert(active.enlarged(3000))
        for mode in editor.MODES:
            self.ed.mode = mode
            for _ in range(3):
                self.edit(well, reject="Short")
        self.ed.mode = "Enforce"
        thin = lambda: self.layer("AN").insert(B(active.right, active.top - 1000, active.right + 300, active.top - 500))
        self.edit(thin, reject=name)
        for _ in range(2):
            self.edit(thin, reject="AN.W1")

    def test_moving_onto_another_device_is_no_change(self):
        """Repeating a bad placement or a deletion never confirms it."""
        self.linked()
        first, second = list(self.top.each_inst())[:2]
        before = second.trans
        for mode in editor.MODES:
            self.ed.mode = mode
            for _ in range(3):
                self.edit(lambda: setattr(next(i for i in self.top.each_inst() if i.trans == before),
                                          "trans", first.trans), reject=" ")
                self.assertNotEqual(self.ed.last_fault and self.ed.last_fault.rule, "DEVICE")
                self.edit(lambda: next(i for i in self.top.each_inst() if i.trans == before).delete(),
                          reject="missing")
        self.assertEqual(self.ed.warned, set())

    def test_wires_stay_checked_after_the_change(self):
        self.linked()
        name, active = self.device()
        pins = {a.label: a for a in self.ed.base.anchors}
        owners = {k: self.ed.base.probe(a.layer, a.point) for k, a in pins.items()}
        self.edit(self.wider(active), reject=name)
        self.edit(self.wider(active))
        base = self.ed.base
        self.assertFalse(hasattr(base, "device_fault"))
        self.assertEqual({a.label: base.probe(a.layer, a.point) for a in base.anchors}, owners)
        source, drain = pins[name + ".S"], pins[name + ".D"]
        self.assertNotEqual(source.net, drain.net)
        bridge = lambda: self.layer("M1").insert(B(source.point, drain.point).enlarged(900))
        for mode in editor.MODES:
            self.ed.mode = mode
            self.edit(bridge, reject="Short")
        self.ed.mode = "Enforce"
        x, y = source.point.x, source.point.y
        self.edit(lambda: self.layer("M1").insert(B(x - 200, y - 9000, x + 200, y)), reject="M1.W1")
        self.edit(lambda: self.layer("M1").insert(B(x - 900, y - 9000, x + 900, y)))
        self.assertEqual(self.ed.base.probe("M1", pya.Point(x, y - 8900)), {source.net})
        # The changed device still moves, and the editor accepts more work.
        self.ed.fresh()

    def test_the_mark_goes_with_the_last_foreign_shape(self):
        """An old gate wire under a device that has moved is erased. The device was never changed."""
        self.bare()
        self.linked()
        self.ed.mode = editor.WHILE_DRAWING
        bodies = self.ed.base.bodies
        entry = next(e for e in bodies._placed if "AN" in bodies.body(e))
        name, active = entry[0], bodies.body(entry)["AN"].bbox()
        across = B(active.left - 2000, active.center().y - 500, active.right + 2000, active.center().y + 500)
        beside = B(active.left - 2000, active.top - 900, active.left + 600, active.top + 100)
        shapes = self.layer("GC")
        self.edit(lambda: (shapes.insert(across), shapes.insert(beside)))
        mark, = self.marks()
        self.assertIn(name, mark.message)

        def erase(box):
            self.edit(lambda: next(s for s in shapes.each() if s.is_box() and s.box == box).delete())
        erase(across)
        self.assertEqual(len(self.marks()), 1)  # The other wire still changes it.
        erase(beside)
        self.assertEqual(self.marks(), [])
        self.assertFalse(any(device_edit.changed(i) for i in self.top.each_inst()))
        self.window.cm_undo()
        self.ed.refresh()
        self.assertEqual(len(self.marks()), 1)

    def test_an_edited_copy_keeps_its_mark(self):
        """Clean surroundings say nothing about a cell that was edited inside."""
        self.bare()
        self.linked()
        self.ed.mode = editor.WHILE_DRAWING
        uid, _, name = next(d for d in schematic._devices(self.ed.project) if d[1]["model"] == "NMOS")
        private_copy.make(self.ed, uid)
        inst = schematic._instances(self.top, self.ed.project)[uid]
        active = next(iter(inst.cell.shapes(self.layout.layer(*self.ed.tech.layers["AN"])).each()))
        self.edit(lambda: setattr(active, "box", active.bbox().enlarged(0, 500)))
        self.assertEqual(len(self.marks()), 1)
        self.edit(lambda: self.layer("M1").insert(B(90000, 90000, 95000, 95000)))
        self.assertEqual(len(self.marks()), 1)

    def test_edit_inside_an_own_copy(self):
        """A lost contact must not stop the checks of everything else."""
        self.linked()
        uid, _, name = next(d for d in schematic._devices(self.ed.project)
                            if d[1]["model"] == "NMOS")
        private_copy.make(self.ed, uid)
        inst = schematic._instances(self.top, self.ed.project)[uid]
        cuts = inst.cell.shapes(self.layout.layer(*self.ed.tech.layers["CO"]))
        pin = next(a for a in self.ed.base.anchors if a.label == name + ".S")
        at = inst.trans.inverted() * pin.point

        def cut():
            for shape in [s for s in cuts.each() if s.bbox().enlarged(3000).contains(at)
                          and abs(s.bbox().center().x - at.x) < 600]:
                shape.delete()
        self.ed.mode = "Notify"
        self.edit(cut, reject=f"This edit changes {name}")
        self.assertIn("CO differs from the generated model", self.ed.rejected)
        self.edit(cut)
        self.assertEqual(len(self.marks()), 1)
        self.assertFalse(hasattr(self.ed.base, "device_fault"))
        other = next(a for a in self.ed.base.anchors if a.label == name + ".D")
        for _ in range(2):
            self.edit(lambda: self.layer("M1").insert(B(pin.point, other.point).enlarged(900)), reject="Short")
        self.window.cm_undo()
        self.ed.refresh()
        self.assertEqual(self.marks(), [])

    def test_native_check_before_the_transaction(self):
        """The early veto warns once, too, and leaves the layout alone."""
        self.linked()
        name, active = self.device()
        self.assertTrue(stock_delete.ready(self.ed))
        shapes = pya.Shapes()
        added = [shapes.insert(B(active.left, active.bottom, active.right, active.top + 500))]
        index = self.layout.layer(*self.ed.tech.layers["AN"])
        before = verify.revision(self.top)
        fault, _ = stock_draw.assess(self.ed, index, [], added)
        self.assertEqual(fault.rule, "DEVICE")
        self.assertIn(name, fault.message)
        device_edit.warn(self.ed, fault)
        fault, _ = stock_draw.assess(self.ed, index, [], added)
        self.assertIsNone(fault)
        self.assertEqual(verify.revision(self.top), before)

    def test_the_mark_is_saved(self):
        self.linked()
        name, active = self.device()
        self.edit(self.wider(active), reject=name)
        self.edit(self.wider(active))
        with tempfile.TemporaryDirectory() as folder:
            for ext in ("gds", "oas"):
                sidecar, stream = Path(folder) / f"{ext}.json", Path(folder) / f"top.{ext}"
                schematic.save(sidecar, self.ed.project, self.top)
                self.layout.write(str(stream))
                copy = pya.Layout()
                copy.technology_name = "TR-1um"
                copy.read(str(stream))
                top = copy.cell(self.top.name)
                state = editor.snapshot(top, schematic.load(sidecar, top))
                self.assertEqual(state.bodies.marked, {name})

    def verify(self, kind):
        root = os.environ.get("PENGUIN_RESULTS", tempfile.gettempdir())
        report = verify.run(self.top, self.ed.project, tempfile.mkdtemp(prefix=f"device-change-{kind}-", dir=root))
        print(kind, "DRC", report["drc_count"], "LVS", report["lvs_match"], report["directory"], flush=True)
        return report["lvs_match"]

    def test_official_lvs_reports_the_change(self):
        """A changed width and an extra transistor both fail. The wired original matches."""
        self.linked(route=True)
        self.assertEqual(self.ed.issues, [])
        self.assertTrue(self.verify("original"))
        name, active = self.device()
        self.edit(self.wider(active), reject=name)
        self.edit(self.wider(active))
        self.assertFalse(self.verify("wider"))
        self.window.cm_undo()
        self.assertTrue(self.verify("undone"))
        self.edit(lambda: self.layer("AN").insert(B(-200000, 0, -193400, 3600)))
        # Poly without a net on a hand-drawn device is refused until #257.
        gate = pya.Region(B(-197200, -2400, -196200, 6000))
        self.edit(lambda: editor.put(self.top, "A", {"GC": gate}))
        self.assertIn("NMOS", [v.message for v in self.ed.notices if v.rule == "EXTRA"][0])
        self.assertFalse(self.verify("extra"))


class DeviceClick(unittest.TestCase):
    """The same with the mouse and the native Box tool on a wired schematic."""
    fixture, stop_observing, state = MoveVeto.fixture, MoveVeto.stop_observing, MoveVeto.state
    mouse, mode = gui.StockGui.mouse, gui.StockGui.mode

    @classmethod
    def setUpClass(cls):
        MoveVeto.setUpClass.__func__(cls)

    def test_repeated_click_changes_the_device(self):
        self.addCleanup(setattr, wording, "language", wording.language)
        wording.language = "ja"
        self.fixture(linked=True)
        bodies = self.ed.base.bodies
        entry = next(e for e in bodies._placed if "WN" not in bodies.body(e))
        area = bodies.body(entry)["AN"].interacting(bodies.body(entry)["GC"]).bbox().to_dtype(0.001)
        self.view.zoom_box(area.enlarged(8, 8))
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["AN"]:
            node.next()
        self.view.current_layer = node
        self.mode("box")
        gui.settle()
        shapes = self.top.shapes(self.top.layout().layer(*editor.LAYERS["AN"]))
        count, before = shapes.size(), verify.revision(self.top)
        # A box inside the diffusion would change nothing, so the start is legal.
        self.mouse(area.left, area.top - 1)
        self.assertNotIn("Rejected", panel.status.text)
        self.mouse(area.right, area.top + 0.5)
        self.assertIn(f"回路図の素子 {entry[0]} が変わります", panel.status.text)
        self.assertEqual(verify.revision(self.top), before)
        # The drawing is still there. The same click now finishes it.
        self.mouse(area.right, area.top + 0.5)
        panel.tick()
        self.assertEqual(shapes.size(), count + 1, panel.status.text)
        self.assertIn("1 changed devices", panel.results.text)
        self.assertTrue(any("手で変えました" in panel.issues.item(i).text for i in range(panel.issues.count)))
        window.call_menu("cm_undo")
        gui.settle()
        panel.tick()
        self.assertEqual(verify.revision(self.top), before)
        self.assertNotIn("changed devices", panel.results.text)


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(map(loader.loadTestsFromTestCase, (DeviceChange, DeviceClick)))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device change checks failed")
