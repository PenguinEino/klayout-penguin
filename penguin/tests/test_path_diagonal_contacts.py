# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic native Add Path events on M1, with electrically distinct islands."""
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, landmarks, path_grid, stock_preview

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_diagonal as diagonal
from test_path_diagonal import P, R, gui, hooks, panel, window


def strip(a, b, offset):
    return pya.Polygon([a, a + offset, b + offset, b])


SIDE = strip(P(-750, -7250), P(9250, 2750), pya.Vector(-1500, 1500))
END = strip(P(8000, 4000), P(12000, 0), pya.Vector(2000, 2000))


class DiagonalContacts(unittest.TestCase):
    mouse, mode, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.state
    start, hover = diagonal.PathDiagonal.start, diagonal.PathDiagonal.hover

    @classmethod
    def setUpClass(cls):
        diagonal.PathDiagonal.setUpClass.__func__(cls)

    def owners(self, polygon):
        return [owners for _, _, owners in self.ed.base._touches("M1", R(polygon))]

    def veto(self, end):
        self.assertTrue(hooks.faults, panel.status.text)
        self.mouse(*end, double=True)
        self.assertTrue(self.ed.guard.vetoed, self.ed.rejected)
        self.assertEqual(self.state(), self.before)

    def detached(self, y, obstacle):
        self.start(obstacle=obstacle, grid="0.05")
        end = (10, y)
        raw = pya.Path([P(0, -8000), P(10000, round(y * 1000))], 2000).polygon()
        self.assertEqual(self.owners(raw), [])
        is_path, preview = self.hover([(0, -8), end])
        self.assertTrue(is_path)
        self.assertEqual(preview, raw)
        # The free angle stays illegal. It is not corrected into the neighbour.
        self.assertIn("ERR01", {f.rule for f in hooks.faults})
        self.veto(end)

    def test_widening(self):
        self.detached(2, SIDE)

    def test_projection_and_widening(self):
        self.detached(1.95, SIDE)

    def test_projection_alone(self):
        # Even the uncorrected 45° Path would touch this strip. Comparing
        # only the widths at the projected endpoint cannot detect this.
        obstacle = strip(P(6000, -600), P(9200, 2600), pya.Vector(-1500, 1500))
        self.detached(1.95, obstacle)
        projected = pya.Path([P(0, -8000), P(10000, 2000)], 2000)
        self.assertEqual(self.owners(projected.polygon()), [{"B"}])

    def two_islands(self, island):
        self.start(obstacle=pya.Box(-2000, -10000, 2000, -6000), grid="0.05")
        # Introduce an existing open after creating the clean fixture.
        editor.put(self.top, "B", {"M1": R(island)})
        self.ed.refresh()
        gui.settle()
        self.before = self.state()

    def axis_rejected(self, start, end, axis, raw_hits, axis_hits, rule):
        def outline(point):
            return pya.Path([P(round(x * 1000), round(y * 1000))
                             for x, y in (start, point)], 2000).polygon()

        raw = outline(end)
        self.assertCountEqual(self.owners(raw), raw_hits)
        self.assertCountEqual(self.owners(outline(axis)), axis_hits)
        self.assertEqual(self.hover([start, end]), (True, raw))
        self.assertIn(rule, {f.rule for f in hooks.faults})
        self.veto(end)

    def test_axis_horizontal(self):
        self.start(obstacle=pya.Box(4000, -7000, 8000, -4000), grid="0.05")
        self.axis_rejected((0, -8), (10, -8.15), (10, -8), [], [{"B"}], "ERR01")

    def test_axis_reverse_mirrored(self):
        self.start(obstacle=pya.Box(2000, -12000, 6000, -9000), grid="0.05")
        self.axis_rejected((10, -8), (0, -7.85), (0, -8), [], [{"B"}], "ERR01")

    def test_axis_vertical(self):
        self.start(obstacle=pya.Box(9000, -4000, 12000, 0), grid="0.05")
        self.axis_rejected((8, -8), (7.85, 2), (8, 2), [], [{"B"}], "ERR01")

    def test_axis_added_island(self):
        self.two_islands(pya.Box(4000, -7000, 8000, -4000))
        self.axis_rejected((0, -8), (10, -8.15), (10, -8), [{"B"}], [{"B"}, {"B"}], "ERR03")

    def test_axis_lost_island(self):
        self.two_islands(pya.Box(4000, -6950, 8000, -4000))
        self.axis_rejected((0, -8), (10, -7.85), (10, -8), [{"B"}, {"B"}], [{"B"}], "ERR03")

    def test_axis_preserves_short(self):
        self.start(obstacle=pya.Box(3000, -3950, 7000, -1000), grid="0.05")
        self.axis_rejected((-8, -5), (8, -4.85), (8, -5), [{"A"}, {"B"}], [{"A"}], "SHORT")

    def test_axis_unlabelled_metal(self):
        self.start(grid="0.05")
        self.shapes.insert(pya.Box(4000, -7000, 8000, -4000))
        self.ed.refresh()
        gui.settle()
        self.before = self.state()
        self.axis_rejected((0, -8), (10, -8.15), (10, -8), [], [set()], "ERR01")

    def test_ruler_side_contact(self):
        self.start(obstacle=pya.Box(4000, -7000, 8000, -4000), grid="0.05")
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = pya.DPoint(10, -8), pya.DPoint(15, -8)
        self.view.insert_annotation(ruler)
        gui.settle()
        self.axis_rejected((0, -8), (10, -8.15), (10, -8), [], [{"B"}], "ERR01")

    def test_cross_layer_side_contact(self):
        self.start(obstacle=pya.Box(4000, -7000, 8000, -4000), grid="0.05")
        editor.put(self.top, "C", {"M2": R(pya.Box(8000, -10000, 12000, -6000))})
        self.view.add_missing_layers()
        self.ed.refresh()
        gui.settle()
        self.before = self.state()
        sources = landmarks.candidates(self.ed, "M1", P(10000, -8150), 200)
        self.assertIn(("M2", "Center"), [(c.source, c.kind) for c in sources])
        self.axis_rejected((0, -8), (10, -8.15), (10, -8), [], [{"B"}], "ERR01")

    def test_pad_replay_indirect_targets(self):
        self.two_islands(pya.Box(4000, -7000, 8000, -4000))
        box = pya.Box
        for k, rect in (("PO", box(-40000, -120000, 40000, -40000)),
                        ("V1", box(-30000, -110000, 30000, -50000))):
            self.top.shapes(self.top.layout().layer(*editor.LAYERS[k])).insert(rect)
        for k in ("M1", "M2"):
            editor.put(self.top, "PAD", {k: R(box(-45000, -125000, 45000, -35000))})
        editor.put(self.top, "C", {"M2": R(box(8000, -10000, 12000, -6000))})
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = pya.DPoint(10, -8), pya.DPoint(15, -8)
        self.view.insert_annotation(ruler)
        self.view.add_missing_layers()
        self.ed.refresh()
        gui.settle()
        self.before = self.state()
        self.assertTrue(self.ed.base.process.needs_snap_replay("M1", box(0, -9000, 10000, -7000)))
        sources = landmarks.candidates(self.ed, "M1", P(10000, -8150), 200)
        self.assertTrue({"Ruler", "M2"} <= {c.source for c in sources}, sources)
        self.axis_rejected((0, -8), (10, -8.15), (10, -8), [{"B"}], [{"B"}, {"B"}], "ERR03")

    def test_selection_cannot_add_second_island(self):
        self.two_islands(pya.Box(4000, -7000, 8000, -4000))
        work = self.ed.base
        raw = R(pya.Path([P(0, -8000), P(10000, -8150)], 2000).polygon())
        trial = R(pya.Path([P(0, -8000), P(10000, -8000)], 2000).polygon())
        before = stock_preview._path_contacts(work, "M1", raw)
        self.assertEqual(len(before), 1)
        self.assertEqual(len(stock_preview._path_contacts(work, "M1", trial)), 2)
        both = stock_preview._path_contacts(work, "M1", trial)
        self.assertFalse(stock_preview._keeps_contacts(work, "M1", both, raw))
        for source, axis in (("M1", "X"), ("Ruler", ""), ("M2", ""), ("M1", "")):
            choice = landmarks.Candidate(P(10000, -8000), "Center", source=source, axis=axis)
            self.assertFalse(stock_preview._keeps_contacts(work, "M1", before, trial, choice))
            self.assertTrue(stock_preview._keeps_contacts(work, "M1", before, raw, choice))

    def test_axis_landmark(self):
        self.start(obstacle=pya.Box(10000, -10000, 14000, -6000), grid="0.05")
        end = (9.95, -8.15)
        raw = pya.Path([P(0, -8000), P(9950, -8150)], 2000)
        self.assertEqual(self.owners(raw.polygon()), [])
        is_path, preview = self.hover([(0, -8), end])
        self.assertTrue(is_path)
        self.assertIn("Midpoint M1 snapped", panel.status.text)
        self.assertEqual(self.owners(preview), [{"B"}])
        self.assertFalse(hooks.faults)
        self.mouse(*end, double=True)
        self.assertFalse(self.ed.guard.vetoed)
        self.assertIn(preview, [s.polygon for s in self.shapes.each() if s.is_path()])

    def test_axis_legal(self):
        self.start(grid="0.05")
        end = (8, -5.15)
        expected = pya.Path([P(-8000, -5000), P(8000, -5000)], 2000)
        self.assertEqual(self.hover([(-8, -5), end]), (True, expected.polygon()))
        self.assertFalse(hooks.faults)
        self.mouse(*end, double=True)
        self.assertFalse(self.ed.guard.vetoed)
        self.assertEqual([s.path for s in self.shapes.each() if s.is_path()], [expected])
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.before)
        window.cm_redo()
        self.assertEqual(self.state(), after)
        for ext in ("gds", "oas"):
            stream = self.folder / ("axis." + ext)
            self.top.write(str(stream))
            layout = pya.Layout()
            layout.read(str(stream))
            top = layout.top_cell()
            shapes = top.shapes(layout.find_layer(*editor.LAYERS["M1"]))
            self.assertEqual([s.path for s in shapes.each() if s.is_path()], [expected])
            self.assertFalse(editor.snapshot(top, None).report(True))

    def test_added_same_net_island(self):
        self.two_islands(strip(P(6000, -500), P(9200, 2700), pya.Vector(-1500, 1500)))
        is_path, preview = self.hover([(0, -8), (10, 2)])
        self.assertTrue(is_path)
        self.assertEqual(self.owners(preview), [{"B"}])
        self.assertIn("changes electrical contacts", panel.status.text)
        self.veto((10, 2))

    def test_lost_same_net_island(self):
        self.two_islands(strip(P(6000, -450), P(9200, 2750), pya.Vector(-1500, 1500)))
        end = (10, 2.2)
        is_path, preview = self.hover([(0, -8), end])
        self.assertTrue(is_path)
        self.assertEqual(self.owners(preview), [{"B"}, {"B"}])
        projected = pya.Path([P(0, -8000), P(10100, 2100)], 2000)
        corrected = path_grid.polygon(projected, self.ed.base.grid)
        self.assertEqual(self.owners(corrected), [{"B"}])
        self.assertIn("ERR03", {f.rule for f in hooks.faults})
        self.veto(end)

    def test_corrected_short(self):
        obstacle = strip(P(-1500, 3000), P(1250, 5750), pya.Vector(-1500, 1500))
        self.start(obstacle=obstacle, grid="0.05")
        raw = pya.Path([P(-8000, -5000), P(2000, 5000)], 2000)
        self.assertEqual(self.owners(raw.polygon()), [{"A"}])
        is_path, preview = self.hover([(-8, -5), (2, 5)])
        self.assertFalse(is_path)
        self.assertCountEqual(self.owners(preview), [{"A"}, {"B"}])
        self.assertEqual(hooks.faults[0].rule, "SHORT")
        self.veto((2, 5))

    def test_direct_landmark(self):
        self.start(obstacle=END, grid="0.05")
        end = (9.95, 1.95)
        raw = pya.Path([P(0, -8000), P(9950, 1950)], 2000)
        self.assertEqual(self.owners(raw.polygon()), [])
        is_path, preview = self.hover([(0, -8), end])
        self.assertFalse(is_path)
        self.assertIn("Midpoint M1 snapped", panel.status.text)
        self.assertEqual(self.owners(preview), [{"B"}])
        self.assertFalse(hooks.faults)
        self.mouse(*end, double=True)
        self.assertFalse(self.ed.guard.vetoed)
        self.assertIn(preview, [s.polygon for s in self.shapes.each()])
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.before)
        window.cm_redo()
        self.assertEqual(self.state(), after)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DiagonalContacts)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Diagonal contact regression")
