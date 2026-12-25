# SPDX-License-Identifier: GPL-3.0-or-later
"""Rows of the Place dialog, Swap, and layouts that carry a pair link of an older version."""
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import placement, schematic, ui, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "xschem"), str(package / "tests")]
import arrange
import examples
from test_body_role import geometry

panel = ui.panel
place, window = panel.placement, panel.window


class Placement(unittest.TestCase):
    def fixture(self, case):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        source = Path(examples.make(temp.name)[case])
        if case == "mirror":
            source.write_text(source.read_text().replace(" m=1 ", " m=2 ", 1))
        self.ed = panel.generate(source)
        self.addCleanup(window.close_current_view)
        self.addCleanup(place.dialog.hide)
        self.ids = [uid for uid, _, _ in placement.entries(self.ed.top, self.ed.project)]
        return self.ed

    def units(self):
        units = schematic._instances(self.ed.top, self.ed.project)
        return [units[uid] for uid in self.ids]

    def test_rows_keep_their_order(self):
        """Undo can reverse the database order. The rows, and what Pick up takes first, must not change."""
        for case, names in (("mirror", ["M1[0]", "M1[1]", "M2"]), ("array", ["x1[1]", "x1[0]"])):
            with self.subTest(case=case):
                ed = self.fixture(case)
                place.open()
                rows = list(place.rows)
                self.assertEqual([name for _, name in rows], names)
                arrange.place(ed, self.ids, 150000, 150000, 100000)
                window.cm_undo()
                place.open()
                self.assertEqual(place.rows, rows)

    def test_checked_move(self):
        ed = self.fixture("nand")
        for uids, dx in ((self.ids, 1), (self.ids[:1] * 2, 0), ([], 0), (["pg1:none:0"], 0)):
            before = verify.revision(ed.top)
            with self.subTest(uids=uids, dx=dx), self.assertRaises(ValueError):
                placement.move(ed, uids, lambda selected: [pya.Trans(dx, 0) * i.trans for i in selected], "Move")
            self.assertEqual(verify.revision(ed.top), before)
            self.assertFalse(ed.view.is_transacting())
        arrange.place(ed, self.ids, 100000, 100000, 34000)
        self.assertFalse(any(placement.staged(i) for i in self.units()))
        apart = geometry(ed.top)
        a, b = (i.trans for i in self.units()[:2])
        placement.swap(ed, self.ids[:2])
        swapped = geometry(ed.top)
        if self.units()[0].cell_index == self.units()[1].cell_index:
            self.assertEqual([i.trans for i in self.units()[:2]], [b, a])
        self.assertNotEqual(apart, swapped)
        window.cm_undo()
        self.assertEqual(geometry(ed.top), apart)
        window.cm_redo()
        self.assertEqual(geometry(ed.top), swapped)

    def test_old_pair_link(self):
        """Older versions stored Link pair on both units. It has no meaning now and must not get in the way."""
        ed = self.fixture("mirror")
        arrange.place(ed, self.ids, 100000, 100000, 30000)
        with ed.change("Link of an older version"):
            for uid, partner in (self.ids[:2], self.ids[1::-1]):
                schematic._instances(ed.top, ed.project)[uid].set_property(116, f"pg:pair:1:X:160000:{partner}")
        path = self.folder / "linked.gds"
        panel.save(path)
        cv = window.load_layout(str(path), 1)
        self.addCleanup(window.close_current_view)
        panel.attach()
        self.ed = ed = panel.require()
        self.assertEqual(ed.top, cv.cell)
        self.assertIsNotNone(self.units()[0].property(116))
        before = self.units()[1].trans
        arrange.shift(ed, self.ids[0], 0, 60000)
        self.assertEqual(self.units()[1].trans, before)
        self.assertFalse([v for v in ed.issues if v.blocking])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Placement)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Placement failed")
