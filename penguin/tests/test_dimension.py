# SPDX-License-Identifier: GPL-3.0-or-later
"""One violation is drawn as a dimension: two edges, an arrow and the place to reach.

Synthetic Qt gestures, offscreen. The selection and the drawing use the canvas.
"""
from pathlib import Path
import sys
import unittest

import pya
from penguin import dimension, editor, feedback, tech, ui, wording

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_partial_band as band
from test_partial_band import gui, hooks, panel

B = pya.Box


def um(*sides):
    return B(*(round(v * 1000) for v in sides))


PAD = ("A", "M1", um(-7, 2, 2, 7))


class Dimension(unittest.TestCase):
    mouse, mode, key = band.Band.mouse, band.Band.mode, band.Band.key
    open, state = band.Band.open, band.Band.state

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()

    def setUp(self):
        panel.details.checked = False

    def draw(self, contents, layer, *points, zoom=pya.DBox(-10, -8, 10, 8), mode="Enforce"):
        self.open(contents, mode=mode, zoom=zoom)
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[layer]:
            node.next()
        self.view.current_layer = node
        self.mode("box")
        self.mouse(*points[0])
        self.mouse(*points[1], click=False)

    def refuse(self, *point):
        """Nothing red before the click. The refused click then has one figure."""
        self.assertFalse(hooks.markers or panel.focus or panel.notice.text, panel.status.text)
        self.assertTrue(hooks.faults)
        self.mouse(*point)
        self.assertFalse(hooks.markers)

    def test_notice(self):
        """The dock is silent until a click is refused. The full text stays in the detailed display."""
        self.draw([PAD], "M1", (4, 3), (8, 6))
        self.assertEqual(panel.notice.text, "")
        self.assertIn("pending commit", panel.status.text)
        self.mouse(5, 6, click=False)  # Too narrow.
        self.refuse(5, 6)
        self.assertRegex(panel.notice.text, r"^M1 width .*≥ 1\.8$")
        line = panel.bottom.message
        self.assertTrue(line.isVisible() and "8b271e" in line.styleSheet)
        self.assertEqual(line.full, " ".join(panel.notice.text.split()))
        panel.details.checked = True
        self.assertEqual(line.full, " ".join(panel.status.text.split()))
        self.assertNotEqual(line.full, " ".join(panel.notice.text.split()))
        panel.details.checked = False
        self.assertEqual(line.full, " ".join(panel.notice.text.split()))
        self.key(pya.Qt.Key_Escape)
        self.assertEqual(panel.notice.text, "")

    def test_notify_warns_before_the_click(self):
        """The one mode that lets rules pass in a drawing still tells of them."""
        self.draw([PAD], "M1", (-3, -6), (0, 1.2), mode="Notify")
        figure, = hooks.markers
        self.assertEqual(self.texts(figure), ["0.8", "≥ 1.4"])
        self.assertEqual(panel.notice.text, "M1 space = 0.8  ≥ 1.4")

    def test_refusal_ends_with_the_tool(self):
        """The arrows of a refused click leave with the next motion, Esc, another tool or in time."""
        self.open([PAD, ("B", "M1", um(-7, -7, 2, -2))], zoom=pya.DBox(-10, -8, 10, 8))
        before = self.state()

        def tool():
            self.mode("path")
            panel.tick()

        for end in (lambda: self.mouse(5, 5, click=False), tool, panel.passing.end_refusal):
            self.view.cancel()
            self.mode("partial")
            self.mouse(-3, 2)
            self.mouse(-3, -1, click=False)
            self.assertFalse(panel.focus or hooks.markers or panel.notice.text)
            self.mouse(-3, -1)
            self.assertEqual(len(panel.focus), 1)
            self.assertEqual(panel.notice.text, "M1 space = 1  ≥ 1.4")
            # The hand is never quite still.
            dot = self.view.viewport_width() / self.canvas.width / self.view.viewport_trans().mag
            self.mouse(-3 + 2 * dot, -1, click=False)
            panel.tick()
            self.assertEqual((len(panel.focus), panel.notice.text), (1, "M1 space = 1  ≥ 1.4"))
            end()
            self.assertFalse(panel.focus)
            self.assertEqual(panel.notice.text, "")
            self.assertEqual(self.state(), before)
        self.assertTrue(0 < panel.passing.timer.interval <= 5000)

    def test_notice_words(self):
        for language, text in (("ja", "M1 間隔 = 1.1  ≥ 1.4"), ("en", "M1 space = 1.1  ≥ 1.4")):
            wording.language = language
            self.addCleanup(setattr, wording, "language", None)
            fault = tech.Violation("M1.S1", "M1.S1 space", "M1", B(), kind="space", limit=("≥", 1.4, 1.1))
            self.assertEqual(feedback.short(fault), text)
        self.assertEqual(feedback.short(fault._replace(limit=("≥", 1.4, None))), "M1 space  ≥ 1.4")
        short = tech.Violation("SHORT", "Short A, B", "M1", B(), ("A", "B"))
        self.assertEqual(feedback.short(short), "Short A × B")
        self.assertIsNone(feedback.short(None))

    def figure(self):
        self.assertEqual(len(panel.focus), 1, panel.status.text)
        self.assertIsInstance(panel.focus[0], dimension.Figure)
        return panel.focus[0]

    def texts(self, figure):
        return [p.text for p in figure.parts if isinstance(p, pya.QLabel)]

    def check(self, now, limit):
        figure = self.figure()
        self.assertEqual(self.texts(figure), [now, limit])
        self.assertEqual(sum(getattr(p, "line_style", 0) == dimension.DASHED for p in figure.parts), 1)
        return figure

    def test_spacing(self):
        self.draw([PAD], "M1", (-3, -6), (0, 1.2))
        self.refuse(0, 1.2)
        figure = self.check("0.8", "≥ 1.4")
        # The pad stays. The goal is 1.4 µm below of it.
        stays, moves, *_ = figure.gauge
        self.assertEqual((stays.p1.y, moves.p1.y), (2, 1.2))
        # Nothing else than the violation while the details are off.
        self.assertFalse(panel.details.checked)
        self.assertFalse(hooks.ghosts or hooks.guides or hooks.area.marks or hooks.guides_net.marks)

    def test_width(self):
        self.draw([], "M1", (-6, 0), (6, 1))
        self.refuse(6, 1)
        self.check("1", "≥ 1.8")

    def test_enclosure(self):
        self.draw([PAD], "V1", (.2, 4), (1.6, 5.4))
        self.refuse(1.6, 5.4)
        figure = self.check("0.4", "≥ 1")
        self.assertEqual((figure.gauge[0].p1.x, figure.gauge[1].p1.x), (1.6, 2))

    def test_exact_cut(self):
        metal = [("A", k, um(-7, -6, 7, 6)) for k in ("M1", "M2")]
        self.draw(metal, "V1", (-1, -1), (0, .4))
        self.refuse(0, .4)
        self.check("1", "= 1.4")
        self.view.cancel()
        self.mouse(-1, -1)
        self.mouse(2, .4, click=False)
        self.refuse(2, .4)
        self.check("3", "= 1.4")

    def test_maximum(self):
        self.draw([], "M1", (-30, -28), (30, 27), zoom=pya.DBox(-45, -36, 45, 36))
        self.refuse(30, 27)
        self.check("55", "≤ 45")

    def test_short(self):
        self.draw([PAD, ("B", "M1", um(-7, -6, 2, -2))], "M1", (-3, -3), (0, 3))
        self.refuse(0, 3)
        self.assertEqual(self.texts(self.figure()), ["A × B"])

    def test_refusal_stays_in_its_layout(self):
        self.draw([PAD, ("B", "M1", um(-7, -6, 2, -2))], "M1", (-3, -3), (0, 3))
        self.refuse(0, 3)
        self.assertTrue(panel.notice.text and panel.focus)
        self.open([PAD])
        panel.tick()
        self.assertFalse(panel.notice.text or panel.focus or panel.passing.refused)

    def test_places(self):
        """Overlapping frames become one, unless that would be mostly empty. Others stay."""
        box = pya.Box

        def check(boxes, joined):
            self.assertEqual(sorted(map(str, dimension.places(boxes))), sorted(map(str, joined)))

        check([box(0, 0, 10, 10), box(5, 0, 20, 12), box(22, 0, 30, 20), box(100, 0, 110, 10)],
              [box(0, 0, 20, 12), box(22, 0, 30, 20), box(100, 0, 110, 10)])
        check([box(2, 2, 4, 4), box(0, 0, 10, 10)], [box(0, 0, 10, 10)])
        corner = [box(0, 0, 100, 4), box(0, 0, 4, 100)]
        check(corner, corner)
        check([box(0, 0, 0, 0)], [box(0, 0, 0, 0)])
        check([], [])

    def test_legal(self):
        self.draw([PAD], "M1", (-3, -6), (0, .6))
        self.assertFalse(hooks.markers, panel.status.text)

    def test_small_place_has_no_text(self):
        self.draw([PAD], "M1", (-3, -6), (0, 1.2), zoom=pya.DBox(-200, -160, 200, 160))
        self.refuse(0, 1.2)
        self.assertFalse(self.texts(self.figure()))
        self.assertTrue(self.figure().parts)

    def test_labels_follow_the_view_and_leave(self):
        self.open([PAD])
        before, items = self.state(), []
        fault, = self.ed.base.check("B", {"M1": pya.Region(um(-3, -6, 0, 1.2))})
        feedback.fault(self.ed, items, fault, ui.RED)
        figure, = items

        def labels():
            return [p for p in figure.parts if isinstance(p, pya.QLabel)]

        # Out, in and panned. The value stays beside the middle of the gap.
        for box in (pya.DBox(-10, -8, 10, 8), pya.DBox(-6, -4, 4, 4), pya.DBox(-4, 0, 6, 8)):
            self.view.zoom_box(box)
            gui.settle()
            self.assertEqual([p.text for p in labels()], ["0.8", "≥ 1.4"])
            spot = self.view.viewport_trans() * pya.DPoint(-1.5, 1.6)
            ratio = self.view.viewport_width() / self.canvas.width
            self.assertAlmostEqual(labels()[0].x, spot.x / ratio + 10, delta=2)
            self.assertAlmostEqual(labels()[0].y + labels()[0].height / 2, self.canvas.height - spot.y / ratio, delta=3)
        shown = labels()
        panel.clear(items)
        self.assertTrue(figure._destroyed() and all(p._destroyed() for p in shown))
        self.view.zoom_box(pya.DBox(-10, -8, 10, 8))
        self.assertFalse(figure.parts)
        self.assertEqual(self.state(), before)

    def test_cancel_removes_the_violation(self):
        self.draw([PAD], "M1", (-3, -6), (0, 1.2))
        self.refuse(0, 1.2)
        figure = self.figure()
        self.key(pya.Qt.Key_Escape)
        self.assertTrue(figure._destroyed())
        self.assertFalse(figure.parts or hooks.markers)

    def test_no_search_without_a_canvas(self):
        """A hidden window or one without a layout has no visible canvas. Nothing is searched at every tick."""
        window, listed = pya.MainWindow.instance(), []
        application = pya.QApplication.instance()

        class Counting:
            def allWidgets(self):
                listed.append(1)
                return application.allWidgets()

        class Qt:
            MainWindow = pya.MainWindow
            QApplication = type("Q", (), {"instance": staticmethod(Counting)})

        self.addCleanup(setattr, dimension, "pya", dimension.pya)
        self.assertIsNone(window.current_view())
        dimension.pya = Qt
        self.assertIsNone(dimension.visible_canvas())
        self.assertFalse(listed)
        dimension.pya = pya
        self.open({}, mode="Enforce")
        shown = dimension.visible_canvas()
        self.assertTrue(shown is not None and shown.isVisible())
        self.addCleanup(window.show)
        dimension.pya = Qt
        window.hide()
        self.assertIsNone(dimension.visible_canvas())
        self.assertIsNone(dimension.canvas(self.view))
        self.assertFalse(listed)
        window.show()
        gui.settle()
        self.assertTrue(dimension.visible_canvas().isVisible())


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Dimension))
    if not result.wasSuccessful():
        raise RuntimeError("Dimension display failed")
