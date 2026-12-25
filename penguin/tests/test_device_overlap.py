# SPDX-License-Identifier: GPL-3.0-or-later
"""Protected placement and native moves of parallel TR-1um devices, offscreen."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import device_guard, editor, placement, schematic, ui, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "xschem"), str(package / "tests")]
import arrange
import channels
import draw
import examples
from test_body_role import geometry
from test_stock_port_move import PortMove
from test_stock_instance import Transactions

panel = ui.panel
place, window = panel.placement, panel.window
P, T = pya.Point, pya.Trans


class DeviceOverlap(unittest.TestCase):
    move_by = PortMove.move_by

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(os.environ.get("PENGUIN_RESULTS", tmp.name)) / "device-overlap"
        cls.folder.mkdir()
        cls.hierarchy = examples.make(cls.folder)["hierarchy"]
        sheet = examples._Sheet({"D": "iopin", "G": "ipin", "GND": "iopin"})
        sheet.nmos(0, 0, "M1", "D", "G", "GND")
        cls.source = Path(sheet.write(cls.folder / "ParallelNMOS.sch"))
        cls.source.write_text(cls.source.read_text().replace(" m=1 ", " m=2 "))
        cls.three = cls.folder / "Three.sch"
        cls.three.write_text(cls.source.read_text().replace(" m=2 ", " m=3 "))
        panel.timer.stop()

    def fixture(self, source=None, count=2):
        self.ed = ed = panel.generate(str(source or self.source))
        self.addCleanup(window.close_current_view)
        self.addCleanup(place.dialog.hide)
        panel.protected.checked = True
        panel.mode.currentText = "Enforce"
        self.assertTrue(ed.protect)
        self.ids = sorted(schematic._instances(ed.top, ed.project))
        self.assertEqual(len(self.ids), count)
        arrange.place(ed, self.ids, x=100000, y=100000, gap=20000)
        return ed

    def units(self):
        units = schematic._instances(self.ed.top, self.ed.project)
        return [units[key] for key in self.ids]

    def select_second(self):
        place.dialog.hide()
        window.call_menu("cm_select")
        path = pya.ObjectInstPath()
        path.cv_index = self.ed.view.active_cellview_index
        path.top = self.ed.top.cell_index()
        path.append_path(pya.InstElement.new_i(self.units()[1]))
        self.ed.view.object_selection = [path]
        self.assertEqual(self.ed.view.selection_size(), 1)

    def check_gates(self, state):
        gates = (state.layers["GC"] & state.layers["AN"]).merged()
        self.assertEqual((gates.count(), gates.area()), (2, 6800000))

    def test_reject_and_keep_history(self):
        ed = self.fixture()
        before = geometry(ed.top)
        self.select_second()
        self.move_by(1)
        after = geometry(ed.top)
        self.assertNotEqual(after, before)
        window.cm_undo()
        ed.refresh()
        self.assertEqual(geometry(ed.top), before)
        revision = verify.revision(ed.top)
        # A rejected edit must leave this exact redo entry available.
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.assertEqual(ed.mode, mode)
            for action in ("Shift", "Reflect", "Move By"):
                with self.subTest(mode=mode, action=action):
                    if action == "Move By":
                        self.select_second()
                        self.move_by(-34.6)
                        self.assertTrue(ed.guard.vetoed)
                        self.assertEqual(ed.view.selection_size(), 1)
                        self.assertTrue(panel.focus)
                        message = panel.status.text
                        ed.view.clear_object_selection()
                    else:
                        with self.assertRaises(device_guard.BrokenContact) as error:
                            if action == "Shift":
                                arrange.shift(ed, self.ids[1], -34600)
                            else:
                                arrange.reflect(ed, *self.ids, "Y", 102900)
                        message = str(error.exception) + panel.location(ed, error.exception.fault)
                    for token in ("overlap", "M1[0].G", "M1[1].G", "GC (111.3, 102.9)"):
                        self.assertIn(token, message)
                    self.assertFalse(ed.view.is_transacting())
                    self.assertEqual(geometry(ed.top), before)
                    self.assertEqual(verify.revision(ed.top), revision)
                    self.assertTrue(window.manager().has_redo())
                    self.check_gates(editor.snapshot(ed.top, ed.project))
        window.cm_redo()
        self.assertEqual(geometry(ed.top), after)
        window.cm_undo()
        self.assertEqual(geometry(ed.top), before)

    def witness(self):
        witness = Transactions()
        witness.watch(self.ed.top.layout())
        self.addCleanup(witness.detach)
        return witness

    def test_unrelated_shared_drain_skips_trial(self):
        ed = self.fixture(self.three, 3)
        arrange.reflect(ed, *self.ids[:2], "X", 113300)
        first, second, third = self.units()
        self.assertTrue(first.bbox().overlaps(second.bbox()))
        with patch.object(editor, "_trial_layout", wraps=editor._trial_layout) as trial:
            arrange.place(ed, self.ids[2:], x=250000, y=100000)
            # The two overlapping references are selected but stationary.
            placement.move(ed, self.ids, lambda selected: [i.trans for i in selected], "Same place")
            trial.assert_not_called()
        self.assertEqual(third.bbox().p1, P(250000, 100000))

    def test_collision_within_moving_group(self):
        ed = self.fixture(self.three, 3)
        # The reference is clear of both new poses. Only the two moving
        # devices collide when their X coordinates become equal.
        arrange.shift(ed, self.ids[0], 0, 50000)
        witness = self.witness()
        with self.assertRaises(device_guard.BrokenContact) as error:
            placement.move(ed, self.ids, lambda selected: [
                T(selected[0].bbox().left - i.bbox().left, 0) * i.trans for i in selected], "Same X")
        for label in ("M1[1].G", "M1[2].G"):
            self.assertIn(label, str(error.exception))
        self.assertEqual(witness.starts, 0)

    def test_multifinger_pmos_short(self):
        # MP and MN use opposite source/drain pin order.
        sheet = examples._Sheet({"G1": "ipin", "G2": "ipin", "D": "iopin", "GND": "iopin"})
        for n in (1, 2):
            sheet.nmos(n*260, 0, f"M{n}", "GND", f"G{n}", "D", width="6.8u", fingers=2)
        source = Path(sheet.write(self.folder / "PMOSPair.sch"))
        source.write_text(source.read_text().replace("MN.sym", "MP.sym").replace("NMOS", "PMOS")
                          .replace("GND", "VDD"))
        ed = self.fixture(source)
        self.assertEqual((ed.base.layers["GC"] & ed.base.layers["AP"]).merged().count(), 4)
        first, second = self.units()
        delta = second.trans.disp - first.trans.disp
        witness = self.witness()
        with self.assertRaises(device_guard.BrokenContact) as error:
            arrange.shift(ed, self.ids[0], delta.x, delta.y)
        fault = error.exception.fault
        self.assertEqual((fault.rule, fault.nets), ("SHORT", ("G1", "G2")))
        self.assertEqual(witness.starts, 0)

    def test_partial_overlap_and_unprotected_damage(self):
        ed = self.fixture()
        before = geometry(ed.top)
        for protect in (True, False):
            panel.protected.checked = protect
            first, second = self.units()
            ed.view.transaction("Partial gate overlap")
            second.trans = T(0, 1700) * first.trans
            ed.view.commit()
            self.assertEqual(ed.guard.vetoed, protect)
            if protect:
                self.assertEqual(geometry(ed.top), before)
                fault = ed.last_fault
            else:
                ed.refresh()
                fault = ed.issues[0]
                with self.assertRaises(device_guard.BrokenContact):
                    editor.snapshot(ed.top, ed.project)
            self.assertEqual((fault.rule, fault.nets, fault.box),
                             ("INVALID", ("G",), pya.Box(110800, 102900, 111800, 104600)))
        panel.protected.checked = True
        window.cm_undo()
        ed.refresh()
        self.assertEqual(geometry(ed.top), before)
        self.assertFalse([v for v in ed.issues if v.blocking])

    def test_mirrored_siblings(self):
        ed = self.fixture(self.hierarchy)
        before = geometry(ed.top)
        for device in ("M2", "M7"):
            first, second = self.units()
            self.assertEqual(first.cell, second.cell)
            child = ed.project["blocks"][0]["project"]
            local = schematic._instances(first.cell, child)[schematic._uid(device, 0)]
            ed.view.transaction("Reflect sibling about a gate")
            second.trans = first.trans * T(0, True, 0, 2*local.trans.disp.y)
            ed.view.commit()
            self.assertTrue(ed.guard.vetoed)
            for name in ("x1", "x2"):
                self.assertIn(f"{name}/{device}.G", ed.rejected)
            self.assertEqual(geometry(ed.top), before)

    def test_child_move_overlaps_its_mirrored_sibling(self):
        root = self.fixture(self.hierarchy)
        first = self.units()[0]
        arrange.reflect(root, *self.ids, "X", first.trans.disp.x+100000)
        panel.scope.currentText = first.cell.name
        panel.buttons["Edit cell"].click()
        child = panel.require()
        self.assertIs(child.parent, root)
        uid = schematic._uid("M2", 0)
        revision = verify.revision(root.top)
        witness = self.witness()
        with self.assertRaisesRegex(ValueError, "overlap") as error:
            arrange.shift(child, uid, 100000)
        for name in ("x1/M2.G", "x2/M2.G"):
            self.assertIn(name, str(error.exception))
        self.assertEqual(witness.starts, 0)
        self.assertEqual(verify.revision(root.top), revision)
        self.assertEqual(error.exception.fault.box.center(), P(100000, 0))

    def test_shared_drain_and_signoff(self):
        ed = self.fixture()
        # A mirror across the drain shares its entire diffusion and contact.
        # Reproduce the same legal pose via the checked move and native Move By.
        arrange.reflect(ed, *self.ids, "X", 113300)
        shared = geometry(ed.top)
        first, second = self.units()
        self.assertTrue(first.bbox().overlaps(second.bbox()))
        self.assertEqual(ed.base.layers["AN"].merged().count(), 1)
        self.check_gates(ed.base)
        for action in ("Shift", "Move By"):
            arrange.shift(ed, self.ids[1], 20000)
            apart = geometry(ed.top)
            self.assertNotEqual(apart, shared)
            if action == "Move By":
                self.select_second()
                self.move_by(-20)
            else:
                arrange.shift(ed, self.ids[1], -20000)
            self.assertEqual(geometry(ed.top), shared)
            window.cm_undo()
            self.assertEqual(geometry(ed.top), apart)
            window.cm_redo()
            self.assertEqual(geometry(ed.top), shared)
            ed.refresh()

        # Route the one common landing first. The helper then completes
        # the remaining nets without changing either device.
        pins = {a.label: a.point for a in ed.base.anchors}
        left, right = pins["port.D"], pins["M1[0].D"]
        self.assertEqual(right, pins["M1[1].D"])
        a, b = P(left.x, 140000), P(right.x, 140000)
        m1, v1, m2 = "M1", "V1", "M2"
        lower, upper = ed.base.via(a, m1), ed.base.via(b, m1)
        draw.add(ed, "D", {m1: lower[m1] + upper[m1] + draw.path([left, a], 1800) + draw.path([b, right], 1800),
                           v1: lower[v1] + upper[v1], m2: lower[m2] + upper[m2] + draw.path([a, b], 3000)})
        channels.route_placed(ed)
        routed = verify.revision(ed.top)
        with self.assertRaisesRegex(device_guard.BrokenContact, "Device overlap"):
            arrange.reflect(ed, *self.ids, "Y", right.y)
        self.assertEqual(verify.revision(ed.top), routed)
        stream, sidecar = self.folder / "shared.gds", self.folder / "project.json"
        ed.top.write(str(stream))
        schematic.save(sidecar, ed.project, ed.top)
        layout = pya.Layout()
        layout.read(str(stream))
        top = layout.top_cell()
        project = schematic.load(sidecar, top)
        fresh = editor.snapshot(top, project)
        self.check_gates(fresh)
        self.assertFalse(fresh.report(True))
        run = verify.run(top, project, self.folder)
        self.assertEqual(run["drc_count"], 0, run["directory"])
        self.assertTrue(run["lvs_match"], run["directory"])
        lines = (Path(run["directory"]) / "layout.extracted").read_text().splitlines()
        mos, = [line.split() for line in lines if line.startswith("XM")]
        self.assertTrue({"NMOS", "W=6.8u", "L=1u"}.issubset(mos), mos)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DeviceOverlap)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device overlap regression failed")
