# SPDX-License-Identifier: GPL-3.0-or-later
"""#396 After a tool has ended, in any way, Undo and Redo belong to the last finished edit.

Mouse events on the canvas, and keys through the input path of Qt.
"""
# penguin: default mode
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_draw_steps as steps
from real_keys import press
from test_draw_steps import REDO, UNDO
from test_path_keepout import B, gui, hooks, panel, qt, window

ESCAPE, ENTER = int(qt.Key_Escape), int(qt.Key_Return)
FREE = -7, -8
BLOCKED = -5.5, 0  # Too close to the box of net B
# How often Undo stays in the unfinished work: the placed points, or the whole drag. The next
# instance only shows what a click would place.
STEPS = {"path": 2, "polygon": 3, "box": 1, "ruler": 1, "move": 1, "carry": 1, "hold": 1, "partial": 1,
         "paste": 1, "duplicate": 1, "instance": 0}


class After(unittest.TestCase):
    mouse, mode, start, command = (gui.StockGui.mouse, gui.StockGui.mode, steps.Steps.start, gui.StockGui.command)
    setUpClass = classmethod(steps.Steps.setUpClass.__func__)
    open, shapes = steps.Steps.open, steps.Steps.shapes

    def design(self):
        return (sorted((str(s), s.prop_id) for s in self.top.shapes(self.index).each()),
                sorted(str(i) for i in self.top.each_inst()), sum(1 for _ in self.view.each_annotation()))

    def fixture(self):
        """Two finished edits. The last one is the box at (-11, 11)."""
        # A new tab clears the history of all of them. So it is there before.
        window.create_layout("TR-1um", 1)
        self.spare = window.current_view_index
        self.addCleanup(window.close_current_view)
        self.open()
        layout = self.top.layout()
        self.child = layout.create_cell("CHILD")
        self.child.shapes(self.index).insert(B(-1500, -1500, 1500, 1500))
        self.other = layout.create_cell("ELSEWHERE")
        panel.tick()
        self.mode("box")
        self.mouse(9, 9)
        self.mouse(13, 13)
        self.old = self.design()
        self.mouse(-13, 9)
        self.mouse(-9, 13)
        self.new = self.design()
        self.assertEqual(len(self.new[0]), len(self.old[0]) + 1, panel.status.text)

    # The tools, each left in the middle. ``to`` is where the pointer rests.

    def path(self, to):
        self.mode("path")
        self.mouse(-13, -8)
        self.mouse(-13, -12)
        self.mouse(*to, click=False)

    def polygon(self, to):
        self.mode("polygon")
        for at in ((-13, -14), (-13, -8), (-8, -8)):
            self.mouse(*at)
        self.mouse(*to, click=False)

    def box(self, to):
        self.mode("box")
        self.mouse(-13, -12)
        self.mouse(*to, click=False)

    def ruler(self, to):
        self.mode("ruler")
        self.mouse(-13, -12)
        self.mouse(*to, click=False)

    def select(self):
        self.mode("select")
        self.mouse(-11, 11)
        self.assertEqual(self.view.selection_size(), 1)

    def move(self, to):
        self.select()
        self.mode("move")
        self.mouse(-11, 11)
        self.mouse(*to, click=False)

    def carry(self, to):
        """M, as from Pick up"""
        self.select()
        self.command("cm_sel_move_interactive")
        self.mouse(*to, click=False)

    def hold(self, to):
        """Dragged in Select with the button down"""
        self.select()
        for kind, button, at in ((pya.QEvent.MouseButtonPress, qt.LeftButton, (-11, 11)),
                                 (pya.QEvent.MouseMove, qt.NoButton, (-9, 5)), (pya.QEvent.MouseMove, qt.NoButton, to)):
            pixel = self.view.viewport_trans() * pya.DPoint(*at)
            scale = self.view.viewport_width() / self.canvas.width
            at = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
            gui.app.sendEvent(self.canvas, pya.QMouseEvent(kind, at, button, qt.LeftButton, qt.NoModifier))
            gui.settle()

    def partial(self, to):
        self.view.cancel()
        self.mode("partial")
        self.mouse(-9, 11)
        self.mouse(-6 if to == FREE else -4, 11, click=False)

    def paste(self, to):
        self.select()
        self.command("cm_copy")
        self.command("cm_paste_interactive")
        self.mouse(*to, click=False)

    def duplicate(self, to):
        self.select()
        self.command("cm_duplicate_interactive")
        self.mouse(*to, click=False)

    def instance(self, to):
        for key, value in (("edit-inst-lib-name", ""), ("edit-inst-cell-name", "CHILD")):
            self.view.set_config(key, value)
        self.mode("instance")
        self.mouse(*to, click=False)

    # The ways out

    def escape(self):
        press(ESCAPE)

    def enter(self):
        press(ENTER)

    def tool(self):
        self.mode("select" if self.view.mode_name() != "select" else "box")

    def drawing_tool(self):
        self.mode("box" if self.view.mode_name() != "box" else "path")

    def right(self):
        at = pya.QPointF(self.canvas.width // 2, self.canvas.height // 2)
        for kind, held in ((pya.QEvent.MouseButtonPress, qt.RightButton), (pya.QEvent.MouseButtonRelease, qt.NoButton)):
            gui.app.sendEvent(self.canvas, pya.QMouseEvent(kind, at, qt.RightButton, held, qt.NoModifier))
            gui.settle()

    def cell(self):
        cv = self.view.active_cellview()
        cv.cell = self.other
        gui.settle()
        cv.cell = self.top
        gui.settle()

    def tab(self):
        back = window.current_view_index
        window.current_view_index = self.spare
        gui.settle()
        window.current_view_index = back
        self.canvas.setFocus()
        gui.settle()

    def last_edit(self, last, before):
        """One Undo and one Redo, for the last finished edit."""
        press(*UNDO)
        self.assertEqual(self.design(), before)
        press(*REDO)
        self.assertEqual(self.design(), last)

    def each(self, ways, tools=STEPS):
        for tool in tools:
            for way in ways:
                with self.subTest(tool=tool, way=way):
                    self.fixture()
                    getattr(self, tool)(FREE)
                    getattr(self, way)()
                    yield tool, self.design()
                self.doCleanups()

    def test_given_up(self):
        for _, now in self.each(("escape", "tool", "drawing_tool", "cell", "tab")):
            self.assertEqual(now, self.new)
            self.last_edit(self.new, self.old)

    def test_finished(self):
        for _, now in self.each(("enter",), [t for t in STEPS if t != "hold"]):
            self.assertNotEqual(now, self.new, panel.status.text)
            self.last_edit(now, self.new)
            press(*UNDO)
            self.last_edit(self.new, self.old)

    def test_goes_on(self):
        """The right button ends nothing. Undo and Redo do not reach the design before the end."""
        for tool, now in self.each(("right",)):
            self.assertEqual(now, self.new)
            if STEPS[tool]:
                press(*REDO)
            for _ in range(STEPS[tool]):
                self.assertEqual(self.design(), self.new)
                press(*UNDO)
            self.assertEqual(self.design(), self.new)
            self.last_edit(self.new, self.old)

    def test_refused_box(self):
        """The first corner is still there. Undo takes it, and then the design."""
        for way in ("nothing", "enter", "right", "escape", "tool", "cell", "tab"):
            with self.subTest(way=way):
                self.fixture()
                panel.snap.checked = False
                self.addCleanup(setattr, panel.snap, "checked", True)
                self.box(BLOCKED)
                self.mouse(*BLOCKED)
                self.assertTrue(self.ed.guard.vetoed, panel.status.text)
                if way != "nothing":
                    getattr(self, way)()
                if way in ("nothing", "enter", "right"):
                    press(*REDO)
                    press(*UNDO)
                    self.assertIsNone(hooks.ed)
                self.assertEqual(self.design(), self.new)
                self.last_edit(self.new, self.old)
            self.doCleanups()


if __name__ == "__main__":
    if not unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(After)).wasSuccessful():
        raise RuntimeError("Undo after a tool failed")
