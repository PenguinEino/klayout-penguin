# SPDX-License-Identifier: GPL-3.0-or-later
"""Whole MOS terminal roles in the parent context, with real TR-1um wrappers."""
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import device_guard, editor, schematic, streams, ui

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import arrange
import channels
import examples

B, R, T = pya.Box, pya.Region, pya.Trans
window = pya.MainWindow.instance()


def geometry(top):
    # KLayout can reorder instances on veto or Undo. Keep every record,
    # including duplicate shapes, properties, layer and instance transforms.
    layout = top.layout()
    def props(item):
        return sorted(item.properties().items())
    return {c.cell_index(): (c.name, props(c),
            sorted((i.cell_index, str(i.cell_inst), props(i)) for i in c.each_inst()),
            sorted((k, str(s), props(s)) for k in layout.layer_indices() for s in c.shapes(k).each()))
            for c in layout.each_cell()}


class BodyRole(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        files = examples.make(temp.name)
        cls.inv = schematic.read(files["inv"])
        cls.hierarchy = schematic.read(files["hierarchy"])

    def fixture(self, hierarchy=False):
        self.project = self.hierarchy if hierarchy else self.inv
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.top = cv.layout().create_cell(self.project["cell"])
        schematic.apply(self.top, self.project)
        cv.cell = self.top
        self.ed = editor.Editor(window.current_view(), self.top, self.project)
        self.addCleanup(self.ed.close)
        self.assertTrue(self.ed.protect)
        self.assertEqual(self.ed.dbu, 0.001)
        if not hierarchy:
            names = {d["model"]: uid for uid, d, _ in schematic._devices(self.project)}
            self.n, self.p = names["NMOS"], names["PMOS"]
            arrange.place(self.ed, [self.n], x=120000, y=120000)

    def inst(self, uid):
        return schematic._instances(self.top, self.project)[uid]

    def point(self, label):
        return next(a.point for a in self.ed.base.anchors if a.label == label)

    def layer(self, layer):
        return self.top.layout().layer(*editor.LAYERS[layer])

    def well(self, uid):
        inst = self.inst(uid)
        return inst.trans * R(inst.cell.begin_shapes_rec(self.layer("WN"))).bbox()

    def move(self, uid, dx, dy, *, via="native", reason="", fault=None):
        before = geometry(self.top)
        inst = self.inst(uid)
        trans = T(dx, dy) * inst.trans
        ed = self.ed
        ed.rejected = ""
        if via == "native":
            ed.view.transaction("Move bound device")
            inst.trans = trans
            ed.view.commit()
            error = ed.rejected
            if fault:
                self.assertIsNotNone(ed.last_fault, error)
                self.assertEqual(ed.last_fault.rule, fault)
        else:
            try:
                arrange.shift(ed, uid, dx, dy)
                error = ""
            except ValueError as exc:
                error = str(exc)
        self.assertFalse(ed.view.is_transacting())
        if reason:
            self.assertIn(reason, error)
            self.assertEqual(geometry(self.top), before)
            return
        self.assertFalse(error)
        ed.refresh()
        self.assertEqual(self.inst(uid).trans, trans)
        self.assertFalse([v for v in ed.issues if v.blocking])
        after = geometry(self.top)
        window.cm_undo()
        self.assertEqual(geometry(self.top), before)
        window.cm_redo()
        self.assertEqual(geometry(self.top), after)
        window.cm_undo()
        ed.refresh()
        self.assertEqual(geometry(self.top), before)

    def test_substrate_partial_full_and_spacing_only(self):
        self.fixture()
        bg = self.point("M2.BG")
        well = self.well(self.p)
        body = R(B(bg, bg).enlarged(1300))
        cut = body & self.ed.base.layers["CO"] & self.ed.base.layers["M1"]
        self.assertEqual((body.area(), cut.area()), (6760000, 1000000))
        dy = bg.y - well.center().y
        for mode in editor.MODES:
            self.ed.mode = mode
            for via in ("Place", "native"):
                # Edge clips the bottom only, passes the cut, then covers it all.
                for edge, area, cut_area in ((-1000, 780000, 0), (700, 5200000, 1000000),
                                             (2000, 6760000, 1000000)):
                    dx = bg.x + edge - well.right
                    lost = body & R(T(dx, dy) * well)
                    self.assertEqual((lost.area(), (lost & cut).area()), (area, cut_area))
                    self.move(self.p, dx, dy, via=via, reason="M2.BG", fault="INVALID")
                    if via == "native":
                        self.assertEqual(self.ed.last_fault.box, lost.bbox())
                        self.assertEqual(self.ed.last_fault.nets, ("GND",))
                for gap in (4950, 5000, 5050):
                    reason = "WN.AP" if gap < 5000 and mode == "Enforce" else ""
                    self.move(self.p, bg.x-1300-gap-well.right, dy, via=via, reason=reason)

    def test_drain_intrusion_and_existing_short(self):
        self.fixture()
        drain = self.point("M2.D")
        well = self.well(self.p)
        edge = drain.x + 1300 - well.left
        for mode in editor.MODES:
            self.ed.mode = mode
            # WN arrives from the right so it never touches the substrate tie.
            self.move(self.p, edge-300, drain.y-well.center().y, reason="M2.D", fault="INVALID")
            self.move(self.p, edge-1500, drain.y-well.center().y, reason="Short: VDD, Y", fault="SHORT")

    def test_shared_tap_material_and_broken_well(self):
        self.fixture()
        # Existing same-polarity diffusion may already merge with either tie.
        for terminal, layer in (("M2.BG", "AP"), ("M7.BG", "AN")):
            point = self.point(terminal)
            self.top.shapes(self.layer(layer)).insert(B(point.x-2500, point.y-1000,
                                                        point.x-1000, point.y+1000))
        self.ed.refresh()
        self.assertFalse([v for v in self.ed.issues if v.blocking])
        inst = self.inst(self.p)
        center = inst.trans.inverted() * self.point("M7.BG")
        well = inst.cell.shapes(self.layer("WN"))
        original = R(well).merged()
        for extent in (300, 2600):
            lost = B(center.x-1300, center.y-1300, center.x-1300+extent, center.y+1300)
            for mode in editor.MODES:
                self.ed.mode = mode
                self.ed.warned.clear()  # Only the first change is refused.
                before = geometry(self.top)
                self.ed.view.transaction("Remove local well under PMOS body contact")
                well.clear()
                well.insert(original - R(lost))
                self.ed.view.commit()
                self.assertIn("M7.BG", self.ed.rejected)
                self.assertIn("NTAP", self.ed.rejected)
                self.assertEqual(self.ed.last_fault.box, inst.trans * lost)
                self.assertEqual(geometry(self.top), before)

    def test_foreign_gate_through_active(self):
        self.fixture()
        for uid, pin, layer in ((self.n, "M2.D", "AN"), (self.p, "M7.D", "AP")):
            point = self.point(pin)
            drain = next(poly.bbox() for poly in self.ed.base._conductors[layer].each() if poly.inside(point))
            dx = 80000
            x = drain.left + dx
            self.top.shapes(self.layer("GC")).insert(B(x+100, drain.bottom-2000, x+500, drain.top+2000))
            self.ed.refresh()
            for mode in editor.MODES:
                self.ed.mode = mode
                self.move(uid, dx, 0, reason=pin, fault="INVALID")

    def sibling_placement(self):
        self.fixture(hierarchy=True)
        a, b = sorted(schematic._instances(self.top, self.project))
        self.assertEqual(self.inst(a).cell, self.inst(b).cell)
        arrange.place(self.ed, [a, b], x=150000, y=150000, gap=400000)
        arrange.turn(self.ed, b, T(2, True, 0, 0))
        arrange.turn(self.ed, b, T(1, False, 0, 0))
        self.assertTrue(self.inst(b).trans.is_mirror())
        return b, self.well(a), self.point("x2/M2.BG")

    def test_second_occurrence_under_sibling_well(self):
        b, well, bg = self.sibling_placement()
        for mode in editor.MODES:
            self.ed.mode = mode
            for gap in (1000, -2000, 16000):
                self.move(b, well.right+gap-bg.x, 202000-bg.y,
                          reason="x2/M2.BG" if gap < 1300 else "")

    def test_channels_rejects_damaged_source_before_routing_children(self):
        b, well, bg = self.sibling_placement()
        # A real source-placement conflict must be caught before channel
        # routing expands a shared child or replaces the parent transforms.
        layout = editor._trial_layout(self.top)
        top = layout.cell(self.top.name)
        inst = schematic._instances(top, self.project)[b]
        inst.transform(T(well.right-2000-bg.x, 202000-bg.y))
        before = geometry(top)
        with self.assertRaisesRegex(device_guard.BrokenContact, "x2/M2.BG"):
            channels.prepare(top, self.project)
        self.assertEqual(geometry(top), before)

    def test_reopen_and_repair(self):
        self.fixture()
        ed = self.ed
        bg, well = self.point("M2.BG"), self.well(self.p)
        ed.protect = False
        ed.view.transaction("Damage role outside guard")
        self.inst(self.p).transform(T(bg.x+2000-well.right, bg.y-well.center().y))
        ed.view.commit()
        ed.protect = True
        with self.assertRaisesRegex(device_guard.BrokenContact, "M2.BG"):
            ed.fresh()
        ed.refresh()
        self.assertEqual(ed.issues[0].rule, "INVALID")
        window.cm_undo()
        ed.refresh()
        ed.fresh()
        self.assertFalse([v for v in ed.issues if v.blocking])
        window.cm_redo()
        ed.refresh()
        self.assertFalse([v for v in ed.issues if v.blocking])
        self.assertIn("M2.BG", ed.rejected)
        self.assertTrue(window.manager().has_redo())
        # The damaged stream below is an intentional unprotected fixture.
        ed.set_protection(False)
        window.cm_redo()
        ed.set_protection(True)
        ed.refresh()
        self.assertEqual(ed.issues[0].rule, "INVALID")
        for extension in ("gds", "oas"):
            path = self.folder / ("damaged." + extension)
            self.top.layout().write(str(path))
            schematic.save(streams.sidecar(path), self.project, self.top)
            cv = window.create_layout("TR-1um", 1)
            try:
                cv.layout().read(str(path))
                top = cv.layout().cell(self.project["cell"])
                cv.cell = top
                project = schematic.load(streams.sidecar(path), top)
                before = list(ui.panel.editors)
                with self.assertRaisesRegex(device_guard.BrokenContact, "M2.BG"):
                    ui.panel.add_editor(window.current_view(), top, project)
                self.assertEqual(ui.panel.editors, before)
                # A project-less layout has no asserted device contract.
                editor.snapshot(top, None)
            finally:
                window.close_current_view()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BodyRole)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("MOS terminal role controls failed")
