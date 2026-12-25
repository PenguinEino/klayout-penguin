# SPDX-License-Identifier: GPL-3.0-or-later
"""Shift a section of a wire with native Partial events. Its neighbours follow."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, stock_preview, ui, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "xschem"), str(package / "tests")]
import examples
import test_keep_connected as keep
import test_partial_band as band
import test_stock_gui as gui

window, panel, hooks = gui.window, ui.panel, stock_preview.hooks
B, P, R = pya.Box, pya.Point, pya.Region
SHIFT = gui.qt.ShiftModifier


def wire(*boxes, net="A", layer="M1"):
    return [(net, layer, B(*box)) for box in boxes]


# An open rectangle: the middle section runs along y = 0 from x = -10 to 10.
LEFT, MIDDLE, RIGHT = (-10900, -900, -9100, 12000), (-10900, -900, 10900, 900), (9100, -900, 10900, 12000)
ENDS = [("M1", P(-10000, 11000)), ("M1", P(10000, 11000))]


class Drag(band.Band):
    """Only the cases below. The band cases keep their own suite."""

    def open(self, *args, **kwargs):
        super().open(*args, **kwargs)
        panel.keep.checked = True

    def draw(self, wires, paths=(), polygons=()):
        """Keep the drawn primitives. put() would merge touching boxes."""
        self.open([])
        with self.ed.change("wires"):
            for net, layer, value in (*wires, *paths, *polygons):
                shape = self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer])).insert(value)
                shape.set_property(editor.NET, editor.PREFIX + net)
        panel.tick()
        gui.settle()
        self.assertFalse(self.ed.issues, [i.message for i in self.ed.issues])
        self.original = self.state()

    def region(self, layer="M1"):
        return R(self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer]))).merged()

    def move(self, picks, dx, dy, legal=True):
        self.grab(picks, (dx, dy))
        self.mouse(picks[0][0] + dx, picks[0][1] + dy)
        gui.settle()
        self.assertEqual(self.state() != self.original, legal, (self.ed.rejected, panel.status.text))
        self.view.cancel()

    def together(self, points, net="A"):
        self.ed.refresh()
        found = {self.ed.base._cluster(k, p) for k, p in points}
        self.assertEqual(len(found), 1)
        self.assertNotIn(None, found)
        for k, p in points:
            self.assertEqual(self.ed.base.probe(k, p), {net})
        self.assertFalse(self.ed.issues, [i.message for i in self.ed.issues])

    def undo(self):
        moved = self.state()
        window.cm_undo()
        gui.settle()
        self.assertEqual(self.state(), self.original)
        window.cm_redo()
        gui.settle()
        self.assertEqual(self.state(), moved)
        window.cm_undo()
        gui.settle()
        self.assertEqual(self.state(), self.original)

    BOX = [(0, 0.9), (0, -0.9)]  # Both long edges

    def test_boxes(self):
        self.draw(wire(LEFT, MIDDLE, RIGHT))
        for dy in (4, -5):
            with self.subTest(dy=dy):
                self.move(self.BOX, 0, dy)
                y = dy * 1000
                self.assertTrue((self.region() ^ R([pya.Polygon(B(*b)) for b in (
                    (-10900, y - 900, -9100, 12000), (-10900, y - 900, 10900, y + 900),
                    (9100, y - 900, 10900, 12000))]).merged()).is_empty())
                self.assertEqual(self.top.shapes(self.top.layout().layer(*editor.LAYERS["M1"])).size(), 3)
                self.together(ENDS)
                self.undo()

    def test_overlapping_shapes_are_one_wire(self):
        """#306: a second box along the section, 0.4 µm lower. Either one takes the whole wire."""
        for mode in ("While drawing", "Enforce"):
            for low, top in ((-.9, .9), (-1.3, .7)):
                for dy in (4, -6):
                    with self.subTest(mode=mode, top=top, dy=dy):
                        self.draw(wire(LEFT, MIDDLE, RIGHT, (-10900, -1300, 10900, 700)))
                        panel.mode.currentText = mode
                        self.move([(0, top), (0, low)], 0, dy)
                        self.together(ENDS)
                        self.assertTrue((R(B(-9000, -1300, 9000, 900).moved(0, dy * 1000)) - self.region()).is_empty())
                        self.undo()
                    self.doCleanups()
        self.open([])

    def test_path_between_other_shapes(self):
        path = pya.Path([P(-10000, 0), P(10000, 0)], 1800, 900, 900)
        self.draw(wire(LEFT, RIGHT), [("A", "M1", path)])
        self.move([(0, 0)], 0, 4)
        self.together(ENDS)
        self.assertEqual([s.path for s in self.top.shapes(self.top.layout().layer(*editor.LAYERS["M1"])).each()
                          if s.is_path()], [path.moved(0, 4000)])
        self.undo()

    def test_one_path(self):
        points = [P(-10000, 12000), P(-10000, 0), P(10000, 0), P(10000, 12000)]
        self.draw((), [("A", "M1", pya.Path(points, 1800))])
        self.move([(0, 0)], 0, 4)
        self.together(ENDS)
        self.undo()

    def test_branch(self):
        """A box or a polygon branches off the shifted path."""
        points = [P(-10000, 12000), P(-10000, 0), P(10000, 0), P(10000, 12000)]
        branch = B(-900, -12000, 900, 900)
        for value in (branch, pya.Polygon([P(-900, -12000), P(-900, 900), P(900, 900), P(900, -10000),
                                          P(4000, -10000), P(4000, -12000)])):
            with self.subTest(value=str(value)):
                self.draw(wire(), [("A", "M1", pya.Path(points, 1800))], [("A", "M1", value)])
                for dy in (4, -4):
                    self.move([(5, 0)], 0, dy)
                    self.together([*ENDS, ("M1", P(0, -11500))])
                    self.undo()

    def test_polygon_section(self):
        hull = [P(-10900, -900), P(-10900, 900), P(10900, 900), P(10900, -900)]
        self.draw(wire(LEFT, RIGHT), (), [("A", "M1", pya.Polygon(hull + [P(10900, -900)])),
                                           ("A", "M1", B(-900, -12000, 900, -900))])
        self.move([(5, 0.9), (5, -0.9)], 0, -4)
        self.together([*ENDS, ("M1", P(0, -11500))])
        self.undo()

    def via(self, x, y):
        return [("A", "V1", B(x - 700, y - 700, x + 700, y + 700)),
                ("A", "M1", B(x - 1700, y - 1700, x + 1700, y + 1700)),
                ("A", "M2", B(x - 1700, y - 1700, x + 1700, y + 1700))]

    def test_vias_stay(self):
        """A cut at the end and one under the section keep their metal."""
        path = pya.Path([P(-10000, 0), P(10000, 0)], 1800, 900, 900)
        self.draw([*self.via(-10000, 0), *self.via(0, 0), ("A", "M2", B(-1700, -12000, 1700, 1700)),
                   ("A", "M2", B(-11700, -1700, -8300, 12000)), *wire(RIGHT)], [("A", "M1", path)])
        cuts, m2 = self.region("V1"), self.region("M2")
        points = [("M2", P(0, -11000)), ("M2", P(-10000, 11000)), ("M1", P(10000, 11000))]
        self.together(points)
        for dy in (5, -5):
            with self.subTest(dy=dy):
                self.move([(5, 0)], 0, dy)
                self.together(points)
                self.assertTrue((self.region("V1") ^ cuts).is_empty())
                self.assertTrue((self.region("M2") ^ m2).is_empty())
                for x in (-10000, 0):
                    self.assertTrue((R(B(x - 1700, -1700, x + 1700, 1700)) - self.region()).is_empty())
                self.undo()

    def test_section_ends_at_a_via(self):
        """The straight wire behind the via keeps its place."""
        paths = [("A", "M1", pya.Path([P(-14000, 0), P(0, 0)], 1800, 900, 900)),
                 ("A", "M1", pya.Path([P(0, 0), P(14000, 0)], 1800, 900, 900))]
        self.draw([*self.via(0, 0), ("A", "M1", B(13100, -900, 14900, 12000))], paths)
        self.move([(8, 0)], 0, 4)
        points = [("M1", P(-13000, 0)), ("M1", P(14000, 11000)), ("M2", P(0, 0))]
        self.together(points)
        self.assertTrue((R(B(-14000, -900, 0, 900)) - self.region()).is_empty())
        self.undo()

    def test_neighbour_stops_it(self):
        other = ("B", "M1", B(-5000, 6000, 5000, 7800))
        self.draw([*wire(LEFT, MIDDLE, RIGHT), other])
        self.grab(self.BOX, (0, 1))
        run = band.finish(self)
        # 1.4 µm to the other wire: 6.0 - 1.4 - 0.9
        self.assertEqual((run.high.shift, run.high.fault.rule), (3700, "M1.S1"))
        self.assertTrue(hooks.follow_marks)
        self.move(self.BOX, 0, 3.7)
        self.together(ENDS)
        window.cm_undo()
        gui.settle()
        self.move(self.BOX, 0, 3.8, legal=False)
        self.assertIn("M1", panel.status.text)
        # Snap keeps the wire at the end of the range.
        panel.snap.checked = True
        self.grab(self.BOX, (0, 1))
        band.finish(self)
        self.mouse(0, 0.9 + 4.6, click=False)
        self.mouse(0, 0.9 + 4.6)
        gui.settle()
        self.assertNotEqual(self.state(), self.original, panel.status.text)
        self.assertTrue((self.region() & R(B(-3000, 2800, 3000, 4600)) ^ R(B(-3000, 2800, 3000, 4600))).is_empty())
        self.together(ENDS)

    def test_short_branch_stops_it(self):
        """The section cannot pass the far end of an arm that is held there."""
        self.draw([*wire(MIDDLE, RIGHT, (-10900, -900, -9100, 5000)), *self.via(-10000, 5000),
                   ("A", "M2", B(-11700, 3300, -8300, 14000))])
        self.move(self.BOX, 0, 11, legal=False)
        self.together([("M2", P(-10000, 13000)), ("M1", P(10000, 11000))])

    def test_enclosure_stops_it(self):
        """Without Keep connected the metal would leave the cut."""
        self.draw([("A", "V1", B(-700, -700, 700, 700)), ("A", "M2", B(-1700, -1700, 1700, 12000)),
                   *wire((-10000, -1700, 10000, 1700))])
        panel.keep.checked = False
        self.move([(5, 1.7), (5, -1.7)], 0, 1.2, legal=False)
        self.assertRegex(panel.status.text, "V1|M1")
        panel.keep.checked = True
        self.move([(5, 1.7), (5, -1.7)], 0, 6)
        self.together([("M2", P(0, 11000)), ("M1", P(9000, 6000))])

    SLOPE = [P(-18000, 9100), P(-16700, 10400), P(-7200, 900), P(12000, 900), P(12000, -900), P(-8000, -900)]

    def test_slanted_polygon(self):
        """45° parts keep their angle and grid, or the wire stays."""
        self.draw(wire(RIGHT), (), [("A", "M1", pya.Polygon(self.SLOPE))])
        points = [("M1", P(10000, 11000)), ("M1", P(-16700, 9700))]
        self.move([(2, 0.9), (2, -0.9)], 0, 2)
        self.together(points)
        for e in self.region().edges().each():
            self.assertTrue(not e.dx() or not e.dy() or abs(e.dx()) == abs(e.dy()), e)
        self.undo()

    def test_slanted_neighbour_is_not_cut(self):
        slope = [*self.SLOPE[:3], P(-7200, -900), P(-8000, -900)]
        self.draw(wire(RIGHT, (-8000, -900, 10900, 900)), (), [("A", "M1", pya.Polygon(slope))])
        self.move([(2, 0.9), (2, -0.9)], 0, -8, legal=False)
        self.together([("M1", P(10000, 11000)), ("M1", P(-16700, 9700))])

    def test_width_edge_stays_ordinary(self):
        """One edge still changes the width of a box."""
        self.draw(wire(LEFT, MIDDLE, RIGHT))
        self.move([(0, -0.9)], 0, -1)
        self.assertTrue((R(B(-9000, -1900, 9000, 900)) - self.region()).is_empty())


class Routed(keep.KeepConnected):
    """Shift sections of a routed NAND and sign it off."""

    def test_nand_sections(self):
        self.fixture()
        panel.snap.checked = False
        self.view.set_config("edit-grid", "0.05")
        before, moved = keep.groups(self.ed), 0
        index = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])
        sections = sorted((s.bbox() for s in self.ed.top.shapes(index).each()
                           if s.bbox().height() > 6 * s.bbox().width()), key=lambda b: (b.left, b.bottom))
        self.assertGreater(len(sections), 4)
        for box in sections:
            for dx in (2, -2):
                state = verify.revision(self.ed.top)
                self.view.cancel()
                self.mode("partial")
                y = box.top / 1000 - 6.3  # Clear of the devices
                self.mouse(box.right / 1000, y, mods=SHIFT)
                self.mouse(box.left / 1000, y, mods=SHIFT)
                self.mouse(box.right / 1000, y)
                self.mouse(box.right / 1000 + dx, y, click=False)
                self.mouse(box.right / 1000 + dx, y)
                keep.settle()
                self.view.cancel()
                panel.tick()
                self.assertEqual(keep.groups(self.ed), before)
                self.assertFalse(self.ed.issues, [i.message for i in self.ed.issues])
                if verify.revision(self.ed.top) != state:
                    moved += 1
                    break
        print("Moved sections", moved, "of", len(sections), flush=True)
        self.assertGreater(moved, 2)
        self.signoff()


    def test_shared_cell(self):
        """The section of a child wire moves only if every caller accepts it."""
        self.fixture("hierarchy")
        root = self.ed
        block = next(iter(schematic._instances(root.top, root.project).values()))
        panel.scope.currentText = block.cell.name
        panel.buttons["Edit cell"].click()
        child = panel.ed
        self.assertIs(child.parent, root)
        self.ed, self.view = child, child.view
        panel.snap.checked = False
        box = child.top.bbox()
        x, y = box.center().x // 50 * 50, box.top // 50 * 50 + 120000
        net = next(a.net for a in child.base.anchors)
        with child.change("wires"):
            shapes = child.top.shapes(child.top.layout().find_layer(*editor.LAYERS["M1"]))
            for part in (LEFT, MIDDLE, RIGHT):
                shapes.insert(B(*part).moved(x, y)).set_property(editor.NET, editor.PREFIX + net)
        self.show_all()
        root.refresh()
        root_groups, state = keep.groups(root), verify.revision(root.top)
        at, up = x / 1000, (y + 900) / 1000
        for dy, legal in ((3, True), (30, False)):
            self.view.cancel()
            self.mode("partial")
            self.mouse(at, up, mods=SHIFT)
            self.mouse(at, up - 1.8, mods=SHIFT)
            self.mouse(at, up)
            self.mouse(at, up + dy, click=False)
            self.mouse(at, up + dy)
            keep.settle()
            self.view.cancel()
            self.assertEqual(verify.revision(root.top) != state, legal, (child.rejected, panel.status.text))
            child.refresh()
            root.refresh()
            self.assertEqual(keep.groups(root), root_groups)
            points = [P(x - 10000, y + 11000), P(x + 10000, y + 11000)]
            self.assertEqual(len({child.base._cluster("M1", p) for p in points}), 1)
            if legal:
                self.command("cm_undo")
                self.assertEqual(verify.revision(root.top), state)
                child.refresh()
                root.refresh()

    def test_response(self):
        """Time of one hover event and of the commit, with the wires following or not."""
        import time
        self.fixture()
        panel.snap.checked = False
        index = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])
        box = max((s.bbox() for s in self.ed.top.shapes(index).each() if s.bbox().height() > 4 * s.bbox().width()),
                  key=lambda b: b.height())
        x, y = box.right / 1000, box.center().y / 1000 + 0.3
        for on in (False, True):
            panel.keep.checked = on
            self.view.cancel()
            self.mode("partial")
            self.mouse(x, y, mods=SHIFT)
            self.mouse(box.left / 1000, y, mods=SHIFT)
            self.mouse(x, y)
            spans = []
            for i in range(60):
                start = time.perf_counter()
                self.mouse(x + 0.1 * (i % 13 - 6), y, click=False)
                spans.append(time.perf_counter() - start)
            spans.sort()
            print(f"RESPONSE keep {on}: hover event p50 {spans[30] * 1000:.0f} p95 {spans[56] * 1000:.0f} ms", flush=True)
        self.view.cancel()


suite = unittest.TestSuite(
    [Drag(name) for name in unittest.defaultTestLoader.getTestCaseNames(Drag) if name in vars(Drag)]
    + [Routed(name) for name in vars(Routed) if name.startswith("test")])
if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
    raise RuntimeError("Wire drag failed")
