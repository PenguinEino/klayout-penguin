# SPDX-License-Identifier: GPL-3.0-or-later
"""The legal range of a native Partial edge agrees with the final click.

Synthetic Qt gestures, offscreen. Every end of the band, and the position one
grid step beyond it, is clicked in a new gesture with Smart snap off.
"""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

import pya
from penguin import dimension, editor, move_window, partial_band, stock_preview, ui, wording

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import test_stock_gui as gui
import test_shared_landmarks as shared

# These checks read the aids that are off by default.
ui.panel.details.checked = True

if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="band-", dir=os.environ["PENGUIN_RESULTS"]))

window, panel, hooks = gui.window, ui.panel, stock_preview.hooks
B, P, R = pya.Box, pya.Point, pya.Region


def finish(test, seconds=20):
    until = time.monotonic() + seconds
    while hooks.band.busy:
        test.assertLess(time.monotonic(), until, "The range search did not finish")
        gui.app.processEvents()
    gui.settle()
    run = hooks.band.shown
    if run:
        gui.record(low=run.low.shift, high=run.high.shift, probes=len(run.known),
                   faults=[str(e.fault and e.fault.message) for e in (run.low, run.high)],
                   status=panel.status.text)
    return run


class Band(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        gui.StockGui.setUpClass()

    def state(self):
        return sorted((i, str(s)) for i in self.top.layout().layer_indexes()
                      for s in self.top.shapes(i).each())

    def open(self, contents, mode="Enforce", extra=(), zoom=pya.DBox(-20, -16, 20, 16)):
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        self.top = cv.layout().create_cell("BAND")
        cv.cell = self.top
        for net, layer, shape in contents:
            editor.put(self.top, net, {layer: R(shape)})
        for layer, shape in extra:
            self.top.shapes(cv.layout().layer(*editor.LAYERS[layer])).insert(shape)
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(zoom)
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = False
        panel.mode.currentText = mode
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.original = self.state()

    def grab(self, picks, by=(0, 0.1)):
        self.picks = picks
        self.view.cancel()
        self.mode("partial")
        for x, y in picks[:-1] if len(picks) > 1 else ():
            self.mouse(x, y, mods=gui.qt.ShiftModifier)
        if len(picks) > 1:
            self.mouse(*picks[-1], mods=gui.qt.ShiftModifier)
        self.start = picks[0]
        self.mouse(*self.start)
        self.mouse(self.start[0] + by[0], self.start[1] + by[1], click=False)
        self.assertEqual(self.state(), self.original)

    def agrees(self, run, axis=1, ends=(0, 1)):
        """Click at both ends and one grid step beyond them."""
        for i in ends:
            end, sign = ((run.low, -1), (run.high, 1))[i]
            self.assertIsNotNone(end.fault)
            for extra, legal in ((0, True), (100, False)):
                shift = end.shift + sign * extra
                if not shift:
                    continue
                with self.subTest(shift=shift, legal=legal):
                    by = (0, shift / 1000) if axis else (shift / 1000, 0)
                    self.grab(self.picks, by)
                    self.mouse(self.start[0] + by[0], self.start[1] + by[1])
                    self.assertEqual(self.ed.guard.vetoed, not legal, (self.ed.rejected, panel.status.text))
                    self.assertEqual(self.state() != self.original, legal)
                    self.view.cancel()
                    if legal:
                        window.cm_undo()
                        gui.settle()
                    self.assertEqual(self.state(), self.original)

    def test_metal(self):
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000)), ("B", "M1", B(-4000, -12000, 4000, -6000))])
        self.grab([(0, 4)])
        run = finish(self)
        # M1.S1 below, M1.W1 of the wire itself above.
        self.assertEqual(run.low.shift, -8600)
        self.assertEqual((run.low.fault.rule, run.high.fault.rule), ("M1.S1", "M1.W1"))
        self.assertTrue(hooks.band.marks)
        self.assertIn("Movable range Δy ≥ -8.6 µm (M1.S1 · space ≥ 1.4 µm)"
                      " · Δy ≤ +5.2 µm (M1.W1 · width ≥ 1.8 µm)", panel.status.text)
        self.assertEqual(self.state(), self.original)
        self.agrees(run)

    def starts(self, reading, isolate=None):
        """Grab an edge in a layout whose extraction takes so long. Does the search run while the pointer may move?"""
        verdict, found = partial_band._Gesture.verdict, []

        def judged(gesture, shift):
            found.append(shift)
            return verdict(gesture, shift)
        partial_band._Gesture.verdict = judged
        self.addCleanup(setattr, partial_band._Gesture, "verdict", verdict)
        self.addCleanup(setattr, partial_band, "_REST", partial_band._REST)
        partial_band._REST = 2000  # Longer than all waits of the gesture below.
        if isolate:
            self.addCleanup(setattr, move_window, "isolate", move_window.isolate)
            move_window.isolate = isolate
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000)), ("B", "M1", B(-4000, -12000, 4000, -6000))])
        read = self.ed.read

        def timed(*args, **kwargs):
            state = read(*args, **kwargs)
            self.ed.reading = reading
            return state
        self.ed.read, self.ed.reading = timed, reading
        self.grab([(0, 4)])
        until = time.monotonic() + .1
        while time.monotonic() < until:
            gui.app.processEvents()
        moving = bool(found)
        run = finish(self)
        self.assertEqual((run.low.shift, run.low.fault.rule), (-8600, "M1.S1"))
        self.assertEqual((run.high.shift, run.high.fault.rule), (5200, "M1.W1"))
        return moving

    def test_a_small_layout_is_searched_at_once(self):
        self.assertTrue(self.starts(0))

    def test_an_isolated_shape_of_a_large_layout_is_searched_at_once(self):
        self.assertTrue(self.starts(1))

    def test_a_large_layout_is_searched_at_rest(self):
        """A replay of the whole layout can take many frames. No motion waits for one."""
        self.assertFalse(self.starts(1, lambda *_: None))

    def test_quiet_band(self):
        """Without the detailed display the range is one faint area, and fainter beside a violation."""
        panel.details.checked = False
        self.addCleanup(setattr, panel.details, "checked", True)
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000)), ("B", "M1", B(-4000, -12000, 4000, -6000))])
        self.grab([(0, 4)])
        self.assertIsNotNone(finish(self))
        self.assertEqual([type(m) for m in hooks.band.marks], [dimension.Tint])
        tint = hooks.band.marks[0]
        self.assertEqual(tint.polygon.bbox(), pya.DBox(-4, -4.6, 4, 9.2))
        self.assertFalse(tint.faint)
        self.assertEqual(panel.notice.text, "")
        self.mouse(0, -5.5, click=False)
        self.assertTrue(tint.faint)
        self.assertEqual(panel.notice.text, "")  # The edit passes. The new violation is framed after it.
        self.assertIn("M1.S1", panel.status.text)
        self.mouse(0, 0, click=False)
        self.assertFalse(tint.faint)
        self.assertEqual(panel.notice.text, "")
        self.key(gui.qt.Key_Escape)
        self.assertFalse(hooks.band.marks)
        self.assertTrue(tint._destroyed())

    def test_two_edges(self):
        self.open([("A", "M1", B(-9000, 4000, -4000, 11000)), ("C", "M2", B(4000, 4000, 9000, 9000)),
                   ("B", "M1", B(-9000, -12000, -4000, -6000)), ("B", "M2", B(4000, -9000, 9000, -3000))])
        self.grab([(-6, 4), (6, 4)])
        run = finish(self)
        # Each side is limited by the tighter of the two shapes.
        self.assertEqual((run.low.fault.layer, run.high.fault.layer), ("M2", "M2"))
        self.agrees(run)

    def test_enclosure(self):
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000)), ("A", "M2", B(-2000, 3000, 2000, 8400))],
                  extra=[("V1", B(-700, 6000, 700, 7400))])
        self.grab([(-3, 4)])
        run = finish(self)
        self.assertEqual((run.high.shift, run.high.fault.rule), (1000, "V1.M1"))
        self.agrees(run, ends=(1,))
        self.assertIsNone(run.low.fault)

    def test_device_layer(self):
        self.open([("A", "M1", B(10000, -3000, 14500, 0))],
                  extra=[("WN", B(-6000, 4000, 6000, 16000)), ("WN", B(-6000, -24000, 6000, -14000))],
                  zoom=pya.DBox(-20, -26, 20, 18))
        self.grab([(0, 4)])
        run = finish(self)
        self.assertEqual((run.low.shift, run.low.fault.rule), (-6000, "WN.S7"))
        self.agrees(run)

    def test_notch(self):
        """Another range of the same net begins behind a forbidden gap."""
        self.open([("A", "M1", B(-4000, 4000, 4000, 10000)), ("A", "M1", B(-4000, -6000, 4000, 0)),
                   ("A", "M1", B(3900, -6000, 7000, 10000))])
        self.grab([(-2, 4)])
        run = finish(self)
        self.assertEqual(run.low.shift, -2600)
        self.agrees(run, ends=(0,))
        self.grab(self.picks, (0, -4.5))
        other = finish(self)
        self.assertEqual((len(hooks.band.runs), other.high.shift), (2, -4000))
        self.agrees(other, ends=(1,))

    def test_polygon_hole(self):
        ring = pya.Polygon(B(-9000, -12000, 9000, 8000))
        ring.insert_hole(B(-5000, -9000, 5000, 4000))
        self.open([("A", "M1", ring), ("B", "M1", B(-2000, -5000, 2000, -1000))])
        self.grab([(0, 4)], (0, -0.1))
        run = finish(self)
        self.assertEqual((run.low.shift, run.low.fault.rule), (-3600, "M1.S1"))
        self.agrees(run)

    def test_notify(self):
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000)), ("B", "M1", B(-4000, -12000, 4000, -6000))],
                  mode="Notify")
        self.grab([(0, 4)])
        run = finish(self)
        # Only a short stops the click here, so the band reaches the peer.
        self.assertEqual((run.low.shift, run.low.fault.rule), (-9900, "SHORT"))
        self.agrees(run, ends=(0,))

    def test_no_room(self):
        width = editor.PROCESS.rules["M1"].width if hasattr(editor.PROCESS, "rules") else 1800
        self.open([("A", "M1", B(-4000, 4000, 4000, 4000 + width)),
                   ("B", "M1", B(-4000, -5000, 4000, 2600))])
        self.grab([(0, 4)], (0, -0.1))
        run = finish(self)
        self.assertEqual((run.low.shift, run.high.shift), (0, 0))
        for text in ("This edge cannot move", "M1.S1", "M1.W1"):
            self.assertIn(text, panel.status.text)
        self.agrees(run)
        wording.language = "ja_JP"
        self.grab(self.picks, (0, -0.1))
        finish(self)
        self.assertIn("この辺は動かせません · M1.S1 · 間隔 1.4 µm 以上", panel.status.text)

    def test_lifetime(self):
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000)), ("B", "M1", B(-4000, -12000, 4000, -6000))])
        self.grab([(0, 4)])
        self.assertTrue(hooks.band.busy)
        # A click never waits for the search, and nothing stays behind.
        self.mouse(0, 3)
        self.assertFalse(self.ed.guard.vetoed)
        self.assertFalse(hooks.band.busy or hooks.band.marks)
        window.cm_undo()
        gui.settle()
        self.grab([(0, 4)])
        finish(self)
        self.key(gui.qt.Key_Escape)
        self.assertFalse(hooks.band.marks)
        self.assertEqual(self.state(), self.original)
        self.grab([(0, 4)])
        self.assertTrue(finish(self))
        panel.mode.currentText = "Notify"
        self.assertFalse(hooks.band.marks or hooks.band.runs)

    def interrupted(self):
        """Undo, take the edge again, and stop within the search."""
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000)), ("B", "M1", B(-4000, -12000, 4000, -6000))])
        panel.timer.stop()
        self.addCleanup(panel.timer.start, 160)
        self.grab([(0, 4)], (0, -1))
        self.mouse(0, 3)
        self.assertFalse(self.ed.guard.vetoed)
        self.view.cancel()
        window.cm_undo()
        gui.settle()
        self.grab([(0, 4)])
        until = time.monotonic() + 20
        while len(hooks.band.search.known) < 3:
            self.assertLess(time.monotonic(), until)
            gui.app.processEvents()
        self.assertTrue(hooks.band.busy and self.ed.dirty)

    def test_dock_refresh(self):
        """The dock extracts again while the pointer rests on the edge."""
        self.interrupted()
        old, base = hooks.band.search, self.ed.base
        # The drag has already read the undone layout, so the dock would keep
        # that extraction. Another check of the same edit can replace it.
        self.assertFalse(self.ed.stale)
        self.ed._display_candidate = None
        panel.tick()
        self.assertIsNot(self.ed.base, base)
        run = finish(self)
        self.assertIsNot(run, old)
        self.assertEqual((run.low.shift, run.high.shift), (-8600, 5200))
        self.assertIn("Movable range", panel.status.text)
        self.agrees(run)

    def test_dock_keeps_the_extraction(self):
        self.interrupted()
        base = self.ed.base
        panel.tick()
        self.assertIs(self.ed.base, base)
        self.assertFalse(self.ed.dirty)
        run = finish(self)
        self.assertEqual((run.low.shift, run.high.shift), (-8600, 5200))
        self.agrees(run)

    def test_stale_search(self):
        """Any other change still discards the search."""
        self.interrupted()
        self.ed.mode = "Notify"
        finish(self)
        self.assertFalse(hooks.band.shown or hooks.band.runs or hooks.band.marks)

    def test_system_language(self):
        """No override: the text follows this computer and never fails."""
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000))])
        wording.language = None
        self.grab([(0, 4)])
        self.assertTrue(finish(self))
        japanese = pya.QLocale.system().name().startswith("ja")
        self.assertIn("動かせる範囲 Δy" if japanese else "Movable range Δy", panel.status.text)

    def test_corner(self):
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000))])
        self.grab([(-4, 4)], (-1, -1))
        gui.settle()
        self.assertIsNone(hooks.band.shown)

    def test_picture(self):
        """Not a verdict: keeps an image for a human to look at."""
        self.open([("A", "M1", B(-4000, 4000, 4000, 11000)), ("B", "M1", B(-4000, -12000, 4000, -6000))])
        wording.language = "ja_JP"
        self.view.add_missing_layers()
        self.grab([(0, 4)], (0, -1))
        finish(self)
        if os.environ.get("PENGUIN_RESULTS"):
            self.view.get_pixels_with_options(1000, 700).write_png(str(gui.results / "band.png"))


class SharedBand(shared.SharedLandmarks):
    """One range common to a rotated and a mirrored placement."""

    def test_common(self):
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        self.fixture(x1=101000, x2=99000)
        panel.snap.checked = False
        self.assertEqual(self.pick(0.1), self.pick(0.1))
        run = finish(self)
        self.assertEqual((run.high.shift, run.high.fault.rule), (6600, "M1.S1"))
        for shift, legal in ((run.high.shift, True), (run.high.shift + 100, False),
                             (run.low.shift, True), (run.low.shift - 100, False)):
            with self.subTest(shift=shift):
                self.pick(shift / 1000)
                self.mouse(91 + shift / 1000, 100)
                self.assertEqual(self.ed.guard.vetoed or self.parent.guard.vetoed, not legal,
                                 panel.status.text)
                self.view.cancel()
                if legal:
                    gui.window.cm_undo()
                    gui.settle()
                self.assertEqual(self.state(), self.original)

    def pick(self, by):
        self.view.cancel()
        self.mode("partial")
        self.mouse(91, 100)
        self.mouse(91 + by, 100, click=False)


if __name__ == "__main__":
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(Band),
                                SharedBand("test_common")])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Partial band failed")
