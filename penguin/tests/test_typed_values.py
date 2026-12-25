# SPDX-License-Identifier: GPL-3.0-or-later
"""#409 What the user types and clicks is what gets drawn.

Values go into the fields of KLayout with the keyboard, on a canvas with mouse events.
"""
# penguin: default mode
from pathlib import Path
import os
import sys
import time
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_draw_steps as steps
from penguin import editor, path_width, snap_marks
from real_keys import press
from test_path_keepout import B, P, app, gui, hooks, panel, qt, window

ENTER = int(qt.Key_Return)


def inside(widget, name):
    """The line edits in the visible widgets of this class, in the order of their place."""
    found, rest = [], [(widget, False)]
    while rest:
        w, hit = rest.pop()
        for child in w.children():
            if not isinstance(child, pya.QWidget_Native):
                continue
            now = hit or child.inherits(name)
            if now and isinstance(child, pya.QLineEdit_Native) and child.isVisible():
                found.append(child)
            rest.append((child, now))
    return sorted(found, key=lambda w: w.mapToGlobal(pya.QPoint(0, 0)).x)


class Typed(unittest.TestCase):
    mouse, mode, start, command = gui.StockGui.mouse, gui.StockGui.mode, steps.Steps.start, gui.StockGui.command
    setUpClass = classmethod(steps.Steps.setUpClass.__func__)
    open, shapes, design = steps.Steps.open, steps.Steps.shapes, steps.Steps.design

    def type(self, toolbox, *values):
        fields = inside(window, toolbox)
        self.assertTrue(fields, toolbox)
        for field, value in zip(fields, values):
            if value is None:
                continue
            field.setFocus()
            field.selectAll()
            field.insert(str(value))
            last = field
        gui.settle()
        press(ENTER)
        gui.settle()

    def move(self, *values):
        """The two fields of Move have neither a name nor a class of their own. They are the rightmost ones."""
        fields = [w for w in app.allWidgets() if isinstance(w, pya.QLineEdit_Native) and w.isVisible()
                  and not w.objectName and w.window().objectName == window.objectName]
        for field, value in zip(sorted(fields, key=lambda w: w.mapToGlobal(pya.QPoint(0, 0)).x)[-2:], values):
            field.setFocus()
            field.selectAll()
            field.insert(str(value))
        press(ENTER)
        gui.settle()

    def drawn(self):
        return [s for s in self.top.shapes(self.index).each() if not s.prop_id]

    def go(self, name):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[name]:
            node.next()
        self.view.current_layer = node
        self.index = node.current().layer_index()
        gui.settle()

    def width(self, value):
        """In the field beside the pointer, or in Tool Options before the first click."""
        fields = [w for w in app.allWidgets() if isinstance(w, pya.QLineEdit_Native) and w.isVisible()
                  and w.objectName == "width_le"]
        self.assertTrue(fields)
        panel.tick()
        hooks.width._watch()  # What was there before is known.
        fields[0].setFocus()
        fields[0].selectAll()
        fields[0].insert(value)
        press(ENTER)
        self.assertEqual(self.shown(), value)

    def shown(self):
        for _ in range(3):
            gui.settle()
            panel.tick()
            hooks.width._watch()
        texts = {w.text for w in app.allWidgets() if isinstance(w, pya.QLineEdit_Native) and w.isVisible()
                 and w.objectName == "width_le"}
        text, = texts
        # As numbers: for a width of an earlier drawing KLayout recalls "2.0", and the field shows 2.
        self.assertEqual(float(text), float(self.view.get_config("edit-path-width")))
        return text

    def refused(self, *words):
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        for word in words:
            self.assertIn(word, panel.status.text)
        self.ed.guard.vetoed = False

    def test_box(self):
        for size, fits in (((3.05, 4), True), ((1.8, 1.8), True), ((3.03, 4), False), ((1, 5), False)):
            with self.subTest(size=size):
                self.open(shapes=())
                self.mode("box")
                self.mouse(-10, -8)
                self.mouse(-4, -2, click=False)
                self.type("edt::BoxToolboxWidget", *size)
                if fits:
                    box, = (s.dbbox() for s in self.drawn())
                    self.assertEqual((round(box.width(), 6), round(box.height(), 6)), size)
                else:
                    self.refused("grid" if size[0] == 3.03 else "width")
                    self.assertFalse(self.drawn())
            self.doCleanups()

    def test_path_width(self):
        """The field keeps what was entered. A wire has that width, or the first click is refused."""
        for snap in (True, False):
            for value, words in (("1.8", ()), ("3.05", ()), ("4", ()), ("0.5", ("width", "1.8")), ("1.79", ("grid",)),
                                 ("1.75", ("width", "1.8")), ("0.23", ("grid",)), ("3.03", ("grid",))):
                with self.subTest(snap=snap, value=value):
                    self.open(shapes=())
                    panel.snap.checked = snap
                    self.addCleanup(setattr, panel.snap, "checked", True)
                    self.mode("path")
                    self.width(value)
                    self.canvas.setFocus()
                    self.mouse(-10, 8)
                    if words:
                        self.refused(*words)
                        self.assertIsNone(hooks.ed)
                    else:
                        self.assertFalse(self.ed.guard.vetoed, panel.status.text)
                        self.mouse(4, 8, click=False)
                        press(ENTER)
                        widths = [round(s.path_dwidth, 6) for s in self.drawn()]
                        if value == "3.05" and not snap:
                            # Nothing moves the center between two steps of the grid then.
                            self.assertEqual(widths, [])
                            self.refused("grid")
                        else:
                            self.assertEqual(widths, [float(value)], panel.status.text)
                    self.assertEqual(self.shown(), value)
                self.doCleanups()

    def test_width_during_the_wire(self):
        """The field at the pointer takes any value too. The next click is refused."""
        self.open(shapes=())
        self.mode("path")
        self.mouse(-10, 8)
        self.mouse(-4, 8, click=False)
        self.type("edt::PathConnectionToolboxWidget", None, None, "0.5")
        self.canvas.setFocus()
        self.assertEqual(self.shown(), "0.5")
        self.mouse(4, 8)
        self.refused("width", "1.8")
        self.assertFalse(self.drawn())

    def test_width_on_layers(self):
        """Another layer still raises the width. Back on its own layer the entry is unchanged."""
        self.open(shapes=())
        self.mode("path")
        self.width("0.5")
        self.go("M2")
        self.assertEqual(self.shown(), "3")
        self.go("M1")
        self.assertEqual(self.shown(), "0.5")
        self.go("M2")
        self.width("2")
        self.mouse(-10, 8)
        self.refused("width", "3")
        self.go("M1")
        self.assertEqual(self.shown(), "2")

    def test_path_length(self):
        for angle in ("ortho", "any", "diagonal"):
            for length, fits in ((5.05, True), (5.03, False)):
                with self.subTest(angle=angle, length=length):
                    self.open(angle=angle, shapes=())
                    self.mode("path")
                    self.mouse(-10, -8)
                    self.mouse(-4, -7, click=False)
                    self.type("edt::PathConnectionToolboxWidget", length, 0)
                    self.canvas.setFocus()
                    if fits:
                        self.mouse(-5, 6, click=False)
                        self.assertEqual(hooks.area.points[:1], [P(-10000, -8000)])
                        press(ENTER)
                        shape, = self.drawn()
                        self.assertIn("-4950,-8000" if shape.is_path() else "-3950,-9000", str(shape))
                    else:
                        # A straight wire may go on. A corner there is off the grid: refused, never moved.
                        for end in ((0, 6), (6, 6)):
                            self.mouse(-4, 3, click=False)
                            self.type("edt::PathConnectionToolboxWidget", *end)
                            self.canvas.setFocus()
                            self.refused("grid")
                            self.assertEqual(list(hooks.area.points), [P(-10000, -8000), P(-4970, -8000)])
                        self.mouse(-4, -8, click=False)
                        press(ENTER)
                        self.assertTrue(all("-4970,-8000" in str(s) for s in self.drawn()), self.drawn())
                self.doCleanups()

    def test_polygon_length(self):
        for length, fits in ((5.05, True), (5.03, False)):
            with self.subTest(length=length):
                self.open(angle="any", shapes=())
                self.mode("polygon")
                self.mouse(-10, -8)
                self.mouse(-4, -8, click=False)
                self.type("edt::ConnectionToolboxWidget", length, 0)
                self.canvas.setFocus()
                if fits:
                    for x, y in ((0, 6), (-length, 0)):
                        self.mouse(-7, 3, click=False)
                        self.type("edt::ConnectionToolboxWidget", x, y)
                        self.canvas.setFocus()
                    press(ENTER)
                    self.assertEqual([round(s.dbbox().width(), 6) for s in self.drawn()], [length], panel.status.text)
                else:
                    for x, y in ((0, 6), (-length, 0)):
                        self.mouse(-7, 3, click=False)
                        self.type("edt::ConnectionToolboxWidget", x, y)
                        self.canvas.setFocus()
                    press(ENTER)
                    self.refused("-4.97", "grid")
                    self.assertFalse(self.drawn())
            self.doCleanups()

    def test_no_slope_for_a_width_off_the_grid(self):
        """The outline of a 45° wire comes from the grid. It must not hide such a width."""
        self.open(angle="any", shapes=())
        self.view.set_config("edit-path-width", "3.03")
        path = pya.Path([P(-10000, -8000), P(-4000, -2000)], 3030)
        hooks.ed = self.ed
        for name in ("ed", "work", "base"):  # As hooks.clear() does, or the next drawing is judged with this one.
            self.addCleanup(setattr, hooks, name, None)
        hooks._prepare()
        self.assertIsNone(hooks._path_outline(path))
        path.width = 1000
        self.assertIsNone(hooks._path_outline(path))
        path.width = 3000
        self.assertIsNotNone(hooks._path_outline(path))

    def test_move(self):
        """An edit takes any value, exactly."""
        for tool, grip, dx in (("move", (0, 0), 1.03), ("partial", (5, 0), .123)):
            with self.subTest(tool=tool):
                self.open()
                self.mode("select")
                if tool == "move":
                    self.mouse(*grip)
                else:
                    self.view.cancel()
                self.mode(tool)
                self.mouse(*grip)
                self.mouse(grip[0] + 1, 0, click=False)
                self.move(dx, 0)
                right = max(s.dbbox().right for s in self.top.shapes(self.index).each())
                self.assertAlmostEqual(right, 5 + dx, places=6, msg=panel.status.text)
            self.doCleanups()

    def notice(self, value=None):
        marks = [m.value for m in hooks.width.marks if not m._destroyed()]
        self.assertEqual(marks, [value] if value else [], panel.status.text)

    def test_notice_of_the_list(self):
        """Another layer changes the width. The drawing shows it for a moment, and nothing else changes."""
        self.open(shapes=())
        self.mode("path")
        self.width("2")
        self.canvas.setFocus()
        self.mouse(-10, 8, click=False)
        self.notice()  # An entry of the user
        before = self.design()
        undo = window.menu().action("edit_menu.undo").is_enabled()
        self.go("M2")
        self.shown()
        self.notice("2 → 3 µm")
        self.mouse(-6, 6, click=False)
        mark, = hooks.width.marks
        self.assertEqual(mark.at, pya.DPoint(-10, 8))  # Where the pointer was. It does not follow.
        self.go("M1")
        self.shown()
        self.notice("3 → 2 µm")
        self.assertEqual((self.design(), self.view.selection_size()), (before, 0))
        self.assertEqual(window.menu().action("edit_menu.undo").is_enabled(), undo)
        self.mouse(-10, 8)
        self.notice()  # A click
        self.mouse(-4, 8, click=False)
        self.go("M2")
        self.shown()
        self.notice("2 → 3 µm")
        self.mode("select")
        panel.tick()
        hooks.width._watch()
        self.notice()
        # The same width on both layers
        self.mode("path")
        self.width("4")
        self.go("M1")
        self.shown()
        self.notice()
        self.go("M2")
        self.shown()
        self.notice()

    def test_notice_of_a_via(self):
        self.open()
        self.mode("path")
        self.mouse(-14, 0)
        self.mouse(-10, 0, click=False)
        self.notice()
        window.menu().action("@secrets.via").trigger()
        self.notice()
        self.mouse(-10, 0)
        self.assertEqual(hooks.layer, "M2", panel.status.text)
        self.shown()
        self.notice("2 → 3 µm")
        self.mouse(-10, 7, click=False)
        mark, = hooks.width.marks
        self.assertEqual(mark.at, pya.DPoint(-10, 0))
        self.mouse(-10, 7)
        self.notice()
        window.menu().action("@secrets.via_down").trigger()
        self.mouse(-10, 7)
        self.assertEqual(hooks.layer, "M1", panel.status.text)
        self.shown()
        self.notice("3 → 2 µm")

    def save(self, name):
        gui.settle()
        folder = os.environ.get("PENGUIN_IMAGES") or os.environ.get("PENGUIN_RESULTS")  # To look at the marks
        if folder:
            self.addCleanup(self.view.set_config, "background-color", self.view.get_config("background-color"))
            self.view.set_config("background-color", "#000000")
            gui.settle()
            self.canvas.grab().save(str(Path(folder) / f"{name}.png"))

    def test_time_of_the_notice(self):
        self.open(shapes=())
        self.mode("path")
        self.mouse(-10, 8, click=False)
        self.addCleanup(setattr, path_width, "NOTICE", path_width.NOTICE)
        path_width.NOTICE = .3

        def wait(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                gui.settle()

        self.addCleanup(self.canvas.setAttribute, qt.WA_UnderMouse, False)
        for under in (True, False):
            with self.subTest(under=under):
                self.canvas.setAttribute(qt.WA_UnderMouse, under)
                self.go("M2" if under else "M1")
                self.shown()
                self.assertEqual(len(hooks.width.marks), 1)
                wait(.5)
                # Over the list of layers nobody sees it. The time starts with the pointer on the drawing.
                self.assertEqual(len(hooks.width.marks), 0 if under else 1)
                if not under:
                    self.canvas.setAttribute(qt.WA_UnderMouse, True)
                    self.mouse(-8, 8, click=False)
                    self.assertEqual(len(hooks.width.marks), 1)
                    wait(.5)
                    self.notice()

    def painted(self):
        """The places of all values on the canvas now, the one of the notice first."""
        width, height = self.view.viewport_width(), self.view.viewport_height()
        mark, = hooks.width.marks
        image = pya.QImage(width, height, pya.QImage.Format_RGB32)
        painter = pya.QPainter(image)
        pen = snap_marks._Pen(painter, self.view, width / self.canvas.width, height)
        pen.draw(list(mark.sheet.lines))
        painter.end()
        return pen.taken

    WAYS = dict(right=(6, 0), up=(0, 6), left=(-6, 0), down=(0, -6))

    def test_notice_stays(self):
        """The text does not move with the pointer, and no straight way on covers it (#445)."""
        for came, start in (("left", (-9, 0)), ("right", (9, 0)), ("below", (0, -9)), ("above", (0, 9)),
                            ("slope", (-8, -8))):
            with self.subTest(came=came):
                self.open(shapes=(), angle="any")
                self.mode("path")
                self.mouse(*start)
                self.mouse(0, 0, click=False)
                window.menu().action("@secrets.via").trigger()
                self.mouse(0, 0)
                self.assertEqual(hooks.layer, "M2", panel.status.text)
                self.shown()
                self.notice("2 → 3 µm")
                mark, = hooks.width.marks
                self.assertEqual(mark.at, pya.DPoint(0, 0))
                place = self.painted()[0]
                self.save(f"notice-{came}-via")
                trans = self.view.viewport_trans()
                metal = pya.Region((trans * pya.DPath([pya.DPoint(*start), pya.DPoint(0, 0)], 2)).polygon().to_itype(1))
                metal += pya.Region((trans * pya.DBox(-1.7, -1.7, 1.7, 1.7)).to_itype(1))
                for name, (x, y) in self.WAYS.items():
                    for part in (.05, .3, 1):
                        self.mouse(part * x, part * y, click=False)
                        self.assertEqual(self.painted()[0], place, (name, part))
                    self.save(f"notice-{came}-{name}")
                    metal += pya.Region((trans * pya.DPath([pya.DPoint(0, 0), pya.DPoint(x, y)], 3)).polygon().to_itype(1))
                self.mouse(5, 5, click=False)
                self.mouse(-5, 5, click=False)  # Over the text or not, it stays.
                self.assertEqual(self.painted()[0], place)
                self.assertTrue((metal & pya.Region(place.to_itype(1))).is_empty(), (place, metal))
            self.doCleanups()

    def test_notice_at_the_place_of_the_via(self):
        """Smart snap places the via away from the pointer. The text belongs to the via."""
        self.open(shapes=())
        editor.put(self.top, "A", {"M1": pya.Region(B(-15000, -3000, -9000, 3000))})
        editor.put(self.top, "B", {"M2": pya.Region(B(3500, -6000, 7000, 6000))})
        gui.settle()
        panel.tick()
        self.mode("path")
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        window.menu().action("@secrets.via").trigger()
        self.mouse(0, 0)
        self.shown()
        mark, = hooks.width.marks
        via, = self.top.each_inst()
        self.assertEqual(mark.at, via.dtrans.disp + pya.DPoint())
        self.assertNotEqual(mark.at.x, 0)

    def test_notice_and_the_view(self):
        """It goes with the drawing, and is readable beside a via at the border."""
        self.open(shapes=())
        self.mode("path")
        self.mouse(-9, 0)
        self.mouse(0, 0, click=False)
        window.menu().action("@secrets.via").trigger()
        self.mouse(0, 0)
        self.shown()
        corner = self.painted()[0].center() - self.view.viewport_trans() * pya.DPoint(0, 0)
        screen = pya.DBox(0, 0, self.view.viewport_width(), self.view.viewport_height())
        for size in (3, 10, 40, 300):
            for x, y in ((0, 0), (.4, .3), (.99, 0), (-.99, 0), (0, .8), (0, -.8), (.99, .8), (-.99, -.8)):
                with self.subTest(size=size, x=x, y=y):
                    center = pya.DPoint(-x * size, -y * size)
                    self.view.zoom_box(pya.DBox(center, center).enlarged(size, size * screen.height() / screen.width()))
                    gui.settle()
                    box = self.painted()[0]
                    self.assertTrue(box.inside(screen), box)
                    if not x and not y and size > 3:
                        now = box.center() - self.view.viewport_trans() * pya.DPoint(0, 0)
                        self.assertEqual((now.x > 0, now.y > 0), (corner.x > 0, corner.y > 0))

    def test_values_evade_the_notice(self):
        self.open(shapes=())
        D = pya.DPoint
        first = snap_marks.Width(self.view, D(0, 0), 1.5, None, "2 → 3 µm")
        self.addCleanup(first._destroy)
        hooks.width.marks.append(first)
        at = self.view.viewport_trans().inverted() * self.painted()[0].center()
        gap = snap_marks.Gap(self.view, D(at.x - 3, at.y - .5), D(at.x + 3, at.y - .5), "1.4")
        self.addCleanup(gap._destroy)
        a, b = self.painted()
        self.assertFalse(a.touches(b), (a, b))

    def test_notice_ends_quietly(self):
        """Only the text goes away. The wire in work is not painted anew."""
        self.open(shapes=())
        self.mode("path")
        self.mouse(-9, 0)
        self.mouse(0, 0, click=False)
        window.menu().action("@secrets.via").trigger()
        self.mouse(0, 0)
        self.shown()
        self.mouse(5.5, 0, click=False)
        box, before = self.painted()[0], self.canvas.grab().toImage()
        shape = str(self.spy.shape)
        hooks.width.hide()
        gui.settle()
        after = self.canvas.grab().toImage()
        self.assertEqual(str(self.spy.shape), shape)
        ratio, height = before.width() / self.canvas.width, before.height()
        ratio *= self.canvas.width / self.view.viewport_width()
        text = pya.DBox(box.left * ratio, height - box.top * ratio, box.right * ratio, height - box.bottom * ratio).enlarged(6)
        changed = [(x, y) for x in range(before.width()) for y in range(height) if before.pixel(x, y) != after.pixel(x, y)]
        self.assertTrue(changed)
        self.assertFalse([p for p in changed if not text.contains(pya.DPoint(*p))][:5])


if __name__ == "__main__":
    if not unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Typed)).wasSuccessful():
        raise RuntimeError("Typed values failed")
