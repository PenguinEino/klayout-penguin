# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""Click the red frames that an edit leaves, with real mouse and key events."""
import os
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_free_edits as free
from penguin import dimension, open_edits, overlap, trouble_look, wording
from penguin.editor import LAYERS
from test_stock_gui import app, qt, settle, window

dock = free.dock
SHOTS = Path(os.environ.get("PENGUIN_RESULTS", "."))


class TroubleLook(unittest.TestCase):
    for _name in ("mouse", "mode", "key", "command", "fixture", "show_all", "unit", "region", "start", "rest",
                  "revision", "act", "undo", "grip", "onto", "draw_box"):
        locals()[_name] = getattr(free.FreeEdits, _name)
    del _name
    setUpClass = free.FreeEdits.__dict__["setUpClass"]

    def setUp(self):
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)

    def frame(self, rule):
        """The box in µm of the frame that stands for this rule."""
        found = [box for box, faults in dock.passing.marked if any(f.rule == rule for f in faults)]
        self.assertTrue(found, [f.rule for _, faults in dock.passing.marked for f in faults])
        return found[0].to_dtype(self.ed.dbu)

    def click_line(self, box):
        """The middle of the left line of a frame."""
        self.mode("select")
        self.mouse(box.left, box.center().y)
        settle()

    def notes(self):
        return [p.text for m in dock.passing.notes for p in m.parts if isinstance(p, pya.QLabel)]

    def frames(self):
        return list(dock.passing.frames)

    def shot(self, name):
        settle()
        window.grab().save(str(SHOTS / f"{name}.png"))

    def too_close(self, above=False):
        """Two boxes of M1 beside the circuit, then a real Move brings them 1 µm apart.

        The minimum of 1.4 µm pulls from afar on this grid of 0.5 µm, so the view is close enough to stay out of its reach.
        ``above`` puts a strip of M2 below the tab of the frame.
        """
        self.start()
        edge = self.ed.top.bbox().to_dtype(self.ed.dbu)
        x, y = round(edge.right) + 4, round(edge.bottom)
        self.view.zoom_box(pya.DBox(x - 2, y - 5, x + 14, y + 6))
        settle()
        self.assertTrue(self.draw_box("M1", x, y) and self.draw_box("M1", x + 8, y), dock.status.text)
        if above:
            self.assertTrue(self.draw_box("M2", x, y + 4, 12, 3), dock.status.text)
        self.assertTrue(self.act("move", x + 10, y + 2, -3, 0)[0], dock.status.text)
        left, right = sorted((s.dbbox() for s in self.ed.top.shapes(self.ed.top.layout().layer(*LAYERS["M1"])).each()
                              if s.dbbox().left >= x), key=lambda b: b.left)
        self.assertAlmostEqual(right.left - left.right, 1)
        return x, y

    def test_a_click_says_the_row_of_the_result_and_the_frame_stays(self):
        x, y = self.too_close()
        gap, frames, revision = self.frame("M1.S1"), self.frames(), self.revision()
        self.assertTrue(frames and not self.notes())
        self.click_line(gap)
        self.assertEqual(self.notes(), ["M1 間隔 (最小 1.4、実際 1)"])
        self.assertEqual((self.frames(), self.revision()), (frames, revision))
        self.shot("gap")
        # The words follow a zoom.
        self.view.zoom_out()
        settle()
        self.assertEqual(self.notes(), ["M1 間隔 (最小 1.4、実際 1)"])
        # A click elsewhere selects and ends only the words.
        self.mouse(x + 1, y + 1)
        self.assertEqual(len(list(self.view.each_object_selected())), 1)
        self.assertEqual((self.notes(), self.frames()), ([], frames))
        # Esc ends both.
        self.click_line(gap)
        self.assertTrue(self.notes())
        self.key(pya.Qt.Key_Escape)
        self.assertFalse(self.notes() or self.frames())

    def test_the_shape_below_a_frame_is_selected_as_without_it(self):
        self.too_close()
        gap = self.frame("M1.S1")
        # The line of the frame runs over the metal at the gap.
        at = pya.DPoint(gap.left - .05, gap.center().y)
        self.mode("select")
        self.view.clear_object_selection()
        self.mouse(at.x, at.y)
        taken = [str(o.shape) for o in self.view.each_object_selected()]
        self.assertTrue(len(taken) == 1 and self.notes(), (taken, self.notes()))
        self.key(pya.Qt.Key_Escape)
        self.assertFalse(self.frames())
        self.view.clear_object_selection()
        self.mode("select")
        self.mouse(at.x, at.y)
        self.assertEqual([str(o.shape) for o in self.view.each_object_selected()], taken)
        self.assertFalse(self.notes())

    def test_the_words_end_with_undo_and_redo(self):
        self.too_close()
        self.click_line(self.frame("M1.S1"))
        self.assertTrue(self.notes())
        self.command("cm_undo")
        dock.tick()
        self.assertFalse(self.notes() or self.frames())
        self.command("cm_redo")
        dock.tick()
        self.assertFalse(self.notes() or self.frames())

    def test_the_words_end_with_the_next_edit(self):
        x, y = self.too_close()
        self.click_line(self.frame("M1.S1"))
        self.assertTrue(self.notes())
        self.mode("move")
        self.mouse(x + 1, y + 1)
        self.assertFalse(self.notes() or self.frames())

    def test_drawing_keeps_its_clicks(self):
        x, y = self.too_close()
        gap = self.frame("M1.S1")
        self.click_line(gap)
        self.assertTrue(self.notes())
        # M2 may cross the frame. The same two clicks as ever draw it.
        before = self.revision()
        self.assertTrue(self.draw_box("M2", gap.left, gap.center().y, 4, 5), dock.status.text)
        self.assertNotEqual(self.revision(), before)
        self.assertFalse(self.notes())
        self.assertFalse(self.ed.view.is_transacting())

    def bridge(self):
        """Draw a free box of M1, then a real Move puts it across two nets."""
        self.start()
        dbu, state = self.ed.dbu, self.ed.base
        nets = [n for n in ("GND", "Y", "A", "B", "VDD") if not state.region(n, "M1").is_empty()]
        pairs = [(m, n, p) for i, m in enumerate(nets) for n in nets[i + 1:]
                 for p in state.region(m, "M1").separation_check(state.region(n, "M1"), 9000).each()
                 if p.first.dy() == 0 or p.first.dx() == 0]
        # Several gaps are equally small, and the check lists them in another order on Linux. Take the upper one.
        first, second, pair = min(pairs, key=lambda c: (c[2].distance(), nets.index(c[0]), nets.index(c[1]),
                                                        -c[2].bbox().bottom))
        gap = pair.bbox().to_dtype(dbu)
        edge = self.ed.top.bbox().to_dtype(dbu)
        x, y, size = round(edge.right) + 4, round(edge.bottom), round(pair.distance() * dbu) + 2
        whole = self.view.box()
        # Seen from afar, 8 pixels are most of this small box and it lines up with the circuit.
        self.view.zoom_box(pya.DBox(x - 2, y - 5, x + 14, y + 6))
        settle()
        self.assertTrue(self.draw_box("M1", x, y, size, size), dock.status.text)
        self.view.zoom_box(whole)
        settle()
        at = pya.DPoint(x + size / 2, y + size / 2)
        self.assertTrue(self.act("move", at.x, at.y, gap.center().x - at.x, gap.center().y - at.y)[0])
        return {first, second}

    def test_a_short_names_its_nets(self):
        nets = self.bridge()
        box = self.frame("SHORT")
        self.view.zoom_box(box.enlarged(8, 8))  # Look closer, as one does to read a frame.
        settle()
        self.click_line(box)
        rows = self.notes()[0].split("\n")
        self.assertIn(rows[0], [f"短絡 ({a}, {b})" for a, b in (sorted(nets), sorted(nets)[::-1])])
        self.assertTrue(all(r.startswith(("短絡 (", "M1 間隔 (最小 1.4、実際 ")) for r in rows), rows)
        self.shot("short-look")

    def test_every_frame_has_short_rows(self):
        self.start()
        self.onto("M1", "M2")
        for fault in open_edits.troubles(self.ed):
            print("CAPTION", fault.rule, "|", trouble_look.caption(self.ed, fault), "|", fault.message, flush=True)
        self.assertTrue(dock.passing.marked)
        for number, (box, faults) in enumerate(dock.passing.marked):
            self.assertTrue(faults)
            self.click_line(box.to_dtype(self.ed.dbu))
            self.assertEqual(len(self.notes()), 1)
            rows = self.notes()[0].split("\n")
            self.assertTrue(0 < len(rows) <= 6 and all(r and "。" not in r and len(r) < 45 for r in rows), rows)
            self.assertEqual(len(set(rows)), len(rows))
            self.shot(f"heap-{number}")

    # The tabs

    def pixel(self, x, y):
        """Where this point in µm is on the canvas widget."""
        at, scale = self.view.viewport_trans() * pya.DPoint(x, y), self.view.viewport_width() / self.canvas.width
        return at.x / scale, self.canvas.height - at.y / scale

    def tab(self, box):
        """The middle of the tab on the right end of the upper line, in pixels of the canvas."""
        x, y = self.pixel(box.right, box.top)
        return x - 9, y - 4

    def at(self, x, y, click=True, double=False):
        """Real mouse events at a pixel."""
        left, none = qt.LeftButton, qt.NoButton
        events = [(pya.QEvent.MouseMove, none, none)]
        if click:
            events += [(pya.QEvent.MouseButtonPress, left, left), (pya.QEvent.MouseButtonRelease, left, none)]
        if double:
            events += [(pya.QEvent.MouseButtonDblClick, left, left), (pya.QEvent.MouseButtonRelease, left, none)]
        for kind, button, held in events:
            app.sendEvent(self.canvas, pya.QMouseEvent(kind, pya.QPointF(round(x), round(y)), button, held, qt.NoModifier))
            settle()

    def selected(self):
        return [str(o.shape) for o in self.view.each_object_selected()]

    WORDS = ["M1 間隔 (最小 1.4、実際 1)"]

    def test_a_click_on_the_tab_says_the_same_and_selects_nothing(self):
        x, y = self.too_close(above=True)
        gap, frames, revision = self.frame("M1.S1"), self.frames(), self.revision()
        self.mode("select")
        self.shot("tab-one")
        self.click_line(gap)
        words = self.notes()
        self.assertEqual(words, self.WORDS)
        self.mouse(x + 1, y + 1)
        chosen = self.selected()
        self.assertEqual((len(chosen), self.notes()), (1, []))
        # Also three pixels beside it, over the M2.
        a, b = self.tab(gap)
        for dx, dy in ((0, 0), (10, 0), (0, -6), (-10, -5)):
            self.mouse(x + 1, y + 1)
            self.assertFalse(self.notes())
            self.at(a + dx, b + dy)
            self.assertEqual((self.notes(), self.selected()), (words, chosen), (dx, dy))
            self.assertIsNone(overlap.picker.menu)
        self.shot("tab-clicked")
        self.assertEqual((self.frames(), self.revision()), (frames, revision))
        # Beyond that the M2 is selected as ever.
        self.at(a, b - 14)
        self.assertEqual(self.notes(), [])
        self.assertTrue(len(self.selected()) == 1 and self.selected() != chosen, self.selected())
        # A second click soon after the first arrives as a double click.
        chosen = self.selected()
        self.at(a, b, double=True)
        self.assertEqual((self.notes(), self.selected()), (words, chosen))

    def test_the_tab_works_in_move_and_takes_nothing_along(self):
        self.too_close(above=True)
        self.assertEqual(self.view.mode_name(), "move")  # As the edit left it.
        a, b = self.tab(self.frame("M1.S1"))
        frames, revision = self.frames(), self.revision()
        for mode in ("move", "partial"):
            self.mode(mode)
            self.view.clear_object_selection()
            self.at(a, b)
            self.assertEqual((self.notes(), self.selected()), (self.WORDS, []), mode)
            self.at(a + 90, b - 60, click=False)
            self.assertFalse(self.view.is_transacting())
            self.assertEqual((self.frames(), self.revision()), (frames, revision), mode)
            # Pressed on the tab and pulled away.
            for kind, x, button in ((pya.QEvent.MouseButtonPress, a, qt.LeftButton), (pya.QEvent.MouseMove, a + 80, qt.NoButton),
                                    (pya.QEvent.MouseButtonRelease, a + 80, qt.LeftButton)):
                held = qt.NoButton if kind == pya.QEvent.MouseButtonRelease else qt.LeftButton
                app.sendEvent(self.canvas, pya.QMouseEvent(kind, pya.QPointF(round(x), round(b)), button, held, qt.NoModifier))
                settle()
            self.assertEqual((self.frames(), self.revision(), self.selected()), (frames, revision, []), mode)
        # The same metal beside the tab is taken.
        self.mode("move")
        self.at(a + 90, b - 40)
        self.assertFalse(self.frames())

    def test_the_tab_follows_zoom_and_pan_and_keeps_its_size(self):
        self.too_close()
        gap, seen = self.frame("M1.S1"), []
        self.mode("select")
        for look in (lambda: None, self.view.zoom_out, self.view.zoom_out, lambda: self.view.pan_left(),
                     lambda: self.view.zoom_box(gap.enlarged(1, 1))):
            look()
            settle()
            self.key(qt.Key_Shift)  # No motion of the mouse is needed.
            self.assertFalse(self.notes())
            self.at(*self.tab(gap))
            self.assertEqual(self.notes(), self.WORDS)
            tab, = [w for w in dock.passing.tabs.widgets if w.isVisible()]
            seen.append((tab.width, tab.height))
            frame, = [f.widget for f in self.frames()]
            self.assertEqual((tab.x + tab.width, tab.y + tab.height), (frame.x + frame.width, frame.y + 1))
            self.at(5, 5)
        self.assertEqual(set(seen), {(18, 8)})
        # The upper line has left the canvas. The tab goes to a line that can be seen.
        self.view.zoom_box(pya.DBox(gap.left - 3, gap.bottom - 3, gap.right + 3, gap.center().y))
        settle()
        (x, y), = dock.passing.tabs.places
        self.assertTrue(0 <= x <= self.canvas.width - 18 and 0 <= y <= self.canvas.height - 8, (x, y))
        self.at(x + 9, y + 4)
        self.assertEqual(self.notes(), self.WORDS)

    def test_the_tab_goes_with_the_frame(self):
        x, y = self.too_close()
        a, b = self.tab(self.frame("M1.S1"))
        self.mode("select")
        self.at(a, b)
        self.assertEqual(self.notes(), self.WORDS)
        widgets = list(dock.passing.tabs.widgets)
        self.key(qt.Key_Escape)
        self.assertTrue(all(w._destroyed() for w in widgets))
        self.at(a, b)
        self.assertFalse(self.notes() or self.frames() or dock.passing.tabs)
        for symbol in ("cm_undo", "cm_redo"):
            self.command(symbol)
            dock.tick()
            self.at(a, b)
            self.assertFalse(self.notes() or dock.passing.tabs)
        self.assertTrue(self.act("move", x + 7, y + 2, -.5, 0)[0], dock.status.text)
        self.assertTrue(dock.passing.tabs)
        self.command("cm_undo")
        dock.tick()
        self.assertFalse(dock.passing.tabs)
        self.command("cm_redo")
        dock.tick()
        self.assertFalse(dock.passing.tabs)

    def test_drawing_takes_a_click_on_the_tab(self):
        self.too_close()
        a, b = self.tab(self.frame("M1.S1"))
        point = self.view.viewport_trans().inverted() * pya.DPoint(
            a * (scale := self.view.viewport_width() / self.canvas.width), (self.canvas.height - b) * scale)
        before = self.revision()
        self.assertTrue(self.draw_box("M2", point.x, point.y, 4, 5), dock.status.text)
        self.assertNotEqual(self.revision(), before)
        self.assertFalse(self.notes())

    def test_the_cursor_over_a_tab(self):
        self.too_close()
        a, b = self.tab(self.frame("M1.S1"))
        self.assertIsNone(app.overrideCursor())
        for leave in (lambda: self.at(a + 60, b, click=False), lambda: self.key(qt.Key_Escape)):
            self.at(a, b, click=False)
            self.assertEqual(app.overrideCursor().shape, qt.PointingHandCursor)
            leave()
            self.assertIsNone(app.overrideCursor())

    def test_each_of_twelve_frames_has_its_tab(self):
        self.start()
        edge = self.ed.top.bbox().to_dtype(self.ed.dbu)
        x, y = round(edge.right) + 8, round(edge.bottom)
        with self.ed.change("place"):
            metal = self.ed.top.shapes(self.ed.top.layout().layer(*LAYERS["M1"]))
            for k in range(12):
                for low in (0, 10):
                    metal.insert(pya.DBox(x + 8 * k, y + low, x + 8 * k + 4, y + low + 4))
        dock.refresh()
        self.view.zoom_box(pya.DBox(x - 6, y - 30, x + 98, y + 40))
        settle()
        # A real selection box around the upper row, then a real Move.
        self.mode("select")
        ends = [self.pixel(x - 3, y + 17), self.pixel(x + 95, y + 8)]
        for kind, (a, b), button, held in (
                (pya.QEvent.MouseMove, ends[0], qt.NoButton, qt.NoButton),
                (pya.QEvent.MouseButtonPress, ends[0], qt.LeftButton, qt.LeftButton),
                (pya.QEvent.MouseMove, ends[1], qt.NoButton, qt.LeftButton),
                (pya.QEvent.MouseButtonRelease, ends[1], qt.LeftButton, qt.NoButton)):
            app.sendEvent(self.canvas, pya.QMouseEvent(kind, pya.QPointF(round(a), round(b)), button, held, qt.NoModifier))
            settle()
        self.assertEqual(len(self.selected()), 12)
        self.mode("move")
        self.mouse(x + 2, y + 12)
        self.mouse(x + 2, y + 6.5, click=False)
        self.mouse(x + 2, y + 6.5)
        dock.tick()
        self.assertEqual(len(self.frames()), 12, dock.status.text)
        self.shot("tab-twelve")
        chosen = self.selected()
        for box, _ in list(dock.passing.marked):
            self.at(5, 5, click=False)
            self.at(*self.tab(box.to_dtype(self.ed.dbu)))
            self.assertEqual(self.notes(), ["M1 間隔 (最小 1.4、実際 0.5)"], str(box))
            self.assertEqual(self.selected(), chosen)
            dock.clear(dock.passing.notes)
        self.assertEqual(len(self.frames()), 12)

    def test_where_the_tabs_go(self):
        def on(*frames, size=(900, 800)):
            return trouble_look.tab_layout(frames, *size)
        # On the right end of the upper line, also of a frame narrower than the tab.
        self.assertEqual(on((100, 100, 60, 40)), [(142, 93)])
        self.assertEqual(on((100, 100, 12, 12)), [(94, 93)])
        # The canvas ends above, beside or on all sides of the frame.
        self.assertEqual(on((100, 3, 60, 40)), [(142, 42)])
        self.assertEqual(on((-1, 100, 12, 12)), [(0, 93)])
        self.assertEqual(on((870, 100, 32, 40)), [(882, 93)])
        self.assertEqual(on((0, 0, 900, 800)), [(882, 0)])
        self.assertEqual(on((-2, -2, 904, 804), None), [None, None])  # None of its lines is visible.
        # Many in a heap: none covers another, and each still touches its own frame.
        heap = [(100 + 7 * k, 100 + 5 * k, 60, 40) for k in range(12)] + [(100, 100, 60, 40)]
        found = on(*heap)
        for k, (x, y) in enumerate(found):
            left, top, width, height = heap[k]
            self.assertTrue(x < left + width and left < x + 18 and y < top + height and top < y + 8, (heap[k], x, y))
            self.assertTrue(all(abs(x - a) >= 18 or abs(y - b) >= 8 for a, b in found[:k]), found)
        # Without any room they overlap, and the one in front takes the click.
        tabs = trouble_look.Tabs.__new__(trouble_look.Tabs)
        tabs.places = on(*[(1, 1, 20, 12)] * 12, size=(22, 14))
        self.assertNotIn(None, tabs.places)
        x, y = tabs.places[-1]
        self.assertEqual(tabs.at(x + 9, y + 4), 11)

    def test_the_tab_is_filled_with_the_background(self):
        self.too_close(above=True)
        old = self.view.get_config("background-color")
        self.addCleanup(self.view.set_config, "background-color", old)
        for name, value in (("auto", old), ("light", "#ffffff"), ("dark", "#000000")):
            self.view.set_config("background-color", value)
            self.view.zoom_out()
            self.view.zoom_in()
            settle()
            self.shot("tab-" + name)
            picture = self.canvas.grab().toImage()
            ratio = picture.width() / self.canvas.width
            (x, y), = dock.passing.tabs.places
            # Between the line and the first dot, and an empty place of the canvas.
            tab, empty = (picture.pixelColor(pya.QPoint(round(a * ratio), round(b * ratio))).lightness()
                          for a, b in ((x + 2, y + 3), (self.canvas.width - 7, 7)))
            self.assertLess(abs(tab - empty), 128, (name, tab, empty))

    def test_other_red_marks_have_no_tab(self):
        self.too_close()
        self.assertEqual(len(dock.passing.tabs.widgets), len(self.frames()))
        self.key(qt.Key_Escape)
        mark = dimension.Tint(self.view, pya.DPolygon(self.ed.top.bbox().to_dtype(self.ed.dbu)), dimension.RED, frame=True)
        self.addCleanup(mark._destroy)
        self.assertIsNone(dock.passing.tabs)

    def test_where_a_frame_takes_a_click(self):
        def on(box, x, y, pixel=.5):
            return trouble_look.on_frame(pya.DBox(*box), pya.DPoint(x, y), pixel)
        self.assertTrue(on((0, 0, 100, 100), 1, 50))
        self.assertFalse(on((0, 0, 100, 100), 50, 50))  # Free for what a large frame surrounds.
        self.assertTrue(on((0, 0, 5, 100), 2, 50))
        self.assertFalse(on((0, 0, 100, 100), 104, 50))
        self.assertTrue(on((0, 0, 0, 0), 5, 0))  # Tint never draws one smaller than 12 pixels.
        self.assertFalse(on((0, 0, 0, 0), 7, 0))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TroubleLook)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Trouble look failed")
