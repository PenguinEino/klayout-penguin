# SPDX-License-Identifier: GPL-3.0-or-later
"""Backspace on the canvas does what Delete does. Everywhere else it keeps its own use.

The keys go through Qt's own input path, on a canvas with synthetic mouse events, offscreen.
The suite runs without any settings, and again in a KLayout with the klayoutrc of the PDK.
"""
# penguin: default mode
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
import unittest

import pya

here = Path(__file__).resolve()
sys.path[:0] = [str(here.parent), str(here.parents[1] / "xschem")]
import test_pdk_keys as base
from real_keys import CONTROL, SHIFT, Fired, app, press, qt, settle, window
from penguin import editor, keys, stock_preview, ui

CASE = "PENGUIN_BACKSPACE_CASE"
DELETE, SELECT_ALL = "edit_menu.delete", "edit_menu.select_menu.select_all"
BACK = int(qt.Key_Backspace)
META = 0x10000000  # The control key of a Mac
dock, hooks = ui.panel, stock_preview.hooks


class Bench(unittest.TestCase):
    setUpClass = base.Keys.__dict__["setUpClass"]
    open, mouse, ran, layer = base.Keys.open, base.Keys.mouse, base.Keys.ran, base.Keys.layer
    device, wire = base.Keys.device, base.Keys.wire

    def drawing(self):
        """All that Delete can take away."""
        layout, top = self.ed.top.layout(), self.ed.top
        shapes = [f"{i} {s}" for i in layout.layer_indexes() for s in top.shapes(i).each()]
        return (sorted(shapes), sorted(str(i) for i in top.each_inst()),
                sorted(str(a) for a in self.view.each_annotation()), layout.cells(),
                sum(1 for _ in self.view.each_layer()))

    def select(self, x, y):
        self.view.switch_mode("select")
        self.view.clear_selection()
        self.mouse(x, y)
        self.assertTrue(self.view.has_selection())

    def select_wire(self):
        c = self.wire().center()
        self.select(c.x, c.y)

    def tree(self, name):
        return next(w for w in app.allWidgets() if isinstance(w, pya.QTreeView_Native)
                    and w.isVisible() and w.inherits(name))


class Backspace(Bench):
    def same(self, select):
        """Delete and Backspace leave the same, and one Undo brings all of it back."""
        before, results = self.drawing(), []
        for key in (int(qt.Key_Delete), BACK):
            select()
            fired = self.ran(key)
            settle()
            results.append((self.drawing(), len(fired), window.manager().transaction_for_undo(),
                            self.view.has_selection(), self.view.mode_name()))
            self.assertNotEqual(results[-1][0], before, dock.status.text)
            self.ran("Z", CONTROL)
            self.assertEqual(self.drawing(), before)
        self.assertEqual(*results)

    def test_objects(self):
        self.open(route=True)
        box = self.device().dbbox()
        port = next(a for a in self.ed.base.anchors if a.label.startswith("port.")).point.to_dtype(self.ed.dbu)
        free = self.ed.top.dbbox().left - 12
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = pya.DPoint(free, 0), pya.DPoint(free, 10)
        self.view.insert_annotation(ruler)

        def several():
            self.select_wire()
            self.mouse(box.left + 3, box.bottom + 3, mods=qt.ShiftModifier)
            self.assertEqual(self.view.selection_size(), 2)

        for name, select in (("wire", self.select_wire),
                             ("device", lambda: self.select(box.left + 3, box.bottom + 3)),
                             ("text", lambda: self.select(port.x, port.y)),
                             ("ruler", lambda: self.select(free, 5)),
                             ("several", several)):
            with self.subTest(name):
                self.same(select)

    def test_move_and_partial(self):
        self.open(route=True)
        wire = self.wire()

        def moving():
            """Selected before M, then with the wire on the pointer."""
            self.select_wire()
            self.ran("M")

        def held():
            moving()
            self.mouse(wire.center().x, wire.center().y)
            self.mouse(wire.center().x, wire.center().y + 1, click=False)

        def edge():
            self.view.switch_mode("partial")
            self.view.clear_selection()
            horizontal = wire.width() > wire.height()
            x, y = (wire.center().x, wire.top) if horizontal else (wire.right, wire.center().y)
            self.mouse(x, y, mods=qt.ShiftModifier)  # Without Shift the edge would be on the pointer.
            self.assertTrue(self.view.has_selection())

        for name, select in (("move", moving), ("held", held), ("partial", edge)):
            with self.subTest(name):
                self.same(select)

    def test_other_keys(self):
        """Only the key alone, as with Delete."""
        self.open(route=True)
        before = self.drawing()
        self.select_wire()
        for mods in (SHIFT, CONTROL, META):
            self.assertEqual(self.ran(BACK, mods), [], mods)
            self.assertEqual(self.drawing(), before)
        self.view.clear_selection()
        self.ran(BACK)  # Nothing is selected.
        self.assertEqual(self.drawing(), before)

    def test_drawing(self):
        """It takes back one point, and never goes on to an object, even if a script selects one in a drawing tool."""
        self.open()
        c = self.device().dbbox()
        left = self.ed.top.dbbox().left - 25
        for tool, points in (("path", 3), ("polygon", 3), ("box", 1)):
            with self.subTest(tool):
                self.select(c.left + 3, c.bottom + 3)
                before, picked = self.drawing(), self.view.object_selection
                self.layer("M1")
                self.view.switch_mode(tool)
                self.mouse(left, 0, click=False)
                self.view.object_selection = picked
                self.assertTrue(self.view.has_selection())
                for _ in range(2):
                    self.assertEqual(self.ran(BACK), [])
                self.assertEqual(self.drawing(), before)
                self.assertTrue(self.view.has_selection())
                for x, y in ((0, 0), (8, 0), (8, 8))[:points]:
                    self.mouse(left + x, y)
                for _ in range(points - 1):
                    self.assertEqual(self.ran(BACK), [])
                    self.assertIsNotNone(hooks.ed)
                self.ran(BACK)
                self.assertIsNone(hooks.ed)
                for _ in range(3):
                    self.assertEqual(self.ran(BACK), [])
                self.assertEqual((self.drawing(), self.view.mode_name()), (before, tool))
                self.view.cancel()

    def test_pick_up(self):
        """A device on the pointer is selected. Backspace leaves it there."""
        self.open()
        dock.placement.open()
        dock.placement.pick.click()
        window.activateWindow()
        self.canvas.setFocus()
        settle()
        pick = dock.placement.pickup
        self.assertTrue(pick.active, dock.status.text)
        self.mouse(0, 0, click=False)
        before, index = self.drawing(), pick.index
        self.assertEqual(self.ran(BACK), [])
        self.assertEqual((self.drawing(), pick.active, pick.index), (before, True, index))
        self.ran(int(qt.Key_Escape))

    def test_lists(self):
        """The list of cells hands its keys to the canvas. Cells, layers and the selection all stay."""
        self.open(route=True)
        before = self.drawing()
        for name in ("lay::HCPCellTreeWidget", "lay::LCPTreeWidget"):
            with self.subTest(name):
                self.select_wire()
                tree = self.tree(name)
                tree.setFocus()
                settle()
                self.assertTrue(tree.hasFocus())
                self.assertEqual(self.ran(BACK), [])
                self.assertEqual(self.drawing(), before)
                self.assertTrue(self.view.has_selection())
                self.canvas.setFocus()

    def test_field(self):
        """In a field it takes the last letter, and nothing from the drawing even when the field is empty."""
        self.open(route=True)
        before = self.drawing()
        self.select_wire()
        field = pya.QLineEdit(window)
        self.addCleanup(field._destroy)
        field.show()
        field.setText("12")
        field.setFocus()
        settle()
        self.assertTrue(field.hasFocus())
        for left in ("1", "", ""):
            self.assertEqual(self.ran(BACK), [])
            self.assertEqual((field.text, self.drawing()), (left, before))
        self.canvas.setFocus()
        self.assertTrue(self.ran(BACK))
        self.assertNotEqual(self.drawing(), before)

    def test_binding(self):
        """Delete keeps its key, and Backspace is not stored as anyone's."""
        used = keys.shortcuts()
        self.assertEqual({i.rpartition(".")[2] for i in used["Del"]}, {"delete"})
        self.assertNotIn("Backspace", used)


class Chosen(Bench):
    """Inner process with keys that the user has chosen."""
    def test_chosen(self):
        case = os.environ[CASE]
        self.open(route=True)
        before = self.drawing()
        self.select_wire()
        if case == "delete":  # Backspace is the only key of Delete.
            self.ran(BACK)
            self.assertNotEqual(self.drawing(), before)
            self.ran("Z", CONTROL)
            self.assertEqual(self.drawing(), before)
            return
        action = window.menu().action(SELECT_ALL)
        if case == "disabled":
            action.enabled = False  # Qt hands the key of a disabled item to the canvas.
        fired = self.ran(BACK)
        self.assertEqual(self.drawing(), before)
        self.assertEqual(len(fired), case == "other")
        if case == "moved":  # Delete has another key.
            self.ran("X")
            self.assertNotEqual(self.drawing(), before)


class Settings(unittest.TestCase):
    """Runs in the outer process and starts one KLayout per home folder."""
    def start(self, case, **bindings):
        with tempfile.TemporaryDirectory(prefix="penguin-backspace-") as folder:
            if bindings:
                base.rewrite(Path(folder), bindings=bindings)
            env = dict(os.environ, PENGUIN_HOME=folder, **{CASE: case})
            done = subprocess.run([str(here.parents[1] / "run"), "-z", "-t", "-r", str(here)], env=env, timeout=240,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(f"--- {case}\n{done.stdout}", flush=True)
        self.assertEqual(done.returncode, 0, case)
        self.assertIn("BACKSPACE PASS", done.stdout)

    def test_pdk(self):
        self.start("pdk")

    def test_moved(self):
        self.start("moved", **{DELETE: "X"})

    def test_delete(self):
        self.start("delete", **{DELETE: "Backspace"})

    def test_other(self):
        self.start("other", **{SELECT_ALL: "Backspace"})

    def test_disabled(self):
        self.start("disabled", **{SELECT_ALL: "Backspace"})


if __name__ == "__main__":
    case = os.environ.get(CASE)
    if case:
        try:
            passed = base.run(Backspace if case == "pdk" else Chosen)
        except Exception:
            traceback.print_exc(file=sys.stdout)
            passed = False
        print("BACKSPACE PASS" if passed else "BACKSPACE FAILED", flush=True)
        os._exit(not passed)  # Leave no question about unsaved layouts.
    if not base.run(Backspace, Settings):
        raise RuntimeError("Backspace as Delete failed")
