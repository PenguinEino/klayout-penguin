# SPDX-License-Identifier: GPL-3.0-or-later
"""An edit shows every violation of what it moved or changed, also one that was there before.

The owner moved an NMOS close to a well, saw the frame, moved it a little and saw none (2026-12-25).
"""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import D, Drawing, app, main, panel, pya, qt
from penguin import editor, open_edits, schematic


class InvolvedFrames(Drawing):
    example = "inv"

    def setUp(self):
        self.folder = type(self).folder / self._testMethodName
        self.folder.mkdir()
        super().setUp()
        self.zoom(-40, -30, 80, 50)
        self.place(M7=(0, 20), M2=(45, 0))
        self.box((-14, 7), (14, 33), layer="WN")  # The PMOS in its well.
        self.ready()
        self.assertFalse(self.rules())

    def by_grid(self):
        """Put things where the pointer is, not beside their neighbors."""
        panel.snap.checked = False
        self.addCleanup(setattr, panel.snap, "checked", True)

    def rules(self):
        """What the frames stand for."""
        self.ready()
        self.assertEqual(len(panel.passing.frames), len(panel.passing.marked))
        return sorted({f.rule for _, faults in panel.passing.marked for f in faults})

    def drawn(self, layer):
        shapes = self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer]))
        return [s.dbbox() for s in shapes.each() if not s.is_text()]

    def broken(self):
        return {f.rule for f in open_edits.troubles(panel.require())}

    def take(self, x, y):
        self.tool("select")
        self.key(qt.Key_Escape)
        self.click(x, y)
        self.assertEqual(self.view.selection_size(), 1, (x, y))

    def carry(self, how, p, dx, dy):
        """Two clicks with Move, or one drag with Select. Both may land on anything."""
        before = self.revision
        if how == "move":
            self.tool("select")
            self.key(qt.Key_Escape)
            self.tool("move")
            self.click(p.x, p.y)
            for part in (.3, .7):
                self.hover(p.x + dx * part, p.y + dy * part)
            self.assertFalse(panel.passing.frames)
            self.click(p.x + dx, p.y + dy)
        else:
            self.take(p.x, p.y)
            self.pause(.3)
            self.send(pya.QEvent.MouseButtonPress, p.x, p.y, qt.LeftButton, qt.LeftButton)
            for part in (.1, .3, .7, 1):
                self.send(pya.QEvent.MouseMove, p.x + dx * part, p.y + dy * part, held=qt.LeftButton)
            self.assertFalse(panel.passing.frames)
            self.send(pya.QEvent.MouseButtonRelease, p.x + dx, p.y + dy, qt.LeftButton)
        self.committed(before)

    def device(self, how, name, dx, dy):
        self.carry(how, self.body(name), dx, dy)

    def near(self):
        """The NMOS close to the well on its left."""
        self.device("move", "M2", 14 + 1.85 + 7 - 45, 15)
        self.assertEqual(self.rules(), ["WN.AN"])

    def test_the_same_device_again(self):
        for how in ("move", "drag"):
            with self.subTest(how):
                start = self.revision
                p = self.body("M2")
                self.device(how, "M2", 14 + 1.85 + 7 - p.x, 15 - p.y)
                self.assertEqual(self.rules(), ["WN.AN"])
                self.shot(how + "-once")
                for way in ((0, 5), (1, 0), (0, -9)):
                    before = self.revision
                    self.device(how, "M2", *way)
                    self.assertEqual(self.rules(), ["WN.AN"], way)
                    self.shot(how + "-again")
                self.menu("cm_undo")
                self.ready()
                self.assertEqual(self.revision, before)
                self.assertIn("WN.AN", self.broken())
                self.assertFalse(panel.passing.frames)
                self.device(how, "M2", 20, 0)
                self.assertFalse(self.rules() or self.broken() & {"WN.AN"})
                for _ in range(4):
                    self.menu("cm_undo")
                self.ready()
                self.assertEqual(self.revision, start)

    def frames(self, rule):
        """The violations of this rule that a frame stands for."""
        self.ready()
        return [f for _, faults in panel.passing.marked for f in faults if f.rule == rule]

    def test_only_what_the_edit_touched(self):
        """Other shapes, on top of the violation or exactly along its edge, do not bring it back."""
        self.near()
        self.by_grid()
        self.box((40, -20), (44, -10))
        self.assertIn("WN.AN", self.broken())
        # M1 with one side exactly on the edge of the well, right at the violation.
        self.zoom(5, -30, 55, 25)
        well, = self.drawn("WN")
        pad = max(self.drawn("M1"), key=lambda b: b.height())
        self.carry("move", pad.center(), well.right - pad.left, 25)
        pad = max(self.drawn("M1"), key=lambda b: b.height())
        self.assertAlmostEqual(pad.left, well.right)
        self.assertNotIn("WN.AN", self.rules())
        self.carry("drag", pad.center(), 0, -30)
        self.assertNotIn("WN.AN", self.rules())
        # Drawing is not an edit of something.
        self.box((44, -20), (48, -10), layer="GC")
        self.assertFalse(self.rules())
        self.assertIn("WN.AN", self.broken())
        # Nor does a removal show what the rest had before.
        self.take(46, -15)
        self.menu("cm_delete")
        self.assertFalse(self.rules())
        self.take(pad.center().x, pad.center().y - 30)
        self.menu("cm_delete")
        self.assertFalse(self.rules())
        self.assertIn("WN.AN", self.broken())
        self.shot("deleted")

    def test_the_well_beside_it(self):
        """The other side of the violation moves, slides along or is stretched."""
        self.near()
        for way in ((0, 3), (-.5, 0)):
            self.carry("move", D(-12, 30), *way)
            self.assertIn("WN.AN", self.rules(), way)
        before = self.revision
        self.partial((13.5, 20), (13, 20))
        self.assertNotEqual(self.revision, before)
        self.assertIn("WN.AN", self.rules())
        self.shot("stretched")

    def test_other_edits(self):
        self.near()
        p = self.body("M2")
        for name, run in (("rotate", lambda: self.menu("cm_sel_rot_cw")), ("flip", lambda: self.menu("cm_sel_flip_y")),
                          ("width", lambda: self.wider())):
            before = self.revision
            self.take(p.x, p.y)
            run()
            self.committed(before)
            self.assertIn("WN.AN", self.rules(), name)
            self.menu("cm_undo")
            self.ready()
            self.assertFalse(panel.passing.frames)
        # A copy has violations of its own. The first one stays unmarked.
        self.take(p.x, p.y)
        self.menu("cm_copy")
        before = self.revision
        self.menu("cm_paste_interactive")
        self.hover(p.x, p.y - 8)
        self.click(p.x, p.y - 8)
        self.committed(before)
        self.shot("pasted")
        # The edge of the NMOS is the right one of the two.
        sides = [max(e.bbox().center().x for e in f.edges) for f in self.frames("WN.AN")]
        self.assertTrue(sides)
        heights = [e.bbox().center().y * self.ed.dbu for f in self.frames("WN.AN") for e in f.edges
                   if e.bbox().center().x in sides]
        self.assertTrue(all(y < p.y - 4 for y in heights), heights)

    def wider(self):
        ed = panel.require()
        self.view.transaction("Apply changes")
        schematic._instances(ed.top, ed.project)[schematic._uid("M2", 0)].change_pcell_parameter("w", 9.0)
        self.view.commit()

    def test_wires(self):
        """Two wires too close: either one, by either tool, but not a third one that joins them."""
        self.by_grid()
        self.box((40, -24), (43, -8))
        self.box((46, -24), (49, -8))
        self.carry("move", D(47.5, -14), -2.5, 0)
        self.assertEqual(self.rules(), ["M1.S1"])
        for grab, way in ((D(45, -14), (0, 3)), (D(41.5, -14), (0, -2)), (D(45, -14), (.2, 0))):
            self.carry("move", grab, *way)
            self.assertEqual(self.rules(), ["M1.S1"], way)
        self.partial((46.7, -14), (49, -14))  # Its other side.
        self.assertEqual(self.rules(), ["M1.S1"])
        self.shot("wires")
        self.box((60, -24), (63, -16))
        self.carry("move", D(61.5, -18), 48 - 60, 0)  # Joins the right one from outside.
        self.assertFalse(self.rules())
        self.assertIn("M1.S1", self.broken())
        self.carry("move", D(41.5, -14), -6, 0)
        self.assertFalse(self.rules() or "M1.S1" in self.broken())

    def test_not_finished_is_not_wrong(self):
        """A PMOS that waits for its well may be moved about without a frame each time."""
        self.take(-12, 30)
        self.menu("cm_delete")
        self.assertTrue(self.rules())  # The edit broke it.
        self.device("move", "M7", 4, 3)
        self.assertFalse(self.rules())
        self.assertIn("GA.BG", self.broken())


main(InvolvedFrames)
