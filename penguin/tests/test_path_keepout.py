# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#294 The end of the stock Path stays out of the places where it cannot go.

Real mouse clicks (synthetic Qt events) inside and around the keepout area of
metal of another net. The wire must stop at the exact spacing, and both the
click and the finished shape must pass their own, separate checks.
"""
from collections import Counter
from contextlib import contextmanager
from math import hypot
import os
from pathlib import Path
import random
import statistics
import sys
import tempfile
import time
import unittest
from xml.etree import ElementTree

import pya
from penguin import editor, path_keepout, snap_marks, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_keys
import test_stock_gui as gui
from test_drawing_boundaries import compare_all

app, window, qt = gui.app, gui.window, gui.qt
panel, hooks = ui.panel, stock_preview.hooks
P, B, R = pya.Point, pya.Box, pya.Region
WIDTH = {"M1": 2000, "M2": 3000}
SPACE = {"M1": 1400, "M2": 2000}
PAD = B(-20000, -3000, -14000, 3000)
SHAPES = {
    "box": [B(-3000, -4000, 5000, 4000)],
    "line": [B(0, -12000, 3400, 9000)],
    "bend": [pya.Polygon([P(-4000, -8000), P(-4000, 6000), P(7000, 6000), P(7000, 2000), P(0, 2000), P(0, -8000)])],
    "slope": [pya.Polygon([P(-6000, -4000), P(-6000, 0), P(-2000, 4000), P(6000, 4000), P(6000, 0), P(2000, -4000)])],
    "wide": [B(-3000, -11000, 11000, 11000)],
    "pair": [B(-3000, 3000, 7000, 8000), B(-3000, -9000, 7000, -5000)],
}
GOAL = .95


class PathKeepout(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="keepout-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()

    def start(self, layer, shapes, net="B", view=pya.DBox(-24, -17, 18, 17), angle="any"):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.addCleanup(panel.cancel)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        self.layer, self.top = layer, cv.layout().create_cell("KEEP")
        cv.cell = self.top
        editor.put(self.top, "A", {layer: R(PAD)})
        for i, shape in enumerate(shapes):
            editor.put(self.top, net + str(i) if len(shapes) > 1 else net, {layer: R(shape)})
        self.index = cv.layout().layer(*editor.LAYERS[layer])
        self.ed = panel.add_editor(self.view, self.top)
        self.view.add_missing_layers()
        self.view.max_hier()
        node = self.view.begin_layers()
        while node.current().layer_index() != self.index:
            node.next()
        self.view.current_layer = node
        for item in ElementTree.parse(real_keys.pdk_config()).getroot():
            if item.tag.startswith("edit-") or item.tag == "grid-micron":
                self.view.set_config(item.tag, item.text or "")
        for key, value in (("combine-mode", "add"), ("edit-connect-angle-mode", angle),
                           ("edit-path-width", str(WIDTH[layer] / 1000))):
            self.view.set_config(key, value)
        self.assertEqual(panel.mode.currentText, editor.WHILE_DRAWING)
        panel.protected.checked = panel.snap.checked = True
        panel.detour.checked = False
        self.view.zoom_box(view)
        gui.settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.old = self.shapes()

    def shapes(self):
        return R(self.top.shapes(self.index)).remove_properties().merged()

    def red(self):
        lists = (hooks.markers, hooks.ghosts, hooks.guides)
        return [m for items in lists for m in items if m.color & 0xffffff == ui.RED & 0xffffff]

    def end(self):
        self.assertIsNotNone(hooks.steer.result, panel.status.text)
        *_, last = hooks.steer.result.path.each_point()
        return last

    def undo(self):
        self.key(qt.Key_Escape)
        window.cm_undo()
        gui.settle()
        panel.tick()
        self.assertTrue((self.shapes() ^ self.old).is_empty())

    def draw(self, x, y):
        """Start on the pad, click once at the place and finish there."""
        self.mode("path")
        self.mouse(-17, 0)
        self.ed.guard.vetoed = False
        begun = time.process_time()
        self.mouse(x, y, click=False)
        self.took.append(time.process_time() - begun)
        red, path = self.red(), hooks.steer.result and hooks.steer.result.path.dup()
        self.mouse(x, y)
        refused = self.ed.guard.vetoed
        self.key(qt.Key_Return)
        gui.settle()
        panel.tick()
        return red, path, refused or self.ed.guard.vetoed

    def test_ring_without_snap(self):
        """#562 A ring has the exact same hole and metal with Smart snap on or off."""
        self.start("M2", [])
        self.view.set_config("edit-grid", "0.05")
        self.view.set_config("edit-path-ext-type", "square")
        self.addCleanup(setattr, panel.snap, "checked", panel.snap.checked)
        points = [(-8, -8), (10, -8), (10, 9), (-8, 9), (-8, -8)]
        expected = [P(x * 1000, y * 1000) for x, y in points]
        ring = R(pya.Path(expected, 3000, 1500, 1500)).merged()
        for smart in (False, True):
            with self.subTest(smart=smart):
                panel.snap.checked = smart
                self.mode("path")
                for at in points:
                    self.mouse(*at, click=False)
                    self.mouse(*at)
                self.assertEqual(hooks.area.points, expected)
                self.assertFalse(hooks.faults)
                self.key(qt.Key_Return)
                self.assertTrue((self.shapes() ^ (self.old + ring)).is_empty(), panel.status.text)
                wire, = [s for s in self.top.shapes(self.index).each() if s.bbox() != PAD]
                self.assertEqual(wire.polygon.holes(), 1)
                self.assertTrue(R(wire.polygon).strange_polygon_check().is_empty())
                self.undo()

    def test_hit_rate(self):
        """Clicks in the area, at most one spacing and half a width deep, and a few pixels outside."""
        totals, self.took, drawn_all = Counter(), [], []
        rng = random.Random(294)
        for layer in WIDTH:
            for name, shapes in SHAPES.items():
                self.start(layer, shapes)
                keep = path_keepout.Area(self.ed.base, layer, "A", B(-1, -1, 1, 1) * (WIDTH[layer] // 2), False,
                                         B(-30000, -30000, 30000, 30000))
                rim = keep.region - keep.region.sized(-SPACE[layer]) + (keep.region.sized(250) - keep.region)
                results, clean, exact, tried = [], 0, 0, 0
                while tried < 12:
                    x, y = rng.randrange(-13000, 13000), rng.randrange(-14000, 14000)
                    if (rim & R(B(x - 1, y - 1, x + 1, y + 1))).is_empty():
                        continue
                    tried += 1
                    red, path, refused = self.draw(x / 1000, y / 1000)
                    drawn = self.shapes() - self.old
                    if red or refused or drawn.is_empty():
                        print("MISS", layer, name, (x, y), path, panel.status.text, self.ed.rejected)
                    else:
                        clean += 1
                        points = list(path.each_point()) if path else [P(10**6, 0)]
                        exact += keep.region.edges().interacting(R(B(points[-1], points[-1]).enlarged(26))).count() > 0
                        results.append(self.shapes())
                    self.undo()
                print(f"RATE {layer} {name}: legal {clean}/{tried}, at the exact border {exact}/{tried}", flush=True)
                totals.update(clean=clean, exact=exact, tried=tried)
                moved = [(layer, p.moved(60000 * i, 0)) for i, r in enumerate(results) for p in r.each()]
                out = Path(tempfile.mkdtemp(prefix="deck-", dir=os.environ.get("PENGUIN_RESULTS")))
                drawn_all.append((out, moved, layer, name))
                self.doCleanups()

        def check(local, deck, layer, name):
            with self.subTest(layer=layer, name=name):
                self.assertFalse(set(local) | set(deck))

        compare_all(drawn_all, check)
        self.took.sort()
        print(f"RATE all: legal {totals['clean']}/{totals['tried']}, exact {totals['exact']}/{totals['tried']}, "
              f"hover CPU p50 {statistics.median(self.took)*1000:.0f} ms, "
              f"p95 {self.took[int(len(self.took)*.95)]*1000:.0f} ms")
        self.assertGreaterEqual(totals["clean"], GOAL * totals["tried"])

    def test_pad_keeps_its_own_distance(self):
        """A pad needs 14 µm from its opening plus 5 µm, on the sides, at the corner and for each layer."""
        self.took = []
        for layer in WIDTH:
            self.start(layer, [], view=pya.DBox(84, 60, 130, 112))
            self.top.clear()
            for k, b in (("PO", B(0, 0, 80000, 80000)), ("V1", B(10000, 10000, 70000, 70000))):
                self.top.shapes(self.top.layout().layer(*editor.LAYERS[k])).insert(b)
            for k in WIDTH:
                editor.put(self.top, "PAD", {k: R(B(-5000, -5000, 85000, 85000))})
            editor.put(self.top, "C", {layer: R(B(118000, 96000, 124000, 104000))})
            self.ed.refresh()
            gui.settle()
            self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"])
            for x, y in ((98, 70), (96, 74), (99, 88), (94, 96), (90, 97), (92, 95.5)):
                with self.subTest(layer=layer, x=x, y=y):
                    self.key(qt.Key_Escape)
                    self.mode("path")
                    self.mouse(121, 100)
                    self.ed.guard.vetoed = False
                    self.mouse(x, y, click=False)
                    self.assertFalse(self.red(), panel.status.text)
                    # The metal of the wire against the grown opening, and all that a bend at its end would cover.
                    end, square = self.end(), pya.Vector(WIDTH[layer] // 2, WIDTH[layer] // 2)
                    metal, bend = (min(hypot(max(0, p.x - 85000), max(0, p.y - 85000)) for p in points) for points in
                                   (hooks.steer.result.polygon.each_point_hull(), [end - square]))
                    self.assertGreaterEqual(metal, 14000)
                    self.assertLess(metal if bend < 14000 else bend, 14000 + 100, (end.x, end.y))
                    self.mouse(x, y)
                    self.key(qt.Key_Return)
                    gui.settle()
                    self.assertFalse(self.ed.guard.vetoed, panel.status.text)
                    self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"])
                    self.key(qt.Key_Escape)
                    window.cm_undo()
                    gui.settle()
                    panel.tick()
            self.doCleanups()

    def test_slides_along_the_border(self):
        """The pointer goes deep into the area. The end stays outside, on the grid, beside the pointer.

        Straight on nothing but the spacing is between them. Beside it the wire has turned, and its corner fits.
        """
        self.took = []
        self.start("M1", SHAPES["box"])
        self.mode("path")
        self.mouse(-17, 0)
        for y in (-3, -1.5, 0, 1.5, 3):
            self.mouse(-4, y, click=False)
            left = -3000 - 1400 - (1000 if y else 0)
            self.assertEqual((self.end().x, self.end().y), (left, round(y * 1000)), panel.status.text)
            self.assertFalse(self.red())
        # Far outside nothing holds the end.
        self.mouse(-9, 5.5, click=False)
        self.assertLess(self.end().distance(P(-9000, 5500)), 60)
        if os.environ.get("PENGUIN_RESULTS"):
            self.mouse(-4, 1.5, click=False)
            window.grab().save(str(gui.results / "keepout.png"))

    def test_area_ignores_the_direction(self):
        self.start("M1", SHAPES["box"])
        self.mode("path")
        self.mouse(-17, 0)
        self.mouse(-10, 0, click=False)
        first = hooks.steer.area
        self.assertIsNotNone(first)
        self.mouse(-10, 8, click=False)
        self.assertIs(hooks.steer.area, first)
        self.assertFalse(hooks.area.marks)
        own = R(PAD) & first.shown
        self.assertTrue(own.is_empty())

    def test_area_needs_no_details(self):
        """The faint area belongs to the quiet display. A takes away the area alone."""
        self.assertFalse(panel.details.checked)
        self.start("M1", SHAPES["box"])
        self.mode("path")
        self.mouse(-17, 0)
        self.mouse(-10, 0, click=False)
        self.assertGreater(self.view.spotlight(), 0)
        self.assertEqual(panel.notice.text, "")
        self.key(ord("A"))
        self.assertEqual(self.view.spotlight(), 0)
        self.mouse(-10, 2, click=False)
        self.assertEqual(self.view.spotlight(), 0)
        self.key(ord("A"))
        self.assertGreater(self.view.spotlight(), 0)
        self.assertFalse(panel.details.checked or panel.notice.text)

    def test_starts_on_the_center_line(self):
        """#271: a click inside a wire starts there on its center, not at the nearest edge."""
        self.start("M1", [B(5000, -9000, 6800, 9000)], net="A", view=pya.DBox(-4, -8, 12, 8))
        for x, y, kind in ((5.3, 2, "Center line"), (5.9, -3, "Center line"), (6.7, 0, "Center line")):
            self.mode("path")
            self.mouse(x, y, click=False)
            self.assertIn(kind, panel.status.text)
            self.mouse(x, y)
            self.mouse(0, y, click=False)
            first = next(hooks.steer.result.path.each_point())
            self.assertEqual((first.x, first.y), (5900, y * 1000), panel.status.text)
            self.key(qt.Key_Escape)

    # Three terminals in a row, as those of M7 and M1 in the NAND of the owner.
    ROW = {"S": B(-3300, 26700, -700, 29300), "Y": B(700, 26700, 3300, 29300), "S1": B(8700, 26700, 11300, 29300)}

    def row(self):
        self.start("M1", [], view=pya.DBox(-9, 20, 15, 36))
        self.top.clear()
        for name, box in self.ROW.items():
            editor.put(self.top, name[0], {"M1": R(box)})
        self.view.set_config("edit-path-width", "1.8")
        self.ed.refresh()
        gui.settle()
        self.old = self.shapes()

    def wires(self):
        return [s for s in self.top.shapes(self.index).each() if s.is_path() or s.bbox() not in self.ROW.values()]

    @contextmanager
    def wire(self, start, *clicks):
        """The metal of the finished wire. Nothing on the way may be red or refused."""
        try:
            self.mode("path")
            self.mouse(*start)
            for x, y in clicks:
                self.mouse(x, y, click=False)
                self.assertFalse(self.red() or hooks.faults, panel.status.text)
                self.mouse(x, y)
                self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
                self.assertNotIn("Rejected", panel.status.text)
            self.key(qt.Key_Return)
            gui.settle()
            self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
            self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"])
            yield [s.polygon for s in self.wires()]
        finally:
            self.key(qt.Key_Escape)
            if not (self.shapes() ^ self.old).is_empty():
                self.undo()

    def test_stays_level_at_the_border(self):
        """The end leaves the pointer at the border. It must not take a step of one grid from the hand along."""
        self.row()
        for x in (5.8, 5.2, 4.4, 3.5, 2, -1):
            for y in (28.05, 27.95, 28.1):
                with self.subTest(x=x, y=y), self.wire((10, 28), (x, y)) as (wire,):
                    box = wire.bbox()
                    self.assertTrue(wire.is_box(), str(wire))
                    self.assertEqual((box.bottom, box.top, box.right), (27100, 28900, 10000), str(wire))
                    # At 5.6 the wire can turn. At 4.7 is the exact spacing, and between them it follows the hand.
                    if x < 5.6:
                        self.assertEqual(box.left, 5200 if x == 5.2 else 4700)

    def test_level_up_and_down(self):
        """The same for the second segment of a wire, which runs upwards."""
        self.start("M1", [B(-3000, 4000, 5000, 9000)], view=pya.DBox(-24, -17, 18, 17))
        self.mode("path")
        self.mouse(-17, 0)
        self.mouse(1, 0)
        for x in (1.05, .95):
            for y in (1.7, 3, 5):
                self.mouse(x, y, click=False)
                self.assertFalse(self.red(), panel.status.text)
                self.assertEqual((self.end().x, self.end().y), (1000, 4000 - 1400 - (1000 if y < 2 else 0)), panel.status.text)
                self.assertEqual(hooks.steer.result.path.num_points(), 3)

    def test_starts_in_a_narrow_gap(self):
        """Nothing fits between two terminals. The wire stays or leaves, but it never runs into the other net."""
        self.row()
        other = R(self.ROW["Y"]).sized(1399)
        for start in (0, -.3, -.9, -1.2, -2):
            for x, y in ((.95, 28), (1.325, 28), (1.875, 28), (2, 28.05), (5, 28), (1, 30), (2, 26), (-1, 31), (0, 33)):
                with self.subTest(start=start, x=x, y=y), self.wire((start, 28), (x, y)) as wires:
                    for wire in wires:
                        self.assertTrue(wire.area(), "An invisible shape")
                        self.assertTrue((R(wire) & other).is_empty(), str(wire))

    def test_continues_after_staying(self):
        """The first click falls on the other net. The wire goes on as if it had not been there."""
        self.row()
        # The start is beside the metal at -0.7. On its edge one pixel of rounding would decide what it snaps to.
        other = R(self.ROW["Y"]).sized(1399)
        for x in (.95, 2):
            # Straight up from here the wire is too close. The start does not move for it (#409).
            with self.subTest(x=x, way="up"), self.wire((-.6, 28), (x, 28), (-2, 34)) as wires:
                self.assertEqual(wires, [])
            with self.subTest(x=x), self.wire((-.6, 28), (x, 28), (-2, 28), (-2, 34)) as (wire,):
                self.assertTrue((R(wire) & other).is_empty(), str(wire))
                self.assertGreater(wire.bbox().top, 33000)

    def test_does_not_fold_back(self):
        """Below the terminals the only way to the pointer would run back over the wire. It stays at the last click."""
        self.row()
        for x in (.95, 2):
            with self.subTest(x=x), self.wire((0, 24.4), (x, 28), (-2, 34)) as (wire,):
                self.assertTrue((R(wire) & R([*self.ROW.values()]).sized(1399)).is_empty(), str(wire))
                self.assertTrue(wire.is_box(), str(wire))

    def test_stops_before_crossing(self):
        """Behind a wall that fills the view the wire ends in front of it."""
        self.start("M1", [B(-1000, -40000, 3000, 40000)])
        self.mode("path")
        self.mouse(-17, 0)
        self.mouse(9, 4, click=False)
        self.assertEqual(self.end().x, -1000 - 1400, panel.status.text)
        self.assertFalse(self.red())

    def test_new_wire_forgets_the_last_one(self):
        """A wire from the same point ends where the first one did, whatever the last one there has met (#554, #566)."""
        self.start("M1", [B(-1000, -40000, 3000, 40000)])

        def end(*way):
            """Where the wire ends after this way. Esc leaves it, and the tool."""
            self.mode("path")
            self.mouse(-17, 0)
            for p in way:
                self.mouse(*p, click=False)
            found = str(hooks.steer.result and hooks.steer.result.path)
            self.key(qt.Key_Escape)
            return found

        goals = (9, 4), (9, 1.5), (-9, 3)
        fresh = [end(goal) for goal in goals]
        self.assertIn(";-2400,4000", fresh[0])
        for last in ([(-2, 0)], [(-2, 0), (-9, 5.5)], [(-2, 0), (-2, 1.5)]):
            for goal, wire in zip(goals, fresh):
                with self.subTest(last=last, goal=goal):
                    end(*last)
                    self.assertEqual(end(goal), wire)

    def test_rests_where_it_cannot_join(self):
        """Joined to the bar, the wire would leave a gap of 1.0 beside the knob of the same net. It stops short and says so."""
        self.start("M1", [pya.Polygon([P(-22000, 8000), P(-22000, 12000), P(-15000, 12000), P(-15000, 13000), P(-9000, 13000),
                                       P(-9000, 7000), P(-15000, 7000), P(-15000, 8000)])], net="A")
        for x, y in ((-17, 9), (-17, 10), (-17.05, 11), (-16.95, 9.5)):
            with self.subTest(x=x, y=y):
                self.mode("path")
                self.mouse(-17, 0)
                self.mouse(x, y, click=False)
                end = self.end()
                self.assertFalse(self.red(), panel.status.text)
                self.assertLessEqual(abs(end.x + 17000), 100, panel.status.text)
                self.assertTrue(5900 <= end.y <= 6600, (str(end), panel.status.text))
                self.assertTrue([m for m in hooks.guides + hooks.markers if isinstance(m, snap_marks.Gap)], panel.status.text)
            self.key(qt.Key_Escape)
            self.key(qt.Key_Escape)

    def test_joins_the_end_of_a_wire(self):
        """At the center of its end the corner would be too thin. The wire goes on to the far side, and adds no hook."""
        self.start("M1", [B(-17000, 9000, -3000, 11000)], net="A")
        self.mode("path")
        self.mouse(-17, 0)
        self.mouse(-17, 10, click=False)
        self.assertFalse(self.red(), panel.status.text)
        self.assertEqual([(p.x, p.y) for p in hooks.steer.result.path.each_point()][1:], [(-17000, 11000)], panel.status.text)
        self.mouse(-17, 10)
        self.key(qt.Key_Return)
        gui.settle()
        self.assertTrue((self.shapes() ^ (self.old | R(B(-18000, 0, -16000, 11000)))).is_empty())
        # The dock publishes the issues on its timer, independently of the input events.
        panel.tick()
        self.assertFalse(self.ed.dirty)
        self.assertFalse(self.ed.issues, self.ed.issues)
        self.assertFalse(panel.listed)

    def test_old_finding_after_join(self):
        """A click on the old OPEN A must not locate it, or OPEN B that takes over its row."""
        for when in ("before", "settled", "between press and release", "editor only", "editor then tick"):
            with self.subTest(refresh=when):
                self.start("M1", [B(-17000, 9000, -3000, 11000)], net="A")
                editor.put(self.top, "B", {"M1": R([B(3000, -3000, 7000, 1000), B(3000, 6000, 7000, 10000)])})
                panel.refresh()
                panel.show_findings()
                self.addCleanup(panel.findings.dialog.hide)
                gui.settle()
                viewport = panel.issues.viewport
                self.assertTrue(viewport.isVisible())
                self.assertEqual([(v.rule, v.nets[0]) for v in panel.listed], [("OPEN", "A"), ("OPEN", "B")])

                def click(refresh=False):
                    center = panel.issues.visualItemRect(panel.issues.item(0)).center()
                    pos = pya.QPointF(center.x, center.y)
                    for event, held in ((pya.QEvent.MouseButtonPress, qt.LeftButton),
                                        (pya.QEvent.MouseButtonRelease, qt.NoButton)):
                        if refresh and event == pya.QEvent.MouseButtonRelease:
                            panel.tick()
                        app.sendEvent(viewport, pya.QMouseEvent(event, pos, qt.LeftButton, held, qt.NoModifier))

                self.canvas.setFocus()
                self.mode("path")
                self.mouse(-17, 0)
                self.mouse(-17, 10)
                # Enter and the next click can arrive before the timer gets a turn.
                for event in (pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
                    app.sendEvent(self.canvas, pya.QKeyEvent(event, int(qt.Key_Return), qt.NoModifier))
                if when == "settled":
                    self.assertTrue(self.ed.settle())
                    self.assertFalse(self.ed.stale)
                self.assertTrue(self.ed.dirty)
                if when.startswith("editor"):
                    self.ed.refresh()
                    self.assertFalse(self.ed.dirty)
                    self.assertEqual([v.nets[0] for v in self.ed.issues], ["B"])
                    self.assertEqual([v.nets[0] for v in panel.listed], ["A", "B"])
                box = self.view.box()
                click(when in ("between press and release", "editor then tick"))
                self.assertEqual(self.view.box(), box)
                self.assertFalse(panel.focus)
                panel.tick()
                self.assertNotIn("OPEN", panel.status.text)
                self.assertNotIn("OPEN", panel.notice.text)
                self.assertEqual([(v.rule, v.nets[0]) for v in panel.listed], [("OPEN", "B")])
                click()
                self.assertNotEqual(self.view.box(), box)
                self.assertTrue(panel.focus)
                self.assertEqual(panel.net.currentText, "B")
                self.assertIn("OPEN  B", panel.status.text)
            self.doCleanups()

    def test_goes_on_from_beside_a_landmark(self):
        """A landmark 0.3 beside the line of the start does not end the wire in a tiny part at 45°. It could not turn there."""
        self.start("M1", [B(-20700, 9000, -12700, 14000)], net="A")
        self.mode("path")
        self.mouse(-17, 0)
        self.mouse(-16.72, 11.45)
        self.mouse(-23, 11.5, click=False)
        points = list(hooks.steer.result.path.each_point())
        self.assertFalse(self.red(), panel.status.text)
        self.assertLessEqual(abs(points[-1].x + 23000), 100, (points, panel.status.text))
        self.assertEqual(points[1].x, points[0].x, points)
        self.key(qt.Key_Escape)

    def test_says_why_no_wire_leaves_a_pad(self):
        """The first 14 µm have to be 40 µm wide. The click names that rule. No stub inside of the pad takes its place."""
        self.start("M1", [B(-150000, -48000, -54000, 48000)], net="A", view=pya.DBox(-80, -40, 20, 40))
        self.top.shapes(self.top.layout().layer(*editor.LAYERS["PO"])).insert(B(-142000, -40000, -62000, 40000))
        self.ed.refresh()
        gui.settle()
        self.old = self.shapes()
        self.mode("path")
        self.mouse(-60, 10)
        self.mouse(-35, 10.4, click=False)
        self.assertIn("M1P.PE", panel.status.text)
        self.ed.guard.vetoed = False
        self.mouse(-35, 10.4)
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertIn("M1P.PE", panel.status.text)
        self.assertTrue((self.shapes() ^ self.old).is_empty())
        self.key(qt.Key_Escape)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PathKeepout)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Path keepout failed")
