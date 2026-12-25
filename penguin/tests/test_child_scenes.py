# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#481 In a child cell, Move, Partial, Paste and the first point of a drawing snap as in a top cell.

The same scenes as test_snap_scenes and test_paste_scenes, after Edit cell. The parent has the cell
turned, mirrored and in another block. Synthetic Qt events, offscreen.
"""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import child_cell
import pya
import test_paste_scenes as paste
import test_snap_scenes as scenes
from penguin import stock_move
from test_drawing_boundaries import compare
from test_path_keepout import B, editor, gui, hooks, panel, qt, window
from test_snap_scenes import OWN, STOP, WALL, marks


class ChildScenes(child_cell.InChild, scenes.Scenes):
    pass


class ChildPaste(child_cell.InChild, paste.PasteScenes):
    pass


class ChildOnly(child_cell.InChild, scenes.Scenes):
    command, carry = gui.StockGui.command, paste.PasteScenes.carry

    def everything(self):
        """All shapes and instances by cell, to see that nothing else has changed."""
        layout = self.top.layout()
        return {cell.name: sorted([str(i) for i in cell.each_inst()] + [f"{k} {s}" for k in layout.layer_indexes()
                                                                        for s in cell.shapes(k).each()])
                for cell in layout.each_cell()}

    def test_parent_at_rest(self):
        """A motion looks at the child, a pointer at rest also at the parent. The click changes the child alone."""
        self.begin([WALL])
        self.metal_in_parent("x4", B(-24000, 9000, -13000, 12000))
        before = self.everything()
        self.grab("move")
        self.assertEqual(self.go(STOP, 9, -5)[0], STOP)
        self.assertEqual(marks(), "1.4")
        # On a busy machine the pointer may count as at rest before this line goes on. So keep
        # what the motion has left on display when the check of the parent begins.
        session, before_rest = hooks.move, []
        check = session.rest

        def rest():
            before_rest.append((time.monotonic() - moved, [f.rule for f in hooks.faults], panel.status.text))
            return check()

        with mock.patch.object(session, "rest", rest):
            for x in (1, 0):
                before_rest.clear()
                moved = time.monotonic()
                self.go(x, 11)
            end = time.monotonic() + 30
            while not before_rest and time.monotonic() < end:
                gui.settle()
                time.sleep(.02)
        self.assertTrue(before_rest, "never at rest")
        waited, faults, status = before_rest[0]
        self.assertGreater(waited, .1)  # The last motion, not an earlier one, starts the time.
        self.assertFalse(faults, status)
        self.assertIn(stock_move._at_rest(), status)
        self.assertIn("SHORT", [f.rule for f in hooks.faults], panel.status.text)
        self.assertNotIn(stock_move._at_rest(), panel.status.text)
        self.mouse(self.at[0], self.at[1] + 11)
        after = self.everything()
        self.assertEqual([name for name in after if after[name] != before[name]], ["KEEP"], panel.status.text)
        self.key(qt.Key_Escape)
        window.cm_undo()
        gui.settle()
        self.assertEqual(self.everything(), before)

    def test_one_after_another(self):
        """The next edit begins before the dock has read the last one. It snaps to what that one has left."""
        self.begin([WALL])
        for _ in range(3):
            self.grab("move")
            self.mouse(self.at[0] + STOP - 5 * self.px, self.at[1] + 9)
            own, = [s.bbox() for s in self.top.shapes(self.index).each() if s.property(editor.NET) == editor.PREFIX + "N0"]
            self.assertEqual(own.right, WALL.left - 1400, panel.status.text)
            # Now the wall comes to the wire, from its other side.
            self.mode("select")
            self.mouse(5, 2)
            self.mode("move")
            self.mouse(5, 2)
            self.mouse(5 + 8, 2, click=False)
            self.mouse(5 + 5 * self.px, 2 + 1, click=False)
            self.assertEqual(marks(), "1.4", panel.status.text)
            self.key(qt.Key_Escape)
            window.cm_undo()
            gui.settle()

    def held(self, tool, x, y, dx):
        """How far this tool brings the first shape, or the side or the copy of it, when the pointer goes there."""
        self.mode("select")
        self.key(qt.Key_Escape)
        if tool == "paste":
            self.carry()
            self.mouse(self.at[0] - 1, self.at[1] - 5, click=False)
            self.mouse(self.at[0] + x + dx * self.px, self.at[1] + y, click=False)
            d = paste.ghosts[0].right - OWN.right
        else:
            self.grab(tool, (-17, -2.5) if tool == "partial" else (-18.5, -2.5))
            self.mouse(self.at[0] + x + dx * self.px, self.at[1] + y, click=False)
            (key, now), = hooks.move.final[2].items()
            d = now.bbox().right - key[1].bbox().right
        self.assertNotIn("unavailable", panel.status.text)
        seen = marks()
        self.key(qt.Key_Escape)
        self.key(qt.Key_Escape)
        return d / 1000, seen

    def test_no_snap_into_parent(self):
        """#530 The outline of the parent attracts nothing, but no snap leads closer to it than a rule allows."""
        beside = B(1900, -9000, 3000, 13000)  # Where the wall of the child holds the shape, 1.3 is left to this.
        for index, name in enumerate(child_cell.POSES):
            for tool in "move", "partial", "paste":
                y = 0 if tool == "partial" else 9
                for box, net, snaps in ((None, "", True), (beside, "P", False), (beside.moved(100, 0), "P", True),
                                        (B(-3000, -9000, 3000, 13000), "P", True)):  # On it either way
                    with self.subTest(name, tool=tool, box=str(box)):
                        self.begin([WALL])
                        panel.context.choice.currentIndex = index
                        if box:
                            self.metal_in_parent(name.rpartition("/")[2], box, net)
                            self.assertEqual(panel.context.current().path, "PARENT/" + name)
                        d, seen = self.held(tool, STOP, y, -5)
                        if snaps:
                            self.assertEqual((d, "1.4" in seen), (STOP, True), panel.status.text)
                        else:
                            self.assertLess(d, STOP - 2 * self.px, panel.status.text)
                            self.assertNotIn("1.4", seen)
                    self.doCleanups()

    def official(self, cell):
        """What the live rules and the unmodified official deck find in this cell, with all cells below it."""
        shapes = pya.Region(cell.begin_shapes_rec(self.index))
        shapes.merge()
        return compare(Path(tempfile.mkdtemp(prefix="deck-", dir=os.environ.get("PENGUIN_RESULTS"))),
                       [("M1", p) for p in shapes.each()])

    def test_official(self):
        """Where a Move and a copy snap, the official deck finds nothing, in the child and in the parent."""
        self.begin([WALL])
        self.grab("move")
        self.assertEqual(self.go(STOP, 9, -5)[0], STOP)
        self.mouse(self.at[0] + STOP - 5 * self.px, self.at[1] + 9)
        self.key(qt.Key_Escape)
        panel.tick()  # A paste waits until the dock has read the last edit, in a top cell as well.
        # A copy goes below the first one, at the spacing to that.
        self.carry(True, at=(self.at[0] + STOP, self.at[1] + 9))
        self.mouse(self.at[0], self.at[1] - 9, click=False)
        self.mouse(self.at[0] - 1.1, self.at[1] - 4.4 - 5 * self.px, click=False)
        self.assertIn("1.4", marks(), panel.status.text)
        self.mouse(self.at[0] - 1.1, self.at[1] - 4.4 - 5 * self.px)
        self.key(qt.Key_Escape)
        gui.settle()
        self.assertEqual(self.top.shapes(self.index).size(), 3)
        for cell in self.top, self.parent.top:
            for found in self.official(cell):
                self.assertFalse(found, cell.name)
        # The same places, too close to metal of the parent beside one copy: wrong in the parent alone.
        self.metal_in_parent("x4", B(8600, -6000, 11600, 10000))
        self.assertEqual([set(found) for found in self.official(self.top)], [set(), set()])
        # The deck has the same distance under two names.
        self.assertEqual([set(found) for found in self.official(self.parent.top)], [{"M1.S1"}, {"M1.S1", "ER0045"}])


if __name__ == "__main__":
    suite = unittest.TestSuite()
    for own, source in ((ChildScenes, scenes.Scenes), (ChildPaste, paste.PasteScenes), (ChildOnly, ChildOnly)):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromNames([n for n in vars(source) if n.startswith("test_")], own))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Child scenes failed")
