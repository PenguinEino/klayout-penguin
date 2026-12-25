# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default devices
"""Flight lines of a net with many bare gates: the tree of the gates that stay is searched once.

The result must stay the one of a full extraction after the drop, also where the held device covers
or touches such a gate.
"""
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import air_lines, editor, ratsnest, schematic, ui
from penguin.physical import Physical

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
from test_move_guides import carry, dropped, extracted, total

T, C = pya.Trans, pya.ICplxTrans
window = pya.MainWindow.instance()


class GateGuides(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        sheet = examples._Sheet({"IN": "ipin", "GND": "iopin"})
        for i in range(24):
            sheet.nmos(260 * (i % 6), 200 * (i // 6), f"M{i + 1}", f"N{i + 1}", "IN", "GND")
        project = schematic.read(sheet.write(Path(folder.name) / "gates.sch"))
        cv = window.create_layout("TR-1um", 1)
        cls.addClassCleanup(window.close_current_view)
        top = cv.cell = cv.layout().create_cell(project["cell"])
        schematic.apply(top, project, plain=True)
        cls.units = {label: uid for uid, _, label in schematic._devices(project)}
        placed = schematic._instances(top, project)
        for i in range(24):
            # Uneven steps leave no two trees of the same length.
            placed[cls.units[f"M{i + 1}"]].dtrans = pya.DTrans(0, False, 13. * (i % 6) + .1 * i, 26. * (i // 6) + .2 * (i % 5))
        ui.panel.add_editor(window.current_view(), top, project)
        cls.ed = ui.panel.ed

    def test_matches_extraction(self):
        poses = [T(0, 0), T(3000, 1500), T(13000, 0), T(13500, 700), T(1, False, 9000, 21000), T(-14000, 26000),
                 T(2, True, -26000, 1000), T(0, 90000)]
        around = 0
        for held in (["M8"], ["M8", "M9", "M15"]):
            uids = [self.units[name] for name in held]
            carried = carry(self.ed, uids)
            # Twice: the second pass meets what the first one has kept.
            for pose in [C(pose) for pose in poses] * 2:
                with self.subTest(held=held, pose=str(pose)):
                    around += bool(carried._covered(pose))
                    self.assertEqual(total((n, a, b) for n, a, b, _ in carried.lines(pose)),
                                     extracted(dropped(self.ed, uids, pose), carried.nets))
        self.assertGreater(around, 4)   # The held device has covered gates that stay.

    def test_searched_once(self):
        """A motion beside the other gates does not search the lines between them again."""
        carried = carry(self.ed, [self.units["M8"]])
        self.assertGreater(len(carried.standing["IN"][2].parts), 20)
        original, asked = air_lines.tree, []
        self.addCleanup(setattr, air_lines, "tree", original)
        air_lines.tree = lambda *args: asked.append(args) or original(*args)
        far = carried.links(C(T(0, 90000)))
        self.assertFalse(asked)
        self.assertGreater(sum(net == "IN" for net, _, _ in far), 20)

    def test_lines_stay(self):
        """The lines on the canvas follow the wanted ones, and the same ones are not made again."""
        view, lines = self.ed.view, []
        window.show()
        pya.QApplication.processEvents()
        a, b, c = pya.DEdge(0, 0, 5, 5), pya.DEdge(1, 0, 5, 5), pya.DBox(0, 0, 1, 1)
        for wanted in ([(a, ratsnest.REST), (b, ratsnest.REST)], [(a, ratsnest.ACTIVE), (c, ratsnest.REST), (b, ratsnest.LIT)],
                       [(c, ratsnest.REST)], [(b, ratsnest.REST), (a, ratsnest.REST)], []):
            before = list(lines)
            ratsnest.show(lines, view, wanted)
            self.assertEqual([(str(m.shape), m.level) for m in lines], [(str(s), level) for s, level in wanted])
            kept = min(len(before), len(lines))
            self.assertTrue(all(m is n for m, n in zip(before[:kept], lines)))
            self.assertTrue(all(m._destroyed() for m in before[kept:]))
            if lines:
                self.assertEqual([m for m in lines[0].sheet.lines if m in lines], lines)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GateGuides)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Gate guides failed")
