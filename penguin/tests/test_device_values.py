# SPDX-License-Identifier: GPL-3.0-or-later
"""#409 A device has the size that was entered, or it is refused with the reason.

The PCells of the PDK replace a value out of their range. Values go into the fields of KLayout
with the keyboard, in the options of the Instance tool and in the Properties dialog.
"""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import os
import sys
import time
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_draw_steps as steps
from penguin import editor, schematic_tr1um, wording
from real_keys import press
from test_path_keepout import app, gui, hooks, panel, qt, window

ENTER, TAB = int(qt.Key_Return), int(qt.Key_Tab)
LIBRARY = "TR-1um"
# PCell, field, what it says at first, a good value, and bad ones with a word of the reason.
CASES = [
    ("fet_n", "w", "3.4", "5", (("2", "3.4 – 60"), ("100", "3.4 – 60"), ("inf", "3.4 – 60"))),
    ("fet_n", "l", "1", "1.5", (("0.5", "1 – 30"), ("31", "1 – 30"))),
    ("fet_n", "n", "1", "2", (("0", "1"), ("2.5", "2.5"))),
    ("fet_n", "y0", "c", "t", (("x", "c"),)),
    ("fet_p", "w", "3.4", "5", (("3.39", "3.4 – 60"),)),
    ("res_poly", "l", "20", "50", (("10", "20 – 100"), ("101", "20 – 100"))),
    ("res_poly", "w", "4", "6", (("2", "4 – 20"),)),
    ("res_diff", "w", "2.8", "4", (("2", "2.8 – 20"),)),
    ("moscap", "x", "28.5", "30", (("20", "28.5 – 120"), ("121", "28.5 – 120"))),
    ("diode_n", "x", "3.6", "4", (("3", "3.6"),)),
    ("diode_p", "y", "3.6", "4", (("3", "3.6"),)),
    ("cont_p", "x", "2.6", "3", (("2", "2.6"),)),
    ("cont_g", "y", "2.6", "3", (("1", "2.6"),)),
    ("via_1", "x", "3.4", "4", (("3", "3.4"), ("3.5", "3.5"))),
]


def widgets(kind, inside=None):
    return [w for w in app.allWidgets() if isinstance(w, kind) and w.isVisible()
            and w.window().objectName == (inside or window.objectName)]


class Least(pya.PCellDeclarationHelper):
    """A PCell of another process."""

    def __init__(self):
        super().__init__()
        self.param("w", self.TypeDouble, "Width", default=5)

    def coerce_parameters_impl(self):
        self.w = max(self.w, 3)

    def produce_impl(self):
        self.cell.shapes(self.layout.layer(1, 0)).insert(pya.DBox(self.w, self.w))


class Slow(Least):
    """Takes its time to check the values. The size of the box is shown as well."""
    pause, asked, drawn = 0, 0, 0

    def __init__(self):
        super().__init__()
        self.param("twice", self.TypeDouble, "Twice", default=10)

    def coerce_parameters_impl(self):
        super().coerce_parameters_impl()
        self.twice = 2 * self.w
        Slow.asked += 1
        time.sleep(Slow.pause)

    def produce_impl(self):
        super().produce_impl()
        Slow.drawn += 1


class Values(unittest.TestCase):
    mouse, mode, start, command = gui.StockGui.mouse, gui.StockGui.mode, steps.Steps.start, gui.StockGui.command
    setUpClass = classmethod(steps.Steps.setUpClass.__func__)
    open, shapes = steps.Steps.open, steps.Steps.shapes

    def field(self, name, inside=None):
        found = [w for w in widgets(pya.QLineEdit_Native, inside) if w.objectName == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    def enter(self, name, value, key=ENTER, inside=None):
        field = self.field(name, inside)
        field.setFocus()
        field.selectAll()
        field.insert(value)
        if key:
            press(key)
        gui.settle()

    def says(self, inside=None):
        """The message of the page, which is there only for an error or a notice."""
        # The dock and the status bar say it as well, with something in front.
        found = [w.text for w in widgets(pya.QLabel_Native, inside)
                 if (" → " in w.text or "使えません" in w.text) and not w.text.startswith((" ", "PCell"))]
        self.assertLessEqual(len(found), 1, found)
        return found[0] if found else ""

    def tool(self, cell):
        """The Instance tool with this PCell, as from the list of the cells."""
        self.open(shapes=())
        panel.snap.checked = False
        self.addCleanup(setattr, panel.snap, "checked", True)
        self.choose(cell)

    def choose(self, cell, library=LIBRARY):
        self.mode("instance")
        for name, value in (("array", "false"), ("angle", "0"), ("mirror", "false"), ("lib-name", library),
                            ("cell-name", cell), ("pcell-parameters", "!")):
            self.view.set_config("edit-inst-" + name, value)
        self.view.commit_config()
        gui.settle()
        self.show_page()

    def show_page(self, inside=None):
        for tabs in widgets(pya.QTabWidget_Native, inside):
            for i in range(tabs.count):
                if "PCell" in tabs.tabText(i):
                    tabs.setCurrentIndex(i)
        gui.settle()

    def unprotect(self):
        """The nets of a single device are not known, so the protection would refuse it as well."""
        panel.protected.checked = False
        self.addCleanup(setattr, panel.protected, "checked", True)
        gui.settle()

    def placed(self):
        return [i.cell.pcell_parameters_by_name() for i in self.top.each_inst()]

    def refused(self, word):
        """A click places nothing, and says why in the dock as well."""
        before, texts = self.placed(), self.says()
        self.assertIn(word, texts)
        self.ed.guard.vetoed = False
        self.mouse(0, 0)
        self.assertEqual(self.placed(), before)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertIn(texts, panel.status.text)
        self.assertIn(word, self.says())
        self.assertFalse(self.view.is_transacting())
        self.ed.guard.vetoed = False

    def test_before_placement(self):
        for cell, name, first, good, bad in CASES:
            with self.subTest(cell=cell, name=name):
                self.tool(cell)
                self.assertEqual((self.field(name).text, self.says()), (first, ""))
                for value, word in bad:
                    self.enter(name, value)
                    self.assertEqual(self.field(name).text, value)
                    self.refused(word)
                    self.mouse(3, 3, click=False)
                    self.assertEqual(self.field(name).text, value)
                self.enter(name, good)
                self.assertEqual((self.field(name).text, self.says()), (good, ""))
                self.enter(name, first)
                self.assertEqual((self.field(name).text, self.says()), (first, ""))
            self.doCleanups()

    def test_place(self):
        """The good value is used, also if the click comes right after the entry."""
        for key in (ENTER, TAB, None):
            with self.subTest(key=key):
                self.tool("fet_n")
                self.unprotect()
                self.mouse(3, 3, click=False)
                self.enter("w", "2", key)
                self.mouse(0, 0)
                self.assertFalse(self.placed())
                self.assertIn("3.4 – 60", self.says())
                self.enter("w", "5", key)
                self.mouse(0, 0)
                device, = self.placed()
                self.assertEqual((device["w"], device["l"], device["n"]), (5, 1, 1), panel.status.text)
                self.assertEqual(self.says(), "")
                self.command("cm_undo")
                self.assertFalse(self.placed())
                self.command("cm_redo")
                self.assertEqual(self.placed(), [device])
            self.doCleanups()

    def test_place_protected(self):
        self.tool("via_1")
        self.enter("x", "3")
        self.refused("3.4")
        self.enter("x", "4")
        self.mouse(0, 0)
        self.assertEqual([(d["x"], round(d["y"], 9)) for d in self.placed()], [(4, 3.4)], panel.status.text)

    def test_refused_entry_stays(self):
        """Another setting must not bring the old value back behind the entry."""
        self.tool("fet_n")
        self.enter("w", "2")
        self.view.set_config("edit-inst-angle", "90")
        self.view.commit_config()
        self.mode("select")
        self.mode("instance")
        self.show_page()
        self.assertEqual(self.field("w").text, "2")
        self.refused("3.4 – 60")
        # Another PCell has its own entries.
        self.view.set_config("edit-inst-cell-name", "res_poly")
        self.view.commit_config()
        self.mode("select")
        self.mode("instance")
        self.show_page()
        self.assertEqual((self.field("l").text, self.says()), ("20", ""))

    def test_other_value_follows(self):
        """The ring needs more room. Nobody entered that size: not refused, but visible."""
        self.tool("cont_p")
        self.unprotect()
        box, = (w for w in widgets(pya.QCheckBox_Native) if w.objectName == "hole")
        box.click()
        gui.settle()
        self.assertEqual((self.field("x").text, self.field("y").text), ("13.4", "13.4"))
        self.assertIn("2.6 → 13.4", self.says())
        self.mouse(0, 0)
        self.assertEqual([(d["x"], d["hole"]) for d in self.placed()], [(13.4, True)], panel.status.text)

    def test_unwatched(self):
        """KLayout stays as it is once the last drawing under Penguin's protection is closed."""
        self.open(shapes=())
        self.assertTrue(panel.editors)
        self.doCleanups()
        end = time.monotonic() + 5
        while panel.editors and time.monotonic() < end:
            self.wait()  # The dock lets go of a closed drawing with its next tick.
        self.assertFalse(panel.editors)
        library = pya.Library()
        library.layout().register_pcell("least", Least())
        library.register("Other")
        self.addCleanup(library.delete)
        cv = window.create_layout("", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        cv.cell = cv.layout().create_cell("TOP")
        gui.settle()
        self.choose("least", "Other")
        self.enter("w", "2")
        self.assertEqual((self.field("w").text, self.says()), ("3", ""))

    # Properties of devices in the drawing

    def devices(self, *kinds):
        self.open(shapes=())
        panel.snap.checked = False
        self.addCleanup(setattr, panel.snap, "checked", True)
        layout = self.top.layout()
        for i, (cell, parameters) in enumerate(kinds):
            master = layout.create_cell(cell, LIBRARY, parameters)
            self.top.insert(pya.CellInstArray(master.cell_index(), pya.Trans(200000 * i, 0)))
        self.ed.refresh()
        self.view.clear_transactions()
        self.view.max_hier()
        self.view.zoom_fit()
        paths = []
        for inst in self.top.each_inst():
            path = pya.ObjectInstPath()
            path.cv_index, path.top = self.view.active_cellview_index, self.top.cell_index()
            path.append_path(pya.InstElement.new_i(inst))
            paths.append(path)
        self.view.object_selection = paths
        window.call_menu("cm_show_properties")
        gui.settle()
        self.addCleanup(self.close)
        self.show_page("properties_dialog")

    def button(self, name):
        found = [w for w in app.allWidgets() if w.objectName == name and w.isVisible()
                 and w.window().objectName == "properties_dialog"]
        if found:
            found[0].click()
            gui.settle()
        return bool(found)

    def close(self):
        self.button("cancel_button")

    def test_properties(self):
        dialog = "properties_dialog"
        for cell, name, first, good, bad in CASES:
            if cell == "via_1":
                continue
            with self.subTest(cell=cell, name=name):
                start = {"res_poly": dict(l=20, w=4), "res_diff": dict(l=13, w=2.8), "moscap": dict(x=28.5, y=28.5)}
                self.devices((cell, start.get(cell, {})))
                before = self.placed()
                for value, word in bad:
                    self.enter(name, value, TAB, dialog)
                    self.assertEqual(self.field(name, dialog).text, value)
                    self.assertIn(word, self.says(dialog))
                    self.assertEqual(self.placed(), before)
                    self.assertFalse(window.manager().has_undo())
                self.enter(name, good, TAB, dialog)
                self.assertEqual((self.field(name, dialog).text, self.says(dialog)), (good, ""))
                device, = self.placed()
                self.assertEqual(device[name], type(device[name])(good))
                self.assertTrue(self.button("ok_button"))
                self.assertEqual(self.placed(), [device])
                self.command("cm_undo")
                self.assertEqual(self.placed(), before)
                self.command("cm_redo")
                self.assertEqual(self.placed(), [device])
            self.doCleanups()

    # While typing

    def type(self, text, inside=None):
        """One key after the other, like a person. Gives the state after each one."""
        states = []
        for key in text:
            if key == "\b":
                press(int(qt.Key_Backspace), text=key)
            else:
                press(key, text=key)
            self.wait()
            states.append(self.usable() if inside else not self.says())
        return states

    def wait(self, seconds=0.08):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
        gui.settle()

    def usable(self, name="ok_button"):
        button, = (w for w in app.allWidgets() if w.objectName == name and w.isVisible()
                   and w.window().objectName == "properties_dialog")
        return button.isEnabled()

    def cursor(self, name, inside=None):
        field = self.field(name, inside)
        return field.text, field.cursorPosition, field.selectedText

    def no_popup(self):
        """Closes and reports a message box, which would stop everything."""
        found, timer = [], pya.QTimer(window)

        def look():
            box = app.activeModalWidget()
            if box is not None and box.objectName != "properties_dialog":
                found.append(box.windowTitle)
                box.close()
        timer.timeout = look
        timer.start(20)
        self.addCleanup(lambda: (timer.stop(), self.assertEqual(found, [])))

    def test_typing(self):
        """The buttons and the message follow each key. The text and the cursor stay with the user."""
        dialog = "properties_dialog"
        self.no_popup()
        self.devices(("fet_n", dict(w=5)))
        before = self.placed()
        field = self.field("w", dialog)
        place = field.mapTo(field.window(), pya.QPoint(0, 0)).y
        field.setFocus()
        field.selectAll()
        self.assertEqual(self.type("12.\b\b\b", dialog), [False, True, True, True, False, False])
        self.assertEqual(self.cursor("w", dialog), ("", 0, ""))
        self.assertEqual(self.type("61", dialog), [True, False])
        self.assertIn("3.4 – 60", self.says(dialog))
        self.assertEqual(field.mapTo(field.window(), pya.QPoint(0, 0)).y, place)
        # In the middle of the text
        field.cursorPosition = 1
        self.assertEqual(self.type(".", dialog), [True])
        self.assertEqual((self.cursor("w", dialog), self.says(dialog)), (("6.1", 2, ""), ""))
        self.assertEqual(self.placed(), before)
        self.assertFalse(window.manager().has_undo())
        press(TAB)
        gui.settle()
        self.assertEqual([round(d["w"], 9) for d in self.placed()], [6.1])
        # The next field was selected by the key and stays so.
        self.assertTrue(any(w.hasFocus() and w.selectedText == w.text for w in widgets(pya.QLineEdit_Native, dialog)))

    def test_enter(self):
        """Enter is the Ok button. It must not close the dialog with a bad value, nor be late for a good one."""
        dialog = "properties_dialog"
        self.no_popup()
        self.devices(("fet_n", dict(w=5)))
        before = self.placed()
        field = self.field("w", dialog)
        field.setFocus()
        field.selectAll()
        for key in ("2", int(ENTER)):
            press(key, text=key if key == "2" else "")
        self.assertFalse(self.usable())
        self.assertIn("3.4 – 60", self.says(dialog))
        self.assertEqual((self.placed(), self.field("w", dialog).text), (before, "2"))
        press("0", text="0")
        press(ENTER)
        gui.settle()
        self.assertFalse(widgets(pya.QLineEdit_Native, dialog))
        self.assertEqual([d["w"] for d in self.placed()], [20])
        self.command("cm_undo")
        self.assertEqual(self.placed(), before)

    def test_ok_before_judged(self):
        """A click right after the key finds a button that does not know the text yet."""
        dialog = "properties_dialog"
        self.no_popup()
        self.devices(("fet_n", dict(w=5)))
        before = self.placed()
        field = self.field("w", dialog)
        field.setFocus()
        field.selectAll()
        field.insert("2")
        self.assertTrue(self.usable())
        self.button("ok_button")
        self.assertFalse(self.usable())
        self.assertIn("3.4 – 60", self.says(dialog))
        self.assertEqual(self.placed(), before)
        field.selectAll()
        field.insert("7")
        self.wait()
        self.button("ok_button")
        self.assertEqual([d["w"] for d in self.placed()], [7])

    def test_typing_for_all(self):
        """The other devices are asked as well, and Ok gives them the value without leaving the field."""
        dialog = "properties_dialog"
        self.no_popup()
        self.devices(("fet_n", dict(w=5)), ("fet_n", dict(w=6)), ("res_poly", dict(l=20, w=4)))
        tree, = (w for w in widgets(pya.QTreeView_Native, dialog) if w.objectName == "tree")
        whole, = (w for w in app.allWidgets() if w.objectName == "apply_to_all_cbx" and w.isVisible())
        self.assertTrue(whole.checked)
        tree.setCurrentIndex(tree.model.index(0, 0, pya.QModelIndex()))
        gui.settle()
        self.show_page(dialog)
        before = sorted((d["w"] for d in self.placed()))
        field = self.field("w", dialog)
        field.setFocus()
        field.selectAll()
        # Up to 20 for the resistor, up to 60 for the transistor.
        states = self.type("30", dialog)
        self.assertEqual(states, [False, False])
        self.assertRegex(self.says(dialog), "res_poly.*4 – 20|3.4 – 60")
        self.assertFalse(self.usable("next_button") or self.usable("prev_button"))
        whole.click()
        gui.settle()
        self.assertTrue(self.usable())
        self.assertEqual(self.says(dialog), "")
        whole.click()
        gui.settle()
        self.assertFalse(self.usable())
        self.assertEqual(sorted((d["w"] for d in self.placed())), before)
        self.assertEqual(self.type("\b\b8", dialog)[-1], True)
        self.button("ok_button")
        self.assertEqual([d["w"] for d in self.placed()], [8, 8, 8])
        self.command("cm_undo")
        self.assertEqual(sorted((d["w"] for d in self.placed())), before)

    def test_typing_before_placement(self):
        self.tool("fet_n")
        self.unprotect()
        field = self.field("w")
        field.setFocus()
        field.selectAll()
        self.assertEqual(self.type("12"), [False, True])
        self.assertEqual(self.cursor("w"), ("12", 2, ""))
        self.mouse(0, 0)
        self.assertEqual([d["w"] for d in self.placed()], [12])

    def test_slow_device(self):
        """The keys do not wait for a PCell that needs long. Nothing is drawn, other fields stay."""
        library = pya.Library()
        library.layout().register_pcell("slow", Slow())
        library.register("Slow")
        self.addCleanup(library.delete)
        self.open(shapes=())
        self.choose("slow", "Slow")
        field = self.field("w")
        field.setFocus()
        field.selectAll()
        self.addCleanup(setattr, Slow, "pause", 0)
        Slow.pause = 0.1
        self.type("4")  # From here on it is known to be slow.
        self.wait(0.6)
        self.assertEqual((self.says(), self.field("twice").text), ("Twice: 10 → 8", "10"))
        Slow.asked = Slow.drawn = 0
        for key in "\b2.71828":
            start = time.monotonic()
            press(key if key != "\b" else int(qt.Key_Backspace), text=key)
            self.assertLess(time.monotonic() - start, 0.05)
        self.assertEqual((Slow.asked, self.cursor("w")), (0, ("2.71828", 7, "")))
        self.wait(1.2)
        self.assertIn("3", self.says())
        self.assertIn("使えません", self.says())
        self.assertEqual((Slow.drawn, self.field("twice").text), (0, "10"))
        self.assertLessEqual(Slow.asked, 3)
        self.assertEqual(self.cursor("w"), ("2.71828", 7, ""))

    def test_all_selected(self):
        """The same width for a transistor and a resistor. One of them can't have it."""
        dialog = "properties_dialog"
        self.devices(("fet_n", dict(w=5)), ("res_poly", dict(l=20, w=4)))
        before = self.placed()
        whole, = (w for w in app.allWidgets() if w.objectName == "apply_to_all_cbx" and w.isVisible())
        if not whole.checked:
            whole.click()
        # Whichever is shown first: 50 suits only the transistor, 3.4 as well.
        first = "fet_n" if self.field("w", dialog).text == "5" else "res_poly"
        if first == "res_poly":
            self.button("next_button")
        self.enter("w", "50", TAB, dialog)
        if self.placed() != before:
            # The dialog shows only one kind at a time then.
            self.assertEqual({d["w"] for d in self.placed()}, {4, 50})
        else:
            self.assertIn("res_poly", self.says(dialog))
            self.assertIn("4 – 20", self.says(dialog))

    def test_old_value(self):
        """A drawing with such a value opens and moves as before. Nothing rewrites it."""
        self.devices(("fet_n", dict(w=2)))
        self.close()
        self.assertEqual([d["w"] for d in self.placed()], [2])
        inst, = self.top.each_inst()
        self.view.transaction("Move")
        inst.transform(pya.Trans(1000, 0))
        self.view.commit()
        self.assertEqual([(d["w"], i.trans.disp.x) for d, i in zip(self.placed(), self.top.each_inst())], [(2, 1000)])
        self.command("cm_undo")
        self.assertEqual([d["w"] for d in self.placed()], [2])

    def test_schematic(self):
        """The part that draws the devices of the schematic never takes another size either."""
        layout = pya.Layout()
        library = pya.Library.library_by_name(LIBRARY, LIBRARY)
        good = schematic_tr1um.plain_cell(layout, library, dict(model="NMOS", w=10, l=1, nf=2))
        self.assertEqual(good.pcell_parameters_by_name()["w"], 5)
        with self.assertRaisesRegex(ValueError, "w = 2 .* 3.4"):
            schematic_tr1um.plain_cell(layout, library, dict(model="NMOS", w=2, l=1))
        with self.assertRaisesRegex(ValueError, "x = 2 .* 3.6"):
            schematic_tr1um.wrapper(layout, library, dict(model="DN", w=2, l=4))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Values)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device values failed")
