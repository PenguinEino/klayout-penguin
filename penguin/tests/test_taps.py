# SPDX-License-Identifier: GPL-3.0-or-later
"""Real TR-1um bulk ties of older versions: ownership, protected edits and strict LVS."""
from collections import Counter
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, taps, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import draw
import examples


B, P, R, V, T = pya.Box, pya.Point, pya.Region, pya.Vector, pya.Trans
window = pya.MainWindow.instance()


def records(top):
    return [i for i in top.each_inst() if taps.identity(i)]


def geometry(top):
    # Native rollback can reorder instances. Keep multiplicity, cell
    # identity, all transformations, conductor geometry and properties.
    layout = top.layout()
    def properties(item):
        return tuple(sorted(item.properties().items()))
    return {cell.cell_index(): (cell.name, properties(cell),
            Counter((i.cell_inst, properties(i)) for i in cell.each_inst()),
            Counter((k, str(s), properties(s)) for k in layout.layer_indexes() for s in cell.shapes(k).each()))
            for cell in layout.each_cell()}


class TapControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        files = examples.make(temp.name)
        cls.inv = schematic.read(files["inv"])
        cls.blocks = schematic.read(files["hierarchy"])

    def fixture(self, *, routed=False, hierarchy=False, path=None):
        project = self.blocks if hierarchy else self.inv
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        if path:
            cv.layout().read(str(path))
            top = cv.layout().cell(project["cell"])
        else:
            top = cv.layout().create_cell(project["cell"])
            schematic.apply(top, project)
            if routed:
                channels.prepare(top, project)
                channels.apply(top, project, channels.plan(editor.snapshot(top, project)))
        cv.cell = top
        ed = editor.Editor(window.current_view(), top, project)
        self.addCleanup(ed.close)
        if hierarchy:
            child = schematic.children(project)[0]
            ed = editor.Editor(ed.view, cv.layout().cell(child["cell"]), child, ed)
            self.addCleanup(ed.close)
        self.ed = ed
        self.top = ed.top
        pads = {a.label: a.point for a in ed.base.anchors}
        self.sub = pads["M2.BG"] + V(-7500, 0)
        self.well = pads["M7.BG"] + V(0, -5000)

    def native(self, change, reason=None):
        ed = self.ed
        before = geometry(self.top)
        ed.rejected = ""
        ed.view.transaction("Tap native control")
        try:
            change()
        except BaseException:
            ed.view.cancel_transaction()
            raise
        ed.view.commit()
        self.assertFalse(ed.view.is_transacting())
        if reason:
            self.assertIn(reason, ed.rejected)
            self.assertEqual(geometry(self.top), before)
        else:
            self.assertFalse(ed.rejected)
        ed.refresh()

    def test_strict_and_reopened_undo(self):
        self.fixture(routed=True)
        for kind, net, point, role in (("cont_p", "GND", self.sub, "PTAP"), ("cont_n", "VDD", self.well, "NTAP")):
            before = verify.revision(self.top)
            draw.tap(self.ed, kind, net, point)
            after = verify.revision(self.top)
            self.assertNotEqual(before, after)
            for layer in (role, "CO", "M1"):
                self.assertEqual(self.ed.base.probe(layer, point), {net})
            self.assertFalse(self.ed.issues)
            window.cm_undo()
            self.assertEqual(verify.revision(self.top), before)
            window.cm_redo()
            self.assertEqual(verify.revision(self.top), after)
            self.ed.refresh()
        self.assertEqual(len(records(self.top)), 2)
        out = Path(os.environ.get("PENGUIN_RESULTS", self.folder)) / "tap-core"
        # These two taps have no extra metal straps. The deck connects
        # the substrate globally and the well through the real N+ active.
        report = verify.run(self.top, self.ed.project, out)
        self.assertEqual(report["drc_count"], 0)
        self.assertTrue(report["lvs_match"])
        self.assertIn("strict_stdcel_pins=true", report["commands"][1])
        self.assertEqual((Path(report["directory"]) / "reference.spice").read_text(), self.inv["spice"])
        print("Two unstrapped bulk ties", report["directory"], flush=True)
        source = self.top
        for ext in ("gds", "oas"):
            with self.subTest(ext=ext):
                path = out / ("reopen." + ext)
                source.layout().write(str(path))
                self.fixture(path=path)
                self.assertEqual({taps.identity(i) for i in records(self.top)}, {("cont_p", "GND"), ("cont_n", "VDD")})
                self.assertFalse(self.ed.issues)
                self.native(lambda: records(self.top)[0].delete(), "identity changed")

    def test_marker_and_well_retention(self):
        self.fixture()
        draw.tap(self.ed, "cont_n", "VDD", self.well)
        def shift(dx):
            inst = schematic._instances(self.top, self.inv)["pg1:M7:0"]
            inst.transform(T(dx, 0))
        for mode in editor.MODES:
            self.ed.mode = mode
            self.native(lambda: records(self.top)[0].delete_property(taps.PROPERTY), "identity")
            self.native(lambda: records(self.top)[0].set_property(taps.PROPERTY, "penguin:tap1:cont_n:Y"),
                        "WN belongs to VDD")
            self.native(lambda: records(self.top)[0].delete(), "identity changed")
            self.native(lambda: shift(2050), "AN.WN")
            self.native(lambda: shift(30000), "inside WN")
        self.native(lambda: shift(100))
        self.assertEqual(self.ed.base.probe("M1", self.well), {"VDD"})

    def test_tap_without_marker(self):
        """Imported geometry missing the marker still conducts."""
        self.fixture()
        draw.tap(self.ed, "cont_p", "GND", self.sub)
        editor.put(self.top, "GND", {"M1": R(B(self.sub, self.sub).enlarged(1000))})
        records(self.top)[0].delete_property(taps.PROPERTY)
        self.ed.refresh()
        self.assertEqual(self.ed.base.probe("CO", self.sub), {"GND"})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TapControls)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Tap controls failed")
