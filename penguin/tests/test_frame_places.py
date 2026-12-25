# SPDX-License-Identifier: GPL-3.0-or-later
"""The frames after an edit are where the nets meet and where the rule is broken, and hardly larger."""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, main, panel, pya, qt
import plain_circuits
from penguin import open_edits, passing, placement


def area(box):
    return box.width() * box.height()


class FramePlaces(Drawing):
    example = "nand"

    def setUp(self):
        type(self).folder = type(self).folder / self._testMethodName
        self.folder.mkdir()
        super().setUp()

    def drawn(self):
        """The NAND2 of test_draw_plain_nand, M7 on the left and M1 on the right."""
        self.zoom(-70, -60, 170, 110)
        self.place(M3=(0, 0), M2=(12, 0), M7=(0, 28), M1=(12, 28))
        for name, x, y in (("A", -10, 9), ("B", 5, 9), ("Y", 20, 9), ("VDD", 4, 45), ("GND", -2, -10)):
            self.move_port(name, x, y)
        self.zoom(-20, -18, 40, 52)
        for low, high in (("M3.G", "M7.G"), ("M2.G", "M1.G")):
            a, b = self.at(low), self.at(high)
            self.box((a.x - .5, a.y + .6), (b.x + .5, b.y - .6), layer="GC")
            self.box((a.x - 1.7, 7.7), (a.x + .5, 10.3), layer="GC")
            self.instance("cont_g", a.x - 1.7, 9)
        self.box((-11, 15.5), (23, 47), layer="WN")
        self.instance("cont_n", 4, 40)
        self.instance("cont_p", 4, -10)
        for wire in (((-2, 0), (-2, -10), (4, -10)), ((2, 0), (10, 0)), ((-10, 9), (-1.7, 9)), ((5, 9), (10.3, 9)),
                     ((-2, 28), (-2, 40), (10, 40), (10, 28)), ((4, 40), (4, 45)), ((14, 0), (14, 28)),
                     ((2, 28), (2, 19), (14, 19)), ((14, 9), (20, 9))):
            self.path(*wire, width=1.8)
        self.assertFalse(panel.require().issues)

    def frames(self):
        """In µm. Every frame holds a new violation, and every new violation has a frame."""
        boxes = [f.polygon.bbox() for f in panel.passing.frames]
        found = [b.to_dtype(self.ed.dbu) for f in open_edits.troubles(panel.require())
                 for b in passing.spots(f, panel.require())]
        for f in open_edits.troubles(panel.require()):
            print("TROUBLE", f.rule, f.kind, f.layer, f.nets, f.box.to_dtype(self.ed.dbu),
                  [str(e.to_dtype(self.ed.dbu)) for e in f.edges], f.limit, flush=True)
        for b in boxes:
            print("FRAME", b, flush=True)
            # The margin of a frame is 0.3 µm. A frame of several marks may have small gaps.
            inside = pya.Region([s.enlarged(.3, .3).to_itype(.001) for s in found]) & pya.Region(b.to_itype(.001))
            self.assertGreaterEqual(inside.merged().area() * 1e-6, .6 * area(b), str(b))
        for s in found:
            self.assertTrue(any(s.inside(b) for b in boxes), str(s))
        return boxes

    def loose(self, reopen=False):
        """The same circuit with wires that carry no mark, as from a stock KLayout."""
        with self.ed.change("place"):
            plain_circuits.place(self.ed.top, self.ed.project)
            plain_circuits.finish(self.ed.top, self.ed.project)
            for _, inst in placement.staged_units(self.ed.top, self.ed.project):
                inst.delete_property(placement.STAGE)
        panel.refresh()
        if reopen:
            file = self.folder / "loose.gds"
            self.dialog("Export", file)
            self.close()
            pya.MainWindow.instance().load_layout(str(file), 1)
            self.pause()
            panel.buttons["Attach"].click()
            self.pause()
            self.ed, self.view = panel.require(), panel.require().view
            self.canvas = next(w for w in pya.QApplication.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.zoom(-20, -18, 40, 52)
        self.assertTrue(self.ed.project and not self.ed.issues, panel.status.text)
        metal = self.top.shapes(self.top.layout().find_layer(*open_edits.editor.LAYERS["M1"]))
        self.assertFalse([s for s in metal.each() if s.is_path() and open_edits.editor.tag(s, open_edits.editor.NET)])

    def drag(self, start, end):
        """Press, pull and release in Select."""
        self.tool("select")
        self.send(pya.QEvent.MouseMove, *start)
        self.send(pya.QEvent.MouseButtonPress, *start, qt.LeftButton, qt.LeftButton)
        for part in (.2, .6, 1):
            self.send(pya.QEvent.MouseMove, *(a + part * (b - a) for a, b in zip(start, end)), held=qt.LeftButton)
        self.send(pya.QEvent.MouseButtonRelease, *end, qt.LeftButton)

    def on_pads(self, *pads):
        """One frame on each of these drains, and no other short."""
        frames = self.frames()
        shorts = [f for f in open_edits.troubles(panel.require()) if f.rule == "SHORT"]
        self.assertEqual({f.nets for f in shorts}, {("VDD", "Y")})
        self.assertEqual(len(shorts), len(pads))
        for left, right in pads:
            pad = pya.DBox(left, 24, right, 33)
            found = [b for b in frames if b.overlaps(pad)]
            self.assertEqual(len(found), 1, list(map(str, frames)))
            self.assertTrue(found[0].inside(pad.enlarged(1, 1)), str(found[0]))
        self.assertLessEqual(len(frames), 4)

    def moves_of_a_loose_wire(self, reopen):
        self.loose(reopen)
        start = self.revision
        for name in ("drag", "move", "partial", "again"):
            with self.subTest(name):
                before = self.revision
                if name in ("drag", "again"):
                    self.assertEqual(len(self.pick(7, 40)), 1)
                    self.drag((7, 40), (12, 40))
                elif name == "move":
                    self.tool("select")
                    self.key(qt.Key_Escape)
                    self.tool("move")
                    self.click(7, 40)
                    self.click(12, 40)
                else:
                    self.tool("select")
                    self.key(qt.Key_Escape)
                    self.tool("partial")
                    self.click(-2, 35)
                    self.click(3, 35)
                self.committed(before)
                self.shot("loose-" + name)
                self.on_pads(*(((1, 4),) if name == "partial" else ((1, 4), (13, 16))))
                if name == "again":
                    # The next edit starts with a short. The nets are still known.
                    before = self.revision
                    self.tool("select")
                    self.key(qt.Key_Escape)
                    # Esc clears the selection only while the window has the focus, in the first test.
                    self.assertEqual(len(self.pick(12, 40)), 1)
                    self.drag((12, 40), (12, 39))
                    self.committed(before)
                    self.assertEqual(len([f for f in open_edits.troubles(panel.require()) if f.rule == "SHORT"]), 2)
                    break
                self.menu("cm_undo")
                self.ready()
                self.assertEqual(self.revision, start)

    def test_wires_without_a_mark(self):
        self.moves_of_a_loose_wire(False)

    def test_wires_without_a_mark_from_a_file(self):
        self.moves_of_a_loose_wire(True)

    def test_short_in_two_places(self):
        """Both legs of the VDD wire on a drain. The frames are on the two pads."""
        self.drawn()
        before = self.revision
        self.assertEqual(len(self.pick(7, 40)), 1)
        self.tool("move")
        self.click(7, 40)
        self.click(12, 40)
        self.committed(before)
        self.shot("two-shorts")
        self.on_pads((1, 4), (13, 16))

    def test_device_on_device(self):
        """The enclosure of 7 µm marks the diffusion, not the empty well beside it."""
        self.drawn()
        self.move_device("M7", 13, 0)
        self.shot("device-on-device")
        frames = self.frames()
        self.assertIn("AP.WN", {f.rule for f in open_edits.troubles(panel.require())})
        self.assertTrue(1 <= len(frames) <= 6, list(map(str, frames)))
        for b in frames:
            self.assertLess(b.right, 19, str(b))


main(FramePlaces)
