# SPDX-License-Identifier: GPL-3.0-or-later
"""The guide for new users: each step ends with the real action, and nothing gets in the way (#550).

Synthetic Qt input, offscreen. The DRC deck is the official one.
"""
# penguin: default mode
# penguin: default devices
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_keys
import test_stock_gui as gui
from penguin import dimension, editor, placement, programs, schematic, tour, tour_card, ui, wording

panel, window, app, qt = ui.panel, gui.window, pya.QApplication, pya.Qt
SHOTS = os.environ.get("PENGUIN_TOUR_SHOTS")


def wait(seconds=0.0, until=None):
    end = time.monotonic() + seconds
    gui.settle()
    while time.monotonic() < end and not (until and until()):
        app.processEvents()
        time.sleep(.005)
    return until is None or bool(until())


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        window.resize(1180, 752)
        window.show()
        gui.settle()

    def setUp(self):
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)
        self.addCleanup(self.finish)
        panel.guide()
        self.tour = panel.tour
        self.view, self.ed = self.tour.view, self.tour.ed
        wait(.4)
        self.canvas = dimension.canvas(self.view)

    def finish(self):
        if not self.view._destroyed():
            self.view.cancel()
        if panel.tour:
            panel.tour.close()
        while window.views():
            window.close_current_view()
        gui.settle()

    # The hand

    def pixel(self, x, y):
        at, scale = self.view.viewport_trans() * pya.DPoint(x, y), self.view.viewport_width() / self.canvas.width
        return round(at.x / scale), self.canvas.height - 1 - round(at.y / scale)

    def send(self, kind, x, y, button=qt.NoButton, held=qt.NoButton):
        """To whatever widget lies there, as Qt does it."""
        spot = pya.QPoint(x, y)
        target = self.canvas.childAt(spot) or self.canvas
        at = target.mapFrom(self.canvas, spot) if target is not self.canvas else spot
        app.sendEvent(target, pya.QMouseEvent(kind, pya.QPointF(at), button, held, qt.NoModifier))
        gui.settle()

    def move(self, x, y):
        self.send(pya.QEvent.MouseMove, *self.pixel(x, y))

    def click(self, x, y):
        self.move(x, y)
        self.press(*self.pixel(x, y))

    def press(self, x, y):
        self.send(pya.QEvent.MouseButtonPress, x, y, qt.LeftButton, qt.LeftButton)
        self.send(pya.QEvent.MouseButtonRelease, x, y, qt.LeftButton)

    def drag(self, a, b, steps=8):
        self.move(*a)
        self.send(pya.QEvent.MouseButtonPress, *self.pixel(*a), qt.LeftButton, qt.LeftButton)
        for k in range(1, steps + 1):
            at = [p + (q - p) * k / steps for p, q in zip(a, b)]
            self.send(pya.QEvent.MouseMove, *self.pixel(*at), held=qt.LeftButton)
        self.send(pya.QEvent.MouseButtonRelease, *self.pixel(*b), qt.LeftButton)

    def key(self, key):
        window.activateWindow()  # Offscreen no window manager does it on the click before.
        self.canvas.setFocus()
        gui.settle()  # Until then the keys go to the dialog that was closed.
        real_keys.press(key)
        wait(.3)

    def tool(self, title):
        panel.toolbar.button(title).click()
        wait(.3)

    def reaches(self, name, seconds=4):
        self.assertTrue(wait(seconds, lambda: self.tour.over or self.tour.name == name),
                        (self.tour.name, panel.status.text))
        self.assertEqual(self.tour.name, name)

    def shot(self, name):
        if SHOTS:
            wait(.2)
            window.grab().save(str(Path(SHOTS) / f"{name}.png"))

    def marked(self):
        """The widget that carries the mark, or the place in micron on the canvas."""
        label = self.tour.mark.label
        if label is None:
            return None
        parent = label.parentWidget()
        if parent != self.canvas:
            return parent
        scale = self.view.viewport_width() / self.canvas.width
        middle = pya.DPoint((label.x + label.width / 2) * scale, (self.canvas.height - label.y - label.height / 2) * scale)
        return self.view.viewport_trans().inverted() * middle

    def on_button(self, title):
        button, label = panel.toolbar.button(title), self.tour.mark.label
        self.assertIsNotNone(label)
        self.assertEqual((label.parentWidget(), label.x, label.width), (button.parentWidget(), button.x, button.width))

    # The five steps

    def place(self):
        self.tool("Place")
        panel.placement.pick.click()
        wait(.3)
        for x, y in tour.DEVICES.values():
            self.assertTrue(panel.placement.pickup.active, panel.status.text)
            uid, = panel.placement.pickup.queue[panel.placement.pickup.index]
            inst = schematic._instances(self.ed.top, self.ed.project)[uid]
            box, at = inst.dbbox(), inst.dtrans.disp
            held = panel.tracking.pointer
            near = pya.DPoint(min(max(held.x, box.left), box.right), min(max(held.y, box.bottom), box.top))
            self.click(x + near.x - at.x, y + near.y - at.y)
            wait(.4)
        self.assertFalse(list(placement.staged_units(self.ed.top, self.ed.project)), panel.status.text)

    def draw(self, *points):
        for point in points:
            self.click(*point)

    def test_all_steps(self):
        self.assertEqual((self.tour.name, self.view.title), ("place", tour.words("tab")))
        self.on_button("Place")
        self.shot("place")
        self.place()
        self.reaches("stop")
        self.on_button("Path")
        self.tool("Path")
        self.assertLess(self.marked().distance(pya.DPoint(*tour.START)), .2)
        self.draw(tour.START)
        self.move(12, 14)
        wait(1.2)
        self.assertEqual(self.tour.name, "stop", "The wire is still free")
        self.move(12, 8)
        wait(.3)
        self.shot("stop")
        self.reaches("via")
        self.key("V")
        self.click(*tour.CUT)
        self.assertEqual(self.tour._vias(), 1, panel.status.text)
        self.move(12, 5)
        self.shot("via")
        wait(1.2)
        self.assertEqual((self.tour.name, self.marked()), ("via", None), "The wire is not finished")
        self.assertIsNotNone(panel.stock_preview.ed)
        self.key(qt.Key_Return)
        self.reaches("mark")
        self.on_button("Select")
        self.tool("Select")
        at = dict(tour.schematic_units(self.ed))["M2"].dbbox().center()
        self.assertLess(self.marked().distance(at), .2)
        self.click(at.x, at.y)  # Select drags what is selected.
        wait(.4)
        near = dict(tour.schematic_units(self.ed))["M1"].dbbox()
        self.assertLess(self.marked().distance(pya.DPoint(near.right, at.y)), .2)
        self.shot("picked")
        self.drag((at.x, at.y), (at.x - 1.2, at.y))
        self.assertTrue(wait(2, lambda: panel.passing.frames), panel.status.text)
        wait(.4)
        self.shot("mark")
        self.assertEqual(self.tour.name, "mark", "The frame alone is not all")
        tab = next(p for p in panel.passing.tabs.places if p)
        self.press(tab[0] + 9, tab[1] + 4)
        self.assertTrue(panel.passing.notes)
        self.reaches("check")
        self.on_button("DRC")
        self.tool("DRC")
        self.assertTrue(wait(60, lambda: self.tour._findings()), panel.status.text)
        wait(.4)
        tree = panel.findings.drc.tree
        self.assertEqual(self.marked(), tree.viewport)
        self.shot("check")
        row = tree.visualItemRect(self.tour._row(tree)).center()
        for kind, held in ((pya.QEvent.MouseButtonPress, qt.LeftButton), (pya.QEvent.MouseButtonRelease, qt.NoButton)):
            app.sendEvent(tree.viewport, pya.QMouseEvent(kind, pya.QPointF(row), qt.LeftButton, held, qt.NoModifier))
        self.assertTrue(wait(4, lambda: self.tour.over))
        self.assertIsNone(panel.tour)
        self.assertEqual(panel.status.text, tour.words("done").replace("\n", " "))
        self.assertEqual(window.current_view(), self.view)


    # What the guide must not do

    def go(self, name):
        """To a step without its action."""
        for _ in range(tour_card.STEPS.index(name) - self.tour.step):
            self.tour.skip()
        self.assertEqual((self.tour.over, self.tour.name), (False, name))

    def button(self, button):
        """A press on the card, where the button is on the screen."""
        at = button.mapTo(self.canvas, pya.QPoint(button.width // 2, button.height // 2))
        self.assertEqual(self.canvas.childAt(at), button)
        self.press(at.x, at.y)

    def assert_gone(self):
        self.assertIsNone(panel.tour)
        wait(.4)
        self.assertFalse([w.objectName for w in app.allWidgets() if w.objectName.startswith("penguin_tour") and w.isVisible()])

    def test_skip(self):
        """Every step can be left out, and the last one ends the guide."""
        seen = []
        for _ in tour_card.STEPS:
            seen.append((self.tour.name, self.tour.card.text.text))
            self.button(self.tour.card.skip)
        self.assertEqual(seen, [(name, tour.words(name)) for name in tour_card.STEPS])
        self.assertEqual(panel.status.text, tour.words("done").replace("\n", " "))
        self.assert_gone()

    def test_size(self):
        """Every text fits in both languages, and the card keeps its size."""
        for language in "ja", "en":
            wording.language = language
            self.finish()
            panel.guide()
            self.tour = panel.tour
            self.view = self.tour.view
            wait(.4)
            sizes = set()
            for step, name in enumerate(tour_card.STEPS, 1):
                self.tour.card.show(name, step)
                gui.settle()
                text = self.tour.card.text
                text.setMinimumSize(0, 0)  # The hint is never below it.
                self.assertLessEqual(text.sizeHint().width, text.width, name)
                self.assertLessEqual(text.sizeHint().height, text.height, name)
                sizes.add((self.tour.card.frame.width, self.tour.card.frame.height))
            self.assertEqual(len(sizes), 1, language)
            self.assertLess(max(sizes)[0], 400)

    def test_close(self):
        """At every step, and Assist opens a new one."""
        for name in tour_card.STEPS:
            with self.subTest(name):
                self.go(name)
                before = self.view, self.ed.top.dbbox()
                self.button(self.tour.card.close)
                self.assert_gone()
                self.assertEqual((window.current_view(), self.ed.top.dbbox()), before)
                window.menu().action("@toolbar.penguin_assist.guide").trigger()
                gui.settle()
                self.tour = panel.tour
                self.view, self.ed = self.tour.view, self.tour.ed
                self.assertEqual(self.tour.name, "place")
                wait(.4)
                self.canvas = dimension.canvas(self.view)

    def test_unfinished_wire(self):
        """Skip and close leave the wire on the pointer, and Enter ends it as always."""
        self.go("stop")
        self.tool("Path")
        layer = self.ed.top.layout().layer(*editor.LAYERS["M1"])
        wires = lambda: [str(s.path) for s in self.ed.top.shapes(layer).each() if s.is_path()]
        before = wires()
        self.click(*tour.START)
        self.click(12, 15)
        self.button(self.tour.card.skip)
        self.assertTrue(self.tour.drawing())
        self.button(self.tour.card.close)
        self.assert_gone()
        self.assertEqual((self.view.mode_name(), wires()), ("path", before))
        self.move(12, 14)
        self.key(qt.Key_Return)
        self.assertEqual(len(wires()), len(before) + 1, panel.status.text)

    def test_picked_up(self):
        """A device on the pointer stays there."""
        self.tool("Place")
        panel.placement.pick.click()
        wait(.3)
        self.button(self.tour.card.skip)
        self.assertTrue(panel.placement.pickup.active)
        self.button(self.tour.card.close)
        self.assertTrue(panel.placement.pickup.active)
        self.key(qt.Key_Escape)
        self.assertFalse(panel.placement.pickup.active)

    def test_mouse_through_the_card(self):
        """The pointer above the card still moves the tool, and the card never has the focus."""
        self.go("stop")
        frame = self.tour.card.frame
        for child in (self.tour.card.art, self.tour.card.text):
            at = child.mapTo(self.canvas, pya.QPoint(child.width // 2, child.height // 2))
            self.move(0, 0)
            old = panel.tracking.pointer
            self.send(pya.QEvent.MouseMove, at.x, at.y)
            self.assertGreater(panel.tracking.pointer.distance(old), 5)
        self.assertFalse([w for w in frame.children() if w is not None and w.isWidgetType() and w.focusPolicy != qt.NoFocus])

    def test_one_mark(self):
        """Never two of them, and the card is not in the way of the place."""
        for name in tour_card.STEPS:
            self.go(name)
            wait(.4)
            shown = [w for w in app.allWidgets() if w.objectName == "penguin_tour_mark" and w.isVisible()]
            self.assertLessEqual(len(shown), 1, name)
        self.assertEqual(tour_card.STEPS, tuple(k for k in tour.TEXTS if k in tour_card.STEPS))
        self.go("check")
        for width, height in ((1180, 752), (900, 560)):
            window.resize(width, height)
            for x, y in (tour.START, tour.DEVICES["M2"]):
                for zoom in (30, 8, 3):
                    self.view.zoom_box(pya.DBox(x - zoom, y - zoom, x + zoom, y + zoom))
                    with patch.object(self.tour, "target", return_value=pya.DPoint(x, y)):
                        self.tour._draw()
                        mark, card = self.tour.mark.label, self.tour.card.frame
                        self.assertFalse(mark.geometry.intersects(card.geometry), (width, zoom))
        window.resize(1180, 752)

    def test_other_tab(self):
        """The guide waits in its own tab, and ends with it."""
        window.create_layout(editor.PROCESS.name, 1)
        other = window.current_view()
        wait(.4)
        self.assertIsNone(self.tour.mark.label)
        self.assertIsNotNone(panel.tour)
        panel.guide()  # It comes to the front, and there is no second one.
        self.assertEqual(window.current_view(), self.view)
        self.assertEqual(window.views(), 2)
        wait(.4)
        self.assertIsNotNone(self.tour.mark.label)
        window.close_current_view()
        self.assertTrue(wait(2, lambda: panel.tour is None))
        self.assertEqual(window.current_view(), other)

    def test_without_xschem(self):
        """The project in the package is what Xschem exports, and opens without it."""
        with tempfile.TemporaryDirectory() as fresh, tempfile.TemporaryDirectory() as packed:
            drawn = tour.practice(fresh)
            with patch.object(programs, "packaged", return_value=True), patch.object(programs, "find_xschem", return_value=None):
                ready = tour.practice(packed)
        own = "source", "symbols", "header_symbol"  # Places on this machine.
        strip = lambda p: json.loads(json.dumps({k: v for k, v in p.items() if k not in own}))
        self.assertEqual(strip(ready), strip(drawn))
        self.finish()
        with patch.object(programs, "packaged", return_value=True), patch.object(programs, "find_xschem", return_value=None):
            panel.guide()
            self.view = panel.tour.view
            self.assertEqual({name for name, _ in tour.schematic_units(panel.tour.ed)}, set(tour.DEVICES))

    def test_first_waits(self):
        """Not above a dialog, not beside a drawing, and not for a script."""
        self.finish()
        self.assertTrue(wait(5, lambda: not panel.starting))
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        change = patch.object(tour, "_home", return_value=Path(home.name))
        change.start()
        self.addCleanup(change.stop)
        self.assertFalse(tour.First(panel).waiting, "This is a run of a script")
        with patch.object(tour, "scripted", return_value=False):
            first = tour.First(panel)
            self.assertTrue(first.waiting)
            dialog = pya.QDialog(window)
            dialog.setModal(True)
            dialog.show()
            gui.settle()
            first.tick()
            self.assertTrue(first.waiting)
            self.assertIsNone(panel.tour)
            dialog.close()
            gui.settle()
            window.create_layout(editor.PROCESS.name, 1)
            first.tick()
            self.assertEqual((first.waiting, panel.tour, tour.seen()), (False, None, False))
            window.close_current_view()
            first = tour.First(panel)
            with patch.object(tour, "practice", side_effect=OSError("no space")):
                first.tick()
            self.assertEqual((panel.tour, tour.seen()), (None, False), "A failed start is not the first one")
            first = tour.First(panel)
            first.tick()
            self.assertIsNotNone(panel.tour)
            self.assertTrue(tour.seen())
            self.view = panel.tour.view
            self.assertFalse(tour.First(panel).waiting)

    def test_copied_device(self):
        """Two devices of one name: no mark for them, but the card works and nothing ends KLayout."""
        self.assertEqual(len(tour.schematic_units(self.ed)), 2)
        inst = dict(tour.schematic_units(self.ed))["M2"]
        with self.ed.change("copy"):
            self.ed.top.insert(inst).transform(pya.Trans(0, 9000))
        self.assertEqual(tour.schematic_units(self.ed), [])
        wait(.4)
        for _ in tour_card.STEPS[1:]:
            self.button(self.tour.card.skip)
            self.view.zoom_box(tour.SHOWN)
            wait(.2)
        self.assertEqual(self.tour.name, "check")
        self.button(self.tour.card.close)
        self.assert_gone()

    def test_error_in_a_handler(self):
        """A handler of Qt that raises ends KLayout, so none does."""
        with patch.object(self.tour, "_draw", side_effect=KeyError("test")), patch.object(tour.traceback, "print_exc") as told:
            self.button(self.tour.card.skip)
            self.view.zoom_box(tour.SHOWN)
        self.assertGreaterEqual(told.call_count, 2)
        self.assertEqual(self.tour.name, "stop")

    def test_deleted_devices(self):
        """No device is not all of them placed, and Undo cannot take the exercise away."""
        before = {name: str(inst.trans) for name, inst in tour.schematic_units(self.ed)}
        with self.ed.change("delete"):
            for _, inst in tour.schematic_units(self.ed):
                inst.delete()
        wait(1.2)
        self.assertEqual(self.tour.name, "place")
        for _ in range(3):
            window.cm_undo()
            wait(.2)
        self.assertEqual({name: str(inst.trans) for name, inst in tour.schematic_units(self.ed)}, before)
        self.assertEqual(self.tour.name, "place")

    def test_undone_via(self):
        """A via of an earlier step that is undone does not count against the next one."""
        self.go("via")
        with patch.object(self.tour, "_vias", return_value=1):
            self.tour.vias = 1
            self.tour.tick()
        self.tour.tick()  # Undone.
        with patch.object(self.tour, "_vias", return_value=1):
            self.assertTrue(self.tour.did_via())

    def test_file_in_the_tab(self):
        """A file of the user in the tab of the guide has nothing of the guide."""
        with tempfile.TemporaryDirectory() as folder:
            layout = pya.Layout()
            layout.create_cell("MINE")
            layout.write(folder + "/mine.gds")
            self.view.load_layout(folder + "/mine.gds", False)
            self.assertTrue(wait(2, lambda: panel.tour is None))
        self.assertIn("mine.gds", self.view.title)

    def test_path_after_the_guide(self):
        """The guide sets no width: Path still finds the one of the layer in a drawing of the user."""
        self.go("stop")
        self.tool("Path")
        self.button(self.tour.card.close)
        for first in (True, False):
            if not first:
                self.ed = panel.generate(tour.FOLDER / f"{tour.CELL}.sch")
                self.view = self.ed.view
                self.view.zoom_box(tour.SHOWN)
                wait(.6)
                self.canvas = dimension.canvas(self.view)
                tour.set_layer(self.view, editor.LAYERS["M1"])
                self.tool("Path")
            shapes = self.ed.top.shapes(self.ed.top.layout().layer(*editor.LAYERS["M1"]))
            before = shapes.size()
            self.draw((-20, 17), (-10, 17))
            self.key(qt.Key_Return)
            self.assertEqual(shapes.size(), before + 1, panel.status.text)
            self.assertIn(1800, [s.path_width for s in shapes.each() if s.is_path()])

    def test_edited_schematic(self):
        """The user can edit the practice schematic. The next guide takes a new one."""
        with tempfile.TemporaryDirectory() as root:
            first = tour._own(Path(root)) / f"{tour.CELL}.sch"
            self.assertEqual(tour._own(Path(root)), first.parent)
            first.write_text(first.read_text() + "* mine")
            second = tour._own(Path(root))
            self.assertNotEqual(second, first.parent)
            self.assertEqual(tour._own(Path(root)), second)
            self.assertTrue(first.read_text().endswith("* mine"))
            with patch.object(schematic, "read", side_effect=subprocess.TimeoutExpired("xschem", 45)):
                with patch.object(tour.traceback, "print_exc"):
                    self.assertEqual(tour.practice(root)["cell"], tour.CELL)

    def test_starts(self):
        """Real starts with settings of their own: the first, the second, and one with a file."""
        here = Path(__file__).resolve()

        def start(home, name, *files):
            out = Path(home) / name
            with open(Path(home) / f"{name}.log", "w") as log:
                return out, subprocess.Popen([str(here.parents[1] / "run"), *files, "-rm", str(here.with_name("tour_start.py"))],
                                             env=dict(os.environ, PENGUIN_HOME=home, PENGUIN_TOUR_OUT=str(out)),
                                             stdout=log, stderr=subprocess.STDOUT)

        def end(run):
            out, process = run
            try:
                process.wait(timeout=90)
            finally:
                process.kill()
            log = out.with_suffix(".log").read_text()
            self.assertTrue(out.is_file(), log)
            return json.loads(out.read_text())

        with (tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two,
              tempfile.TemporaryDirectory() as three):
            layout = pya.Layout()
            layout.create_cell("MINE").shapes(layout.layer(8, 0)).insert(pya.Box(0, 0, 5000, 5000))
            layout.write(str(Path(two) / "mine.gds"))
            runs = start(one, "first"), start(two, "file", str(Path(two) / "mine.gds"))
            self.assertEqual(end(runs[0]), {"guide": True, "cells": ["CurrentMirror"]})
            self.assertEqual(end(runs[1]), {"guide": False, "cells": ["MINE"]})
            self.assertEqual(end(start(one, "second")), {"guide": False, "cells": []})
            with patch.dict(os.environ, PENGUIN_TOUR_CRASH="1"):  # The settings are not written then.
                self.assertEqual(end(start(three, "first"))["guide"], True)
            self.assertEqual(end(start(three, "second")), {"guide": False, "cells": []})

result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Guide))
if not result.wasSuccessful():
    raise RuntimeError("The guide failed")
