# SPDX-License-Identifier: GPL-3.0-or-later
"""#294 Moved wires stop at the minimum spacing, whatever their shape and the direction of the drag."""
# penguin: default mode
from pathlib import Path
import random
import statistics
import sys
import time
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import test_path_keepout as base
from penguin import landmarks
from test_path_keepout import B, P, R, editor, gui, hooks, panel, qt, window

# At most 10 µm wide. Wider metal needs more space.
SLOPE = pya.Polygon([P(-3000, -3000), P(-3000, 0), P(1000, 4000), P(4000, 4000), P(4000, 1000), P(0, -3000)])


class MoveSpacing(base.PathKeepout):
    def begin(self, peers, more=(), layer="M1"):
        self.start(layer, peers, angle="ortho")
        self.view.set_config("edit-grid", "0.05")
        for net, shape in more:
            item = self.top.shapes(self.index).insert(shape)
            item.set_property(editor.NET, editor.PREFIX + net)
        self.ed.refresh()
        gui.settle()
        self.old = self.shapes()
        self.pixel = landmarks.pixel_size(self.ed)

    def drag(self, frm, to, also=None, held=False):
        """Select with the mouse, then move with two clicks."""
        self.mode("select")
        self.mouse(*frm)
        if also:
            self.mouse(*also, mods=qt.ShiftModifier)
        self.assertEqual(self.view.selection_size(), 2 if also else 1)
        self.mode("move")
        self.mouse(*frm)
        if held:
            gui.ctrl(self.canvas, True)
        self.mouse(*to)
        if held:
            gui.ctrl(self.canvas, False)
        gui.settle()

    def gap(self, peer):
        own = R([s.polygon for s in self.top.shapes(self.index).each() if s.property(editor.NET) == editor.PREFIX + "A"])
        return min(e.distance() for e in own.separation_check(R(peer), 9000, metrics=pya.Region.Euclidian).each())

    def clean(self):
        found = [(f.message, str(f.box)) for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"]
        self.assertFalse(found, panel.status.text)
        return True

    def test_shapes(self):
        """A bent wire, a stock Path and two shapes at once, also with a fault of their own. The pad is far from everything."""
        peer = B(-3000, -8000, 5000, 12000)
        bent = pya.Polygon([P(-20000, 6000), P(-20000, 14000), P(-14000, 14000), P(-14000, 11000), P(-17000, 11000), P(-17000, 6000)])
        path = pya.Path([P(-19000, -9000), P(-15000, -9000), P(-15000, -13000)], 2000)
        for name, shapes, at, also in (
                ("bent", [bent], (-18.5, 9), None), ("path", [path], (-17, -9), None),
                ("two", [B(-20000, 6000, -17000, 9000), B(-20000, 9000, -14000, 11000)], (-19, 7), (-15, 10)),
                ("narrow", [B(-20000, 6000, -17000, 9000), B(-18000, 8000, -14000, 11000)], (-19, 7), (-15, 10))):
            rng = random.Random(name)
            right = max(s.bbox().right for s in shapes)
            for _ in range(6):
                self.begin([peer], [("A", s) for s in shapes])
                dx = (peer.left - 1400 - right) / 1000 + rng.uniform(-6, 6) * self.pixel
                down = -2 if at[1] > 0 else 2
                with self.subTest(name=name, dx=round(dx, 3)):
                    self.drag(at, (at[0] + dx, at[1] + down), also)
                    self.assertEqual(self.gap(peer), 1400)
                    if name != "narrow":  # Their overlap was too narrow before.
                        self.assertTrue(self.clean())
                self.doCleanups()

    def test_slope(self):
        """Beside a slope the spacing is legal and at most one step larger."""
        rng = random.Random(3)
        for _ in range(8):
            self.begin([SLOPE])
            # The corner of the pad comes close to the slope from above.
            n = rng.uniform(300, 3700)
            aim = pya.DPoint(-3000 + n - 990, n + 990) + pya.DVector(rng.uniform(-5, 5), rng.uniform(-5, 5)) * (self.pixel * 1000)
            with self.subTest(aim=str(aim)):
                self.drag((-17, 0), (-17 + (aim.x + 14000) / 1000, (aim.y + 3000) / 1000))
                self.assertTrue(self.clean())
                self.assertLess(self.gap(SLOPE), 1400 + 75)
            self.doCleanups()

    def test_left_alone(self):
        """Far from a border, beside metal of the same net and with Ctrl held, the pointer decides."""
        peer = B(-3000, -8000, 5000, 12000)
        self.begin([peer])
        x = -3 - 1.4 - 3
        self.drag((-17, 0), (x - 25 * self.pixel, 1.1))
        self.assertGreater(self.gap(peer), 1400 + 15 * self.pixel * 1000)
        self.doCleanups()
        self.begin([peer])
        self.drag((-17, 0), (x + 22 * self.pixel, 1.1))  # The user means that place. See block-only-while-drawing.
        self.assertNotEqual(self.gap(peer), 1400)
        self.doCleanups()
        self.begin([peer])
        self.drag((-17, 0), (x + 4 * self.pixel, 1.1), held=True)
        self.assertLess(self.gap(peer), 1400)

    def test_time(self):
        """Many shapes in the window. The area is computed once, when the drag begins."""
        self.begin([B(-3000, -8000, 5000, 12000)],
                   [(f"N{i}", B(6000 + 3600 * (i % 3), -16000 + 700 * i, 8000 + 3600 * (i % 3), -15000 + 700 * i)) for i in range(45)])
        self.mode("select")
        self.mouse(-17, 0)
        self.mode("move")
        self.mouse(-17, 0)
        rng, times = random.Random(1), []
        for _ in range(60):
            begun = time.process_time()
            self.mouse(rng.uniform(-9, -7), rng.uniform(-4, 4), click=False)
            times.append((time.process_time() - begun) * 1000)
        first, rest = times[0], sorted(times[1:])
        print(f"RATE move hover: first {first:.0f} ms, CPU p50 {statistics.median(rest):.0f} ms, p95 {rest[len(rest) * 95 // 100]:.0f} ms")
        self.assertIsNotNone(hooks.move.spacing.zone)
        self.key(qt.Key_Escape)


if __name__ == "__main__":
    names = ["test_shapes", "test_slope", "test_left_alone", "test_time"]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, MoveSpacing)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Move spacing failed")
