# SPDX-License-Identifier: GPL-3.0-or-later
"""#158 Directional first-leg trials before a stock Path starts.

Synthetic TR-1um M1 fixtures are written before the guard attaches. The
pointer only hovers through Qt events on the offscreen canvas, so every
case also proves that a trial leaves the database and history unchanged.
"""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

import pya
from penguin import editor, path_trials, stock_preview, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui

# These checks read the aids that are off by default.
ui.panel.details.checked = True

if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="path-trials-", dir=os.environ["PENGUIN_RESULTS"]))

window, panel, hooks = gui.window, ui.panel, stock_preview.hooks
P, B, R = pya.Point, pya.Box, pya.Region
CLOCK = path_trials.perf_counter
NAMES = ("+X", "−X", "+Y", "−Y")

# The pointer is on A's top edge. B is 4 µm right of A, C is 1.4 µm above.
A = B(-10000, -3000, 0, 3000)
NEIGHBOR = B(4000, -3000, 7000, 3000)
ABOVE = B(-2500, 4400, 500, 6400)
START = P(-1000, 3000)


class PathTrials(unittest.TestCase):
    mouse = gui.StockGui.mouse

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        gui.StockGui.setUpClass()

    def setUp(self):
        self.marks = []
        original = panel.mark

        def mark(items, shape, color, width=2, fill=False):
            original(items, shape, color, width, fill)
            self.marks.append((items, items[-1], shape.dup(), color))

        # A busy machine can stop the process past the 15 ms budget before the
        # first check. Results are judged with a still clock; test_hover_budget
        # and test_hover_budget_boundary move it.
        self.clock(lambda: 0.0)

        panel.mark = mark
        self.addCleanup(delattr, panel, "mark")
        self.addCleanup(setattr, panel.snap, "checked", True)
        self.addCleanup(setattr, panel.mode, "currentText", "Enforce")

    def clock(self, now):
        original = path_trials.perf_counter
        path_trials.perf_counter = now
        self.addCleanup(setattr, path_trials, "perf_counter", original)

    def start(self, above="C", width="2", ext="flush", extra=()):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        self.top = ly.create_cell("TRIALS")
        cv.cell = self.top
        self.shapes = self.top.shapes(ly.layer(*editor.LAYERS["M1"]))
        editor.put(self.top, "A", {"M1": R(A)})
        editor.put(self.top, "B", {"M1": R(NEIGHBOR)})
        editor.put(self.top, above, {"M1": R(ABOVE)})
        for box in extra:
            editor.put(self.top, "D", {"M1": R(box)})
        issues = editor.snapshot(self.top, None).report(True)
        self.assertEqual([i for i in issues if i.rule != "OPEN"], [], "fixture must start legal")
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-12, -8, 12, 10))
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS["M1"]:
                self.view.current_layer = layer
                break
            layer.next()
        for key, value in (("edit-grid", "0.1"), ("edit-snap-to-objects", "false"),
                           ("edit-path-width", width), ("combine-mode", "add"),
                           ("edit-path-ext-type", ext), ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        panel.protected.checked = True
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.view.switch_mode("path")
        gui.settle()
        self.revision = verify.revision(self.top)

    def hover(self, p=START):
        del self.marks[:]
        self.mouse(p.x / 1000, p.y / 1000, click=False)
        # A trial never writes the database or opens a transaction.
        self.assertEqual(verify.revision(self.top), self.revision)
        self.assertFalse(self.view.is_transacting())
        self.assertIsNone(hooks.ed)
        status = panel.status.text
        gui.record(case=self._testMethodName, status=status)
        return status

    def legs(self):
        """Directional segments drawn in the guide list, keyed by direction."""
        live = [(shape, color) for items, marker, shape, color in self.marks
                if items is hooks.guides and not marker._destroyed() and isinstance(shape, pya.Edge)]
        out = {}
        for edge, color in live:
            d = edge.d()
            name = ("+X" if d.x > 0 else "−X") if d.x else ("+Y" if d.y > 0 else "−Y")
            out[name] = edge, color
        return out

    def label(self, status, name):
        trial = status[status.index("Trial"):]
        part = trial.split(name + " ", 1)[1]
        return part.split("  ", 1)[0]

    def test_directions_enforce(self):
        self.start()
        status = self.hover()
        self.assertIn("Trial 4 µm (local)", status)
        self.assertTrue(status.endswith("45° ?"), status)
        legs = self.legs()
        self.assertEqual(set(legs), set(NAMES), status)
        # Each segment starts at the width outline and is 2 x width long.
        self.assertEqual(legs["+X"][0], pya.Edge(P(0, 3000), P(3000, 3000)))
        self.assertEqual(legs["−Y"][0], pya.Edge(P(-1000, 2000), P(-1000, -1000)))
        # −X passes 0.4 µm below C (M1.S1). +X also turns A's corner.
        self.assertEqual(self.label(status, "−X"), "M1.S1")
        self.assertTrue(self.label(status, "+X").startswith("M1."), status)
        self.assertEqual(self.label(status, "+Y"), "SHORT A/C")
        self.assertEqual(self.label(status, "−Y"), "·")
        self.assertEqual(legs["−X"][1], ui.RED)
        self.assertEqual(legs["+X"][1], ui.RED)
        self.assertEqual(legs["+Y"][1], ui.RED)
        self.assertEqual(legs["−Y"][1], ui.BLUE)
        # A blocked direction never forbids the whole start.
        self.assertTrue(any(items is hooks.guides and isinstance(shape, B)
                            for items, _, shape, _ in self.marks))

    def test_same_net_neighbor(self):
        # The same overlap is a legal joint when C belongs to A.
        self.start(above="A")
        status = self.hover()
        self.assertEqual(self.label(status, "+Y"), "·")
        self.assertEqual(self.legs()["+Y"][1], ui.BLUE)
        self.assertEqual(self.label(status, "−X"), "M1.S1")

    def test_isolated_position(self):
        self.start()
        # Every leg stays 2 µm or more from A, B and C.
        status = self.hover(P(-11000, 9000))
        legs = self.legs()
        self.assertEqual(set(legs), set(NAMES), status)
        # Metal without a net may stay unconnected. Only its dimensions count.
        for name in NAMES:
            self.assertEqual(self.label(status, name), "·", status)
            self.assertEqual(legs[name][1], ui.BLUE)

    def test_notify_and_post_edit(self):
        self.start()
        panel.mode.currentText = "Notify"
        gui.settle()
        status = self.hover()
        legs = self.legs()
        # Notify allows the local DRC error. A short is still blocked.
        self.assertEqual((self.label(status, "−X"), legs["−X"][1]), ("M1.S1", ui.GOLD))
        self.assertEqual((self.label(status, "+Y"), legs["+Y"][1]), ("SHORT A/C", ui.RED))
        panel.mode.currentText = "Post Edit"
        gui.settle()
        status = self.hover()
        legs = self.legs()
        self.assertIn("(contacts only)", status)
        self.assertEqual((self.label(status, "−X"), legs["−X"][1]), ("·", ui.BLUE))
        self.assertEqual((self.label(status, "+Y"), legs["+Y"][1]), ("SHORT A/C", ui.RED))

    def test_minimum_width_correction(self):
        # Nobody has entered 0.23 µm. The setting itself becomes the 1.8 µm minimum.
        gui.no_width_yet()
        self.start(width="0.23")
        status = self.hover()
        self.assertIn("Width 1.8 µm", status)
        self.assertEqual(float(self.view.get_config("edit-path-width")), 1.8)
        self.assertIn("Trial 3.6 µm", status)
        self.assertEqual(self.label(status, "−Y"), "·")
        # The right side of this wire is 0.1 µm away from the right side of A, so they line up.
        self.assertEqual(self.legs()["+X"][0].p1, P(0, 3000))
        # The same without Smart snap: the sample has the width that is drawn, at the pointer.
        panel.snap.checked = False
        gui.settle()
        status = self.hover()
        self.assertIn("Trial 3.6 µm", status)
        self.assertIn("Width 1.8 µm", status)
        self.assertEqual(self.legs()["+X"][0].p1, P(-100, 3000))

    def test_square_and_untested_ends(self):
        self.start(ext="square")
        status = self.hover()
        # The 1 µm square end reaches B at x=4. The begin extension of −Y
        # rises to y=4, 0.4 µm below C. Both ends are part of the sample.
        self.assertEqual(self.label(status, "+X"), "SHORT A/B")
        self.assertEqual(self.label(status, "−Y"), "M1.S1")
        # A negative variable extension is not sampled, never called legal.
        self.view.set_config("edit-path-ext-type", "variable")
        self.view.set_config("edit-path-ext-var-begin", "-1")
        self.view.set_config("edit-path-ext-var-end", "0")
        gui.settle()
        status = self.hover()
        self.assertIn("Trial ? · width or ends untested", status)
        self.assertFalse(self.legs())

    def test_non_routing_layer(self):
        self.start()
        self.hover()
        for layer in ("WN", "AP", "AN", "V1", "CO", "PO"):
            guides = []
            text = path_trials.paint(panel, guides, self.ed, layer, START, 2.0, stock_preview._check)
            self.assertEqual(text, f"Trial ? · {layer} checked at commit")
            self.assertFalse(guides)

    def test_unused_layer(self):
        # On display, but the layout has no such layer until the first shape.
        self.start()
        self.view.add_missing_layers()
        for name in ("GC", "M2"):
            source = editor.LAYERS[name]
            self.assertIsNone(self.top.layout().find_layer(*source))
            node = pya.LayerProperties()
            node.source_layer, node.source_datatype = source
            at = self.view.begin_layers()
            self.view.insert_layer(at, node)
            self.view.current_layer = self.view.begin_layers()
            gui.settle()
            self.view.switch_mode("path")
            gui.settle()
            status = self.hover(P(-11000, 9000))
            self.assertIn("Path · " + name, status)
            self.assertNotIn("unavailable", status)
            # The dock timer must not mistake the missing index for a switch.
            panel.tracking.check()
            self.assertEqual(panel.status.text, status)
            self.assertIsNotNone(panel.tracking.context)
        # A real switch between two unused layers still clears the guides.
        node = pya.LayerProperties()
        node.source_layer, node.source_datatype = editor.LAYERS["GC"]
        self.view.insert_layer(self.view.begin_layers(), node)
        self.view.current_layer = self.view.begin_layers()
        self.assertIsNone(self.top.layout().find_layer(*editor.LAYERS["GC"]))
        panel.tracking.check()
        self.assertIsNone(panel.tracking.context)
        self.assertNotIn("Path · M2", panel.status.text)

    def test_dense_area(self):
        # 300 separate squares below A, inside the wide-metal halo, exceed
        # the 256 point budget before any polygon is merged.
        dense = [B(-9000 + 600 * (i % 15), -7900 + 200 * (i // 15), -8900 + 600 * (i % 15),
                   -7800 + 200 * (i // 15)) for i in range(300)]
        self.start()
        editor_shapes = self.shapes
        self.ed.close()
        for box in dense:
            s = editor_shapes.insert(box)
            s.set_property(editor.NET, editor.PREFIX + "A")
        self.ed = panel.add_editor(self.view, self.top)
        self.view.switch_mode("path")
        gui.settle()
        self.revision = verify.revision(self.top)
        start = time.perf_counter()
        status = self.hover(P(-8000, -1000))
        elapsed = time.perf_counter() - start
        gui.record(case="dense", seconds=elapsed)
        self.assertIn("Trial ? · dense area untested", status)
        self.assertFalse(self.legs())

    def test_hover_budget(self):
        self.start()
        clock = iter([0.0, 0.0])
        self.clock(lambda: next(clock, 1.0))
        status = self.hover()
        # Only the first native check ran. The rest are untested, not legal.
        self.assertEqual(set(self.legs()), {"+X"}, status)
        for name in NAMES[1:]:
            self.assertIn(name + " ?", status)

    def test_hover_budget_boundary(self):
        # Every native check takes the same time. No check starts after 15 ms.
        self.assertIs(CLOCK, time.perf_counter)
        self.start()
        now = [100.0]
        self.clock(lambda: now[0])
        for cost, tested in ((.0037, 4), (.0049, 4), (.0051, 3), (.0074, 3), (.0076, 2), (.0149, 2), (.0151, 1)):
            def check(*args, **kwargs):
                now[0] += cost
                return stock_preview._check(*args, **kwargs)

            guides = []
            status = path_trials.paint(panel, guides, self.ed, "M1", START, 2.0, check)
            self.assertEqual([self.label(status, n) == "?" for n in NAMES],
                             [False] * tested + [True] * (4 - tested), (cost, status))
            self.assertEqual(len(guides), tested)
            for marker in guides:
                marker._destroy()

    def test_invalidation(self):
        self.start()
        self.hover()
        self.assertTrue(self.legs())
        self.assertIsNotNone(hooks.trial_context)
        # A changed width setting clears the samples at the next tick.
        self.view.set_config("edit-path-width", "3")
        gui.settle()
        hooks._tick()
        self.assertFalse([m for m in hooks.guides if not m._destroyed()])
        self.assertIsNone(hooks.trial_context)
        # Smart snap and mode switches clear them too.
        self.hover()
        self.assertIn("Trial 6 µm", panel.status.text)
        panel.snap.checked = False
        gui.settle()
        self.assertFalse([m for m in hooks.guides if not m._destroyed()])
        panel.snap.checked = True
        self.hover()
        self.view.switch_mode("box")
        gui.settle()
        hooks._tick()
        self.assertFalse([m for m in hooks.guides if not m._destroyed()])
        self.view.switch_mode("path")
        gui.settle()
        # Box guides never start a path trial.
        self.view.switch_mode("box")
        gui.settle()
        self.assertNotIn("Trial", self.hover())

    def test_first_click_hands_over(self):
        self.start()
        self.hover()
        legs = [m for items, m, shape, _ in self.marks if items is hooks.guides and isinstance(shape, pya.Edge)]
        self.assertEqual(len(legs), 4)
        # The first point starts the ordinary native preview. No trial
        # leg survives, and an edit makes the cached context stale.
        self.mouse(START.x / 1000, START.y / 1000)
        self.assertTrue(all(m._destroyed() for m in legs))
        self.assertNotIn("Trial", panel.status.text)
        self.mouse(-1, -1, double=True)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertIsNone(hooks.trial_context)
        drawn = [s for s in self.shapes.each() if s.is_path()]
        self.assertEqual(len(drawn), 1)
        self.assertEqual(editor.snapshot(self.top, None).probe("M1", P(-1000, 1000)), {"A"})
        window.cm_undo()
        self.assertEqual(verify.revision(self.top), self.revision)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PathTrials)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Path trial checks failed")
