# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive KLayout's native editing tools through the Qt canvas, offscreen.

The only programmatic geometry writes are the initial unprotected fixtures.
Once the guard attaches, edits use Qt events or KLayout menu commands.
"""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

import pya
from penguin import editor

app, qt = pya.QApplication, pya.Qt
P, B, R = pya.Point, pya.Box, pya.Region
window = pya.MainWindow.instance()


def settle():
    for _ in range(4):
        app.processEvents()


def record(**fields):
    if os.environ.get("PENGUIN_RESULTS"):
        with (results / "actions.jsonl").open("a") as stream:
            stream.write(json.dumps(fields, ensure_ascii=False) + "\n")


pressed = [qt.NoModifier]  # What a real mouse event carries while Ctrl is down.


def ctrl(canvas, down, key=qt.Key_Control, modifier=qt.ControlModifier):
    """Press or release Ctrl, which is the Command key on a Mac."""
    pressed[0] = modifier if down else qt.NoModifier
    app.sendEvent(canvas, pya.QKeyEvent(pya.QEvent.KeyPress if down else pya.QEvent.KeyRelease, int(key), pressed[0]))
    settle()


def no_width_yet():
    """Forget what was entered for Path before. A setting that is still there then belongs to the next layer in use."""
    from penguin import stock_preview
    width = stock_preview.hooks.width
    width.asked = width.given = width.own = width.layer = None


class StockGui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        window.resize(1254, 960)  # The canvas is 908×824. The places and distances of many tests are for its pixels.
        window.show()
        settle()

    def setUp(self):
        self.cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        ly = self.cv.layout()
        self.top = ly.create_cell("STOCK")
        self.cv.cell = self.top
        self.shapes = self.top.shapes(ly.layer(*editor.LAYERS["M1"]))
        left, right = B(-15000, -2000, -9000, 2000), B(9000, -2000, 15000, 2000)
        if self._testMethodName == "test_rotate_selection":
            left, right = B(-16000, -2000, -8000, 2000), B(-14000, 3500, -10000, 7500)
        elif self._testMethodName == "test_mirror_selection":
            left = pya.Polygon([P(-16000, -6000), P(-16000, 6000), P(-12000, 6000),
                                P(-12000, -2000), P(-4000, -2000), P(-4000, -6000)])
            right = B(-8000, 2000, -4000, 6000)
        elif self._testMethodName == "test_partial_vertex":
            left = pya.Polygon([P(-15000, -2000), P(-15000, 2000), P(-12000, 5000),
                                P(-9000, 2000), P(-9000, -2000)])
        editor.put(self.top, "A", {"M1": R(left)})
        editor.put(self.top, "B", {"M1": R(right)})
        if self._testMethodName == "test_delete_would_detach_stub":
            self.shapes.insert(B(-9000, -1000, -3000, 1000))
            self.shapes.insert(B(-3000, -1000, 3000, 1000))
        self.ed = editor.Editor(self.view, self.top)
        self.addCleanup(self.ed.close)
        self.addCleanup(self.view.cancel)
        self.view.add_missing_layers()
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        settle()
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS["M1"]:
                self.view.current_layer = layer
                break
            layer.next()
        self.assertFalse(layer.at_end())
        for key, value in (("edit-grid", "0.5"), ("edit-snap-to-objects", "false"), ("edit-path-width", "2")):
            self.view.set_config(key, value)
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        settle()
        self.original = self.state()
        record(case=self._testMethodName, initial=self.original, canvas=[self.canvas.width, self.canvas.height])

    def state(self):
        # Preserve shape multiplicity and properties. Region equality alone
        # would miss a rejected paste that left a duplicate at the source.
        return sorted(str(shape) for shape in self.shapes.each())

    def mode(self, name):
        self.view.switch_mode(name)
        settle()
        self.assertEqual(self.view.mode_name(), name)
        record(mode=name)

    def command(self, symbol):
        window.call_menu(symbol)
        settle()
        record(menu=symbol)

    def mouse(self, x, y, click=True, double=False, mods=None, *, motion=True):
        mods = pressed[0] if mods is None else mods
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        events = [(pya.QEvent.MouseMove, qt.NoButton, qt.NoButton)] if motion else []
        if click:
            events.extend([(pya.QEvent.MouseButtonPress, qt.LeftButton, qt.LeftButton),
                           (pya.QEvent.MouseButtonRelease, qt.LeftButton, qt.NoButton)])
        if double:
            events.extend([(pya.QEvent.MouseButtonDblClick, qt.LeftButton, qt.LeftButton),
                           (pya.QEvent.MouseButtonRelease, qt.LeftButton, qt.NoButton)])
        for event, button, held in events:
            app.sendEvent(self.canvas, pya.QMouseEvent(event, pos, button, held, mods))
            settle()
        record(um=[x, y], click=click, double=double)

    def key(self, key, mods=qt.NoModifier):
        for event in (pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            app.sendEvent(self.canvas, pya.QKeyEvent(event, int(key), mods))
            settle()
        record(key=str(key), modifiers=str(mods))

    def check(self, rejection="", expected=None):
        self.assertFalse(self.view.is_transacting())
        selected = [str(o.shape) for o in self.view.object_selection]
        state = self.state()
        record(objects=state, selected=selected, selection_box=str(self.view.selection_bbox()),
               rejected=self.ed.rejected)
        for item in selected:
            self.assertIn(item, state)
        if rejection:
            self.assertIn(rejection, self.ed.rejected)
            if expected is None:
                expected = self.original
            self.ed.rejected = ""
        else:
            self.assertEqual(self.ed.rejected, "")
        if expected is not None:
            self.assertEqual(state, expected)
        issues = editor.snapshot(self.top, None).report(True)
        self.assertEqual([i for i in issues if i.rule != "OPEN"], [])
        return state

    def roundtrip(self, before=None):
        after = self.check()
        if before is None:
            before = self.original
        self.assertNotEqual(before, after)
        self.command("cm_undo")
        self.check(expected=before)
        self.command("cm_redo")
        self.check(expected=after)

    def draw(self, mode):
        self.mode(mode)
        for end in (10, 0):
            self.view.cancel()  # Drop the rejected drawing.
            if mode == "box":
                self.mouse(-10, -1)
                self.mouse(end, 1)
            elif mode == "path":
                self.mouse(-10, 0)
                self.mouse(end, 0, double=True)
            else:
                self.mouse(-10, -1)
                self.mouse(-10, 1)
                self.mouse(end, 1)
                self.mouse(end, -1, double=True)
            if end:
                self.check("Short")
                fault = self.ed.last_fault
                self.assertEqual((fault.rule, fault.layer), ("SHORT", "M1"))
                self.assertLessEqual(abs(abs(fault.box.center().x) - 9000), 1)
                self.assertLessEqual(fault.box.width(), 1)
            else:
                self.assertEqual(self.shapes.size(), 3)
                self.assertEqual(self.ed.base.probe("M1", P(-2000, 0)), {"A"})
        self.roundtrip()

    def test_box(self):
        self.draw("box")

    def test_path(self):
        self.draw("path")

    def test_polygon(self):
        self.draw("polygon")

    def test_partial_edge(self):
        self.mode("partial")
        self.mouse(-9, 0)
        self.assertEqual(self.view.selection_bbox(), pya.DBox(-9, -2, -9, 2))
        self.mouse(10, 0)
        self.check("Short")
        self.mouse(-9, 0)
        self.mouse(0, 0)
        self.assertEqual(self.ed.base.probe("M1", P(-1000, 0)), {"A"})
        self.roundtrip()

    def test_partial_vertex(self):
        self.mode("partial")
        self.mouse(-12, 5)
        self.assertEqual(self.view.selection_bbox(), pya.DBox(-12, 5, -12, 5))
        self.mouse(12, 0)
        self.check("Short")
        self.mouse(-12, 5)
        self.mouse(-12, 2)
        self.assertEqual(self.top.bbox().top, 2000)
        self.roundtrip()

    def test_move_preselected_shape(self):
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.mouse(10, 0)
        self.check("Short")
        # A rejected relocation must never silently select the other net.
        for obj in self.view.object_selection:
            self.assertEqual(editor.tag(obj.shape, editor.NET), "A")
        self.key(qt.Key_Escape)
        self.mode("move")
        self.mouse(-12, 0)
        self.mouse(-12, 7)
        self.assertEqual(self.ed.base.probe("M1", P(-12000, 7000)), {"A"})
        self.roundtrip()

    def select_left(self):
        self.mode("select")
        self.mouse(-12, 0)
        self.assertEqual(self.view.selection_size(), 1)
        self.assertEqual(editor.tag(self.view.object_selection[0].shape, editor.NET), "A")

    def transform(self, symbol, left, right):
        self.mode("select")
        self.mouse(*left)
        self.command(symbol)
        self.check("Short")
        self.assertFalse(self.view.has_selection())
        self.mode("move")
        self.mouse(*right)
        self.mouse(12, right[1])
        before = self.check()
        self.mode("select")
        self.mouse(*left)
        self.command(symbol)
        self.roundtrip(before)

    def test_rotate_selection(self):
        self.transform("cm_sel_rot_cw", (-12, 0), (-12, 5))

    def test_mirror_selection(self):
        self.transform("cm_sel_flip_x", (-14, 0), (-6, 4))

    def test_delete_would_detach_stub(self):
        self.mode("select")
        self.mouse(-6, 0)
        self.command("cm_delete")
        self.check("assignment")
        self.mouse(0, 0)
        self.command("cm_delete")
        self.assertEqual(self.shapes.size(), 3)
        self.roundtrip()

    def move_under_clipboard(self):
        self.select_left()
        self.command("cm_copy")
        self.mode("move")
        self.mouse(-12, 0)
        self.mouse(-12, 7)
        self.mouse(12, 0)
        self.mouse(-12, 0)
        self.mode("select")
        self.assertEqual(self.ed.base.probe("M1", P(-12000, 0)), {"B"})
        return self.check()

    def test_paste_at_original_coordinates(self):
        before = self.move_under_clipboard()
        self.command("cm_paste")
        self.check("Short", before)
        self.assertFalse(self.view.has_selection())
        self.command("cm_undo")
        self.command("cm_paste")
        self.assertEqual(self.shapes.size(), 3)
        self.check()

    def begin_interactive(self, duplicate):
        self.select_left()
        if duplicate:
            self.command("cm_duplicate_interactive")
        else:
            self.command("cm_copy")
            self.mouse(-12, 0, click=False)
            self.command("cm_paste_interactive")

    def interactive(self, duplicate):
        self.begin_interactive(duplicate)
        self.mouse(12, 0)
        self.check("Short")
        self.assertFalse(self.view.has_selection())
        self.begin_interactive(duplicate)
        self.mouse(0, 6)
        self.assertEqual(self.ed.base.probe("M1", P(0, 6000)), {"A"})
        self.assertEqual(self.shapes.size(), 3)
        self.roundtrip()

    def test_interactive_paste(self):
        self.interactive(False)

    def test_interactive_duplicate(self):
        self.interactive(True)

    def test_escape_interactive_duplicate(self):
        self.begin_interactive(True)
        self.mouse(0, 6, click=False)
        self.key(qt.Key_Escape)
        self.check(expected=self.original)
        self.assertFalse(self.view.has_selection())

    def test_cancel_interactive_paste_on_tool_switch(self):
        self.begin_interactive(False)
        self.mouse(0, 6, click=False)
        self.mode("box")
        self.check(expected=self.original)
        self.assertFalse(self.view.has_selection())
        self.mode("move")
        self.mouse(-12, 0)
        self.mouse(10, 0)
        self.check("Short")

    def test_undo_during_interactive_paste_preserves_previous_command(self):
        self.mode("box")
        self.mouse(-10, -1)
        self.mouse(0, 1)
        previous = self.check()
        self.assertEqual(self.shapes.size(), 3)
        self.begin_interactive(False)
        self.mouse(0, 6, click=False)
        # Let MainWindow's 200 ms menu timer update the Undo action.
        # An immediate keypress can hit the previous shortcut state.
        time.sleep(.25)
        settle()
        self.key(qt.Key_Z, qt.ControlModifier)
        self.check(expected=previous)
        self.assertFalse(self.view.has_selection())
        self.roundtrip()

    def test_path_backspace_and_escape(self):
        self.mode("path")
        self.mouse(-10, 0)
        self.mouse(-4, 0)
        self.mouse(-4, 8)
        self.mouse(0, 6, click=False)
        self.key(qt.Key_Backspace)
        self.mouse(2, 0, double=True)
        path = next(s for s in self.shapes.each() if s.is_path())
        self.assertEqual(path.bbox(), B(-10000, -1000, 2000, 1000))
        previous = self.check()
        self.mouse(1, 0)
        self.mouse(12, 0, click=False)
        self.key(qt.Key_Escape)
        self.check(expected=previous)
        self.roundtrip()

    def test_legal_interactive_target_with_occupied_origin(self):
        before = self.move_under_clipboard()
        self.mouse(-12, 0, click=False)
        self.command("cm_paste_interactive")
        self.mouse(12, 0)
        self.check()
        self.assertEqual(self.ed.base.probe("M1", P(12000, 0)), {"A"})
        self.roundtrip(before)


if __name__ == "__main__":
    if os.environ.get("PENGUIN_RESULTS"):
        root = Path(os.environ["PENGUIN_RESULTS"])
        root.mkdir(parents=True, exist_ok=True)
        results = Path(tempfile.mkdtemp(prefix="stock-gui-", dir=root))
        print("Native Qt actions", results, flush=True)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(StockGui)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native Qt editor tests failed")
