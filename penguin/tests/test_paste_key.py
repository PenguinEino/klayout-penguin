# SPDX-License-Identifier: GPL-3.0-or-later
"""#445 The ordinary Paste, by key and in the menu, holds the copy at the pointer.

Keys go through Qt's own input path, on a canvas with synthetic mouse events, offscreen.
"""
# penguin: default mode
# penguin: in order
from pathlib import Path
import sys
import tempfile
import time
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_native_snap as native
import test_stock_gui as gui
from real_keys import CONTROL, Fired, press
from penguin import editor, stock_preview, ui, verify

window, panel, hooks, qt = gui.window, ui.panel, stock_preview.hooks, gui.qt
B, D = pya.Box, pya.DPoint
ghosts = []


class Spy(pya.EditorHooks):
    """The copy as KLayout shows it."""
    def can_defer_paste(self, cv):
        return True

    def preview_paste(self, cv, layers, shapes):
        ghosts[:] = [s.dbbox() if s.cell else s.bbox().to_dtype(.001) for s in shapes]

    def end_paste_preview(self, cv):
        ghosts.clear()

    def veto_paste(self, cv, layers, shapes):
        return False


spy = Spy()
spy.register("penguin.test.paste-key")


class PasteKey(unittest.TestCase):
    mouse, mode, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.state
    setUpClass = native.NativeSnap.__dict__["setUpClass"]

    def setUp(self):
        native.NativeSnap.setUp(self)
        ghosts.clear()
        self.addCleanup(setattr, panel.mode, "currentText", panel.mode.currentText)
        window.activateWindow()
        self.canvas.setFocus()
        self.mode("select")
        self.view.set_config("edit-hier-copy-mode", "1")  # Or KLayout asks at each copy of a cell.
        self.fired = Fired()

    def copy(self, at=(-12, 0)):
        self.mouse(*at)
        self.assertEqual(self.view.selection_size(), 1)
        press("C", CONTROL)
        self.start = verify.revision(self.top)

    def paste(self):
        self.assertEqual(len(self.fired.during(press, "V", CONTROL)), 1)

    def boxes(self, layer="M1"):
        return sorted(str(s.bbox()) for s in self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer])).each())

    def held(self, x, y):
        """The copy is on the pointer: its nearest side or corner, as with Move and Duplicate Interactive."""
        self.assertEqual(len(ghosts), 1, panel.status.text)
        pixel = 2 / self.view.viewport_trans().mag
        self.assertTrue(ghosts[0].enlarged(pixel).contains(D(x, y)), (ghosts, x, y))
        self.assertEqual(verify.revision(self.top), self.start)

    def test_at_the_pointer(self):
        """Before the first motion, and never far away. A click places it, Undo takes one copy back."""
        old = self.boxes()
        self.copy()
        for x, y in ((0, 11), (-3, -11), (-22, 0)):
            with self.subTest(x=x, y=y):
                self.mouse(x, y, click=False)
                self.paste()
                self.held(x, y)
                self.assertEqual(self.boxes(), old)
                press(qt.Key_Escape)
                self.assertEqual((ghosts, self.boxes(), self.view.is_transacting()), ([], old, False))
                self.assertEqual(verify.revision(self.top), self.start)
        self.view.zoom_box(pya.DBox(-60, -60, 60, 60))
        gui.settle()
        states = [old]
        for x in (-50, -35, 30):  # Again and again
            self.mouse(x, 40, click=False)
            self.paste()
            self.assertEqual(len(ghosts), 1)
            self.mouse(x, 40)
            self.assertEqual(ghosts, [])
            states.append(self.boxes())
            self.assertEqual(len(states[-1]), len(states[-2]) + 1, panel.status.text)
        for state in states[-2::-1]:
            press("Z", CONTROL)
            self.assertEqual(self.boxes(), state)
        self.assertEqual(verify.revision(self.top), self.start)

    def test_again_while_held(self):
        old = self.boxes()
        self.copy()
        self.mouse(0, 11, click=False)
        self.paste()
        self.mouse(2, 11, click=False)
        self.paste()
        self.held(2, 11)
        self.mouse(2, 11)
        self.assertEqual(len(self.boxes()), len(old) + 1, panel.status.text)
        press("Z", CONTROL)
        self.assertEqual(self.boxes(), old)

    def test_after_a_zoom(self):
        """The pointer rests on the screen while the drawing below it changes."""
        self.copy()
        self.mouse(0, 11, click=False)
        self.view.zoom_box(pya.DBox(200, 200, 260, 250))
        gui.settle()
        self.paste()
        scale = self.view.viewport_width() / self.canvas.width
        self.assertTrue(self.view.box().touches(ghosts[0]), (ghosts, self.view.box(), scale))

    def test_menu(self):
        """The menu does the same. Paste in Place keeps the coordinates, e.g. for another layer."""
        menu, old = window.menu(), self.boxes()
        items = [i for i in menu.items("edit_menu") if "paste" in i]
        self.assertEqual(items, ["edit_menu.paste", "edit_menu.paste_in_place"])
        self.copy()
        self.mouse(0, 11, click=False)
        menu.action("edit_menu.paste").trigger()
        gui.settle()
        self.held(0, 11)
        press(qt.Key_Escape)
        self.assertEqual(self.boxes(), old)
        menu.action("edit_menu.paste_in_place").trigger()
        gui.settle()
        self.assertEqual(ghosts, [])
        self.assertEqual(self.boxes(), sorted([*old, "(-15000,-7000;-9000,7000)"]), panel.status.text)

    def test_a_nothing_to_paste(self):
        """Runs first, before anything was copied."""
        self.mouse(0, 11, click=False)
        before = verify.revision(self.top)
        press("V", CONTROL)
        self.assertEqual((ghosts, verify.revision(self.top), self.view.is_transacting()), ([], before, False))
        self.assertEqual(self.view.mode_name(), "select")
        # The first copy, and the first edit of the layout: their keys do not wait for the 200 ms timer of the menu.
        old, items = self.boxes(), [window.menu().action("edit_menu." + name) for name in ("paste", "undo")]
        end = time.monotonic() + .3
        while time.monotonic() < end:
            gui.settle()
        self.assertEqual([i.is_enabled() for i in items], [False, False])
        self.copy()
        self.mouse(0, 11, click=False)
        self.paste()
        press(qt.Key_Escape)
        self.mouse(-12, 0)
        press(qt.Key_Delete)
        self.assertEqual(len(self.boxes()), len(old) - 1, panel.status.text)
        press("Z", CONTROL)
        self.assertEqual(self.boxes(), old)

    def stale(self):
        """As before the first copy: the timer has not seen the clipboard yet."""
        for item in ("paste", "paste_in_place"):
            window.menu().action("edit_menu." + item).enabled = False

    def test_at_once(self):
        """Copy or Cut, then Paste, faster than the timer."""
        old = self.boxes()
        for key, left in (("C", old), ("X", [b for b in old if b != "(-15000,-7000;-9000,7000)"])):
            with self.subTest(key):
                self.mouse(-12, 0)
                self.assertEqual(self.view.selection_size(), 1)
                self.stale()
                press(key, CONTROL)
                self.paste()
                self.assertEqual((len(ghosts), self.boxes()), (1, left), panel.status.text)
                press(qt.Key_Escape)
                self.assertEqual(ghosts, [])
        self.assertEqual(len(left), len(old) - 1)
        press("Z", CONTROL)
        self.assertEqual(self.boxes(), old)

    def test_cell_at_once(self):
        """The same from the list of cells."""
        layout = self.top.layout()
        layout.create_cell("CHILD")
        gui.settle()
        tree, = (w for w in gui.app.allWidgets() if isinstance(w, pya.QTreeView_Native)
                 and w.isVisible() and w.inherits("lay::HCPCellTreeWidget"))
        tree.setFocus()
        tree.selectAll()
        count = layout.cells()
        self.stale()
        press("C", CONTROL)
        self.paste()
        self.assertGreater(layout.cells(), count)

    def test_field(self):
        """In a field of the window the key belongs to the text."""
        self.copy()
        field = pya.QLineEdit(panel.window)
        self.addCleanup(field._destroy)
        field.show()
        pya.QApplication.clipboard().setText("M3")
        field.setFocus()
        gui.settle()
        self.assertTrue(field.hasFocus())
        self.assertEqual(self.fired.during(press, "V", CONTROL), [])
        self.assertEqual((field.text, ghosts, verify.revision(self.top)), ("M3", [], self.start))

    def test_another_tab(self):
        self.copy()
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        cv.cell = top = cv.layout().create_cell("OTHER")
        view = window.current_view()
        view.add_missing_layers()
        view.zoom_box(pya.DBox(-24, -14, 24, 14))
        gui.settle()
        old, self.view, home = self.top, view, self.view
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.mouse(4, 3, click=False)
        self.stale()
        self.paste()
        self.mouse(4, 3)
        found = [s.dbbox() for i in cv.layout().layer_indexes() for s in top.shapes(i).each()]
        self.assertEqual(len(found), 1, panel.status.text)
        self.assertEqual((found[0].width(), found[0].height()), (6, 14))
        self.assertTrue(found[0].enlarged(.2).contains(D(4, 3)), found)
        self.view = home
        self.assertEqual(verify.revision(old), self.start)

    def cell(self):
        """A cell at (0, 10.5), and how many there are."""
        layout = self.top.layout()
        child = layout.create_cell("CHILD")
        child.shapes(layout.layer(*editor.LAYERS["M1"])).insert(B(0, 0, 3000, 3000))
        self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(-1500, 9000)))
        gui.settle()
        panel.tick()
        return self.top.child_instances()

    def hold(self, how="paste"):
        """A cell is in the layout, in an open transaction, while it is held."""
        self.mode("select")
        window.activateWindow()
        self.canvas.setFocus()
        self.mouse(0, 10.5)
        self.assertEqual(self.view.selection_size(), 1)
        if how == "paste":
            press("C", CONTROL)
            self.mouse(0, -11, click=False)
            self.paste()
        else:
            window.call_menu("cm_duplicate_interactive")
            gui.settle()
        self.assertTrue(self.view.is_transacting())

    def test_closed_tab(self):
        """The dock forgets a closed tab a moment later. What is held at the pointer by then stays there."""
        count = self.cell()
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        for how in ("paste", "duplicate"):
            with self.subTest(how):
                cv = window.create_layout("TR-1um", 1)
                cv.cell = cv.layout().create_cell("CLOSED")
                other = panel.add_editor(window.current_view(), cv.cell)
                window.close_current_view()
                gui.settle()
                self.hold(how)
                self.assertIn(other, panel.editors)
                panel.tick()
                self.mouse(0, -11)
                self.assertEqual(self.top.child_instances(), count + 1, panel.status.text)
                panel.tick()
                self.assertNotIn(other, panel.editors)
                press("Z", CONTROL)
                self.assertEqual(self.top.child_instances(), count)

    def test_held_hierarchy(self):
        """The hierarchy menu leaves the native Paste or Duplicate transaction open for its click."""
        count = self.cell()
        before = verify.revision(self.top)
        origin, = [i.trans.disp for i in self.top.each_inst()]
        for how in ("paste", "duplicate"):
            with self.subTest(how):
                self.view.max_hier()
                self.hold(how)
                self.mouse(0, -11, click=False)
                applied, = hooks.move.applied
                expected = origin + pya.ICplxTrans.from_s(applied).disp
                self.assertLess(expected.y, 0)
                window.call_menu("cm_max_hier_1")
                self.assertEqual(self.view.max_hier_levels, 1)
                self.assertTrue(self.view.is_transacting())
                self.mouse(0, -11, motion=False)
                self.assertFalse(self.view.is_transacting())
                self.assertEqual(self.top.child_instances(), count + 1)
                self.assertCountEqual([i.trans.disp for i in self.top.each_inst()], [origin, expected])
                press("Z", CONTROL)
                self.assertEqual(verify.revision(self.top), before)

    def test_other_commands_while_held(self):
        """Files, tabs and other edits do not see a cell which is not placed yet. They end it as Esc does."""
        count = self.cell()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = str(Path(folder.name) / "held.gds")
        options = pya.SaveLayoutOptions()
        options.set_format_from_filename(path)
        self.view.save_as(self.view.active_cellview_index, path, options)

        def saved():
            layout = pya.Layout()
            layout.read(path)
            return layout.cell(self.top.name).child_instances()

        def hide():  # As in the layer panel.
            window.call_menu("cm_lv_hide")
            window.call_menu("cm_lv_show_all")

        for name, run, tabs in (("save", lambda: window.call_menu("cm_save"), 0),
                                ("new", lambda: window.create_layout("TR-1um", 1), 1),
                                ("open", lambda: window.load_layout(path, 1), 1),
                                ("clone", window.clone_current_view, 1),
                                ("hide a layer", hide, 0),
                                ("open too", lambda: window.load_layout(path, 2), 0)):
            with self.subTest(name):
                self.hold()
                run()
                gui.settle()
                self.assertEqual(window.views(), 1 + tabs)
                self.assertFalse(window.current_view().is_transacting())
                self.assertEqual((self.top.child_instances(), saved()), (count, count), panel.status.text)
                for _ in range(tabs):
                    window.close_current_view()
                gui.settle()

    def test_cells_and_layers(self):
        """What was copied in a list goes back into the list, as with Paste in Place."""
        layout = self.top.layout()
        child = layout.create_cell("CHILD")
        child.shapes(layout.layer(*editor.LAYERS["M1"])).insert(B(0, 0, 3000, 3000))
        gui.settle()

        def layers():
            return sum(1 for _ in self.view.each_layer())

        # Layers first: after cells were pasted, even cm_lv_paste adds no layer.
        for copy, count in (("cm_lv_copy", layers), ("cm_cell_copy", lambda: layout.cells())):
            if copy == "cm_cell_copy":  # With the keys, and the focus in the tree
                tree, = (w for w in gui.app.allWidgets() if isinstance(w, pya.QTreeView_Native)
                         and w.isVisible() and w.inherits("lay::HCPCellTreeWidget"))
                tree.setFocus()
                tree.selectAll()
                press("C", CONTROL)
            else:
                self.view.selected_layers = [self.view.begin_layers()]
                window.call_menu(copy)
            gui.settle()
            grown = []
            for run in (lambda: press("V", CONTROL), lambda: window.call_menu("cm_paste")):
                before = count()
                run()
                gui.settle()
                grown.append(count() - before)
                self.assertFalse(self.view.is_transacting())
            with self.subTest(copy):
                self.assertGreater(grown[0], 0)
                self.assertEqual(grown[0], grown[1])

    def test_ruler(self):
        self.mode("ruler")
        self.mouse(-5, -5)
        self.mouse(0, -5)
        self.mode("select")
        self.assertEqual(len(list(self.view.each_annotation())), 1)
        self.mouse(-2, -5)
        press("C", CONTROL)
        self.mouse(-2, 8, click=False)
        self.paste()
        self.mouse(-2, 8)
        self.assertEqual(len(list(self.view.each_annotation())), 2, panel.status.text)
        press("Z", CONTROL)
        self.assertEqual(len(list(self.view.each_annotation())), 1)

    def test_instance(self):
        """A cell is in the layout while it is held. Esc takes it out again."""
        layout = self.top.layout()
        child = layout.create_cell("CHILD")
        child.shapes(layout.layer(255, 0)).insert(B(-1000, -1000, 1000, 1000))
        self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(0, 8000)))
        self.view.add_missing_layers()
        gui.settle()
        panel.tick()

        def places():
            return sorted((i.trans.disp.x, i.trans.disp.y) for i in self.top.each_inst())

        old = places()
        self.copy((0, 8))
        self.mouse(0, -11, click=False)
        self.paste()
        at = [pya.ICplxTrans.from_s(str(t)).disp for t in hooks.move.applied]
        self.assertTrue(at, panel.status.text)
        self.assertEqual(at[0].y, -18000)  # Before the first motion
        press(qt.Key_Escape)
        self.assertEqual((places(), verify.revision(self.top), self.view.is_transacting()), (old, self.start, False))
        for y in (-11, -6):
            self.mouse(0, y, click=False)
            self.paste()
            self.mouse(0, y)
        self.assertEqual(len(places()), len(old) + 2, panel.status.text)
        press("Z", CONTROL)
        press("Z", CONTROL)
        self.assertEqual(places(), old)

    def test_enforce(self):
        """A refused click leaves nothing behind. The next paste is a new one."""
        panel.mode.currentText = "Enforce"
        gui.settle()
        old = self.boxes()
        self.copy()
        self.mouse(9, 0, click=False)
        self.paste()
        self.mouse(9, 0)
        self.assertIn("Rejected", panel.status.text)
        self.assertEqual((self.boxes(), self.view.is_transacting()), (old, False))
        self.view.zoom_box(pya.DBox(-60, -60, 60, 60))
        gui.settle()
        self.mouse(0, 45, click=False)
        self.paste()
        self.mouse(0, 45)
        self.assertEqual(len(self.boxes()), len(old) + 1, panel.status.text)


if __name__ == "__main__":
    if not unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(PasteKey)).wasSuccessful():
        raise RuntimeError("Paste at the pointer failed")
