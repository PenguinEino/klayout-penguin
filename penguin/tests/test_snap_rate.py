# SPDX-License-Identifier: GPL-3.0-or-later
"""#294 How often a rough click ends exactly at the minimum spacing, for each layer and operation.

Every target is the exact place plus up to six pixels to either side, in both
directions where two neighbors meet in a corner. The settings are those of the
PDK with orthogonal drawing and the editing grid of 0.05 µm.
"""
# penguin: default mode
from collections import defaultdict
from pathlib import Path
import os
import random
import sys
import time
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import shards
import test_path_keepout as base
from penguin import landmarks
from test_path_keepout import B, PAD, R, editor, gui, hooks, panel, qt, window

GOAL = .95
COUNT = 20
LAYERS = os.environ.get("PENGUIN_RATE_LAYERS", "M1 M2 GC").split()
base.WIDTH.setdefault("GC", 1000)
RIGHT = B(-3000, -8000, 5000, 12000)
ABOVE = B(-24000, 9000, -6000, 14000)
BELOW = B(-10000, -3000, 12000, 5000)  # Metal wider than 10 µm would need more space.
# Still below the goal of #294, as reported there. Their rates are printed, not judged.
OPEN = {(layer, name) for layer in LAYERS for name in ("path_clicked_bend",)}


class SnapRate(base.PathKeepout):
    def off(self):
        return self.rng.uniform(-6, 6) * landmarks.pixel_size(self.ed)

    def begin(self, layer, peers):
        self.start(layer, peers, angle="ortho")
        self.view.set_config("edit-grid", "0.05")
        self.space, self.wide = self.ed.base.rules[layer].space, base.WIDTH[layer]
        self.x = (RIGHT.left - self.space) / 1000

    def select(self):
        self.mode("select")
        self.mouse(-17, 0)
        self.assertEqual(self.view.selection_size(), 1)

    def clicks(self, mode, *places):
        """Ordinary clicks and Enter. A refused click ends the drawing."""
        self.mode(mode)
        for at in places:
            self.mouse(*at)
            if self.ed.guard.vetoed:
                return
        self.key(qt.Key_Return)

    def path_beside(self):
        """The tool places the bend."""
        self.clicks("path", (-17, 0), (8, (BELOW.top + self.space + self.wide / 2) / 1000 + self.off()))

    def path_clicked_bend(self):
        """The bend is clicked as roughly as the end. The wire does not get a tiny step for the spacing."""
        y = (BELOW.top + self.space + self.wide / 2) / 1000 + self.off()
        self.clicks("path", (-17, 0), (-17, y), (8, y))

    def box(self):
        self.mode("box")
        self.mouse(-17, -2)
        self.mouse(self.x + self.off(), 2)

    def polygon(self):
        x = self.x + self.off()
        self.clicks("polygon", (-17, -2), (x, -2), (x, 2), (-17, 2))

    def move(self):
        self.select()
        self.mode("move")
        self.mouse(-17, 0)
        self.mouse(self.x - 3 + self.off(), self.rng.uniform(-3, 3))

    def move_corner(self):
        self.select()
        self.mode("move")
        self.mouse(-17, 0)
        self.mouse(self.x - 3 + self.off(), (ABOVE.bottom - self.space) / 1000 - 3 + self.off())

    def partial(self):
        self.mode("partial")
        self.mouse(PAD.right / 1000, 0)
        self.mouse(self.x + self.off(), .4)

    def gaps(self, peers):
        own = self.shapes() - R(peers)
        return [min((e.distance() for e in own.separation_check(R([p]), 12000, metrics=pya.Region.Projection).each()), default=None)
                for p in peers]

    def test_gate_across_active(self):
        """GC of a net is still drawn across an active area, with the same result as without the areas."""
        for tool, places in (("path", ((-17, 0), (6, 0))), ("box", ((-17, -2), (6, 2))),
                             ("polygon", ((-17, -2), (6, -2), (6, 2), (-17, 2)))):
            drawn = []
            for on in (True, False):
                self.begin("GC", [])
                self.top.shapes(self.top.layout().layer(*editor.LAYERS["AN"])).insert(B(-6000, -6000, 1000, 6000))
                self.ed.refresh()
                for part in (hooks.steer, hooks.corner, hooks.vertex):
                    part.on = on
                    self.addCleanup(setattr, part, "on", True)
                self.ed.guard.vetoed = False
                self.clicks(tool, *places)
                gui.settle()
                drawn.append((self.shapes(), self.ed.guard.vetoed))
                self.doCleanups()
            with self.subTest(tool=tool):
                self.assertTrue((drawn[0][0] ^ drawn[1][0]).is_empty())
                self.assertFalse(drawn[0][1])
                self.assertGreater(drawn[0][0].bbox().right, 5900)

    METAL = B(0, 0, 2600, 14000)  # As wide as the metal of a device, for a wire of 1.8 µm.
    AIMS = dict(left=900, center=1300, right=1700)
    FREE = B(14000, -9000, 20000, -3000)

    def join(self, width):
        """The scene of #393: a wire from the right has to go up into metal that is wider."""
        self.start("M1", [], angle="ortho")
        editor.put(self.top, "A", {"M1": R(self.METAL) + R(self.FREE)})
        for key, value in (("edit-grid", "0.05"), ("edit-path-width", "1.8")):
            self.view.set_config(key, value)
        self.ed.refresh()
        gui.settle()
        self.old = self.shapes()
        self.look = pya.DBox(1.3 - width / 2, -.36 * width, 1.3 + width / 2, .36 * width)

    def wire(self, aim, how):
        """Where the wire goes up, for a click up to six pixels beside the aim."""
        self.view.zoom_box(pya.DBox(-12, -14, 24, 14))
        self.mode("path")
        self.mouse(17, -5)
        self.view.zoom_box(self.look)
        gui.settle()
        at = aim / 1000 + self.off(), .5 + self.off()
        if how == "ctrl":
            gui.ctrl(self.canvas, True)
        if how == "ctrl":
            # Some of these places are refused, so look at the wire on display.
            self.mouse(*at, click=False)
            found = self.end().x
            gui.ctrl(self.canvas, False)
            self.key(qt.Key_Escape)
            return found, at
        self.mouse(*at)
        self.key(qt.Key_Return)
        gui.settle()
        drawn = [s.polygon.bbox() for s in self.top.shapes(self.index).each() if s.is_path() or s.is_polygon()]
        found = next((b.left + 900 for b in drawn if b.width() > 9000), None)
        self.key(qt.Key_Escape)
        if not (self.shapes() ^ self.old).is_empty() or drawn:
            window.cm_undo()
            gui.settle()
        panel.tick()
        return found, at

    def test_sides(self):
        """Both sides and the center of the metal can be reached, and Ctrl reaches every other place."""
        rates = {}
        for width, how in ((14, "snap"), (28, "snap"), (14, "ctrl")):
            self.rng = random.Random(f"{width} {how}")
            self.join(width)
            for name, aim in self.AIMS.items():
                good, misses = 0, []
                for _ in range(COUNT):
                    found, at = self.wire(aim, how)
                    pixel = landmarks.pixel_size(self.ed) * 1000
                    hit = found is not None and (found == aim if how == "snap" else abs(found - at[0] * 1000) <= 25 + pixel)
                    good += hit
                    if not hit:
                        misses.append((found, round(at[0] * 1000)))
                rates[width, how, name] = good
                print(f"RATE join {name} ({how}, {400 / pixel:.0f} px to the center): {good}/{COUNT} {misses[:3]}", flush=True)
            self.doCleanups()
        # Too small on the screen to tell them apart: the center. Closer up, every place can be reached.
        self.rng = random.Random(1)
        self.join(90)
        for name, aim in self.AIMS.items():
            self.assertEqual(self.wire(aim, "snap")[0], 1300, name)
            self.assertLess(.4 / landmarks.pixel_size(self.ed), 6)
        for key, good in rates.items():
            with self.subTest(case=key):
                self.assertGreaterEqual(good, GOAL * COUNT)

    def test_lines(self):
        """The same for a wire that moves and for a side of a Box, in line with metal above."""
        self.rng = random.Random(393)
        for tool, aims in (("move", self.AIMS), ("box", dict(left=0, right=2600))):
            self.start("M1", [], angle="ortho")
            editor.put(self.top, "A", {"M1": R(self.METAL)})
            editor.put(self.top, "B", {"M1": R(B(-10900, -14000, -9100, -9000))})
            self.view.set_config("edit-grid", "0.05")
            self.ed.refresh()
            self.view.zoom_box(pya.DBox(-14, -14, 14, 4))
            gui.settle()
            self.old = self.shapes()
            for name, aim in aims.items():
                good, misses = 0, []
                for _ in range(COUNT):
                    x = aim / 1000 + self.off()
                    if tool == "move":
                        self.mode("select")
                        self.mouse(-10, -10)
                        self.mode("move")
                        self.mouse(-10, -10)
                        self.mouse(x, -6.3)
                        found = max(p.bbox().center().x for p in self.shapes().each() if p.bbox().width() == 1800)
                    else:
                        self.mode("box")
                        self.mouse(-6, -13)
                        self.mouse(x, -6.3)
                        found = next((p.bbox().right for p in self.shapes().each() if p.bbox().left == -6000), None)
                    good += found == aim
                    if found != aim:
                        misses.append((found, round(x * 1000), panel.status.text[:90]))
                    self.key(qt.Key_Escape)
                    window.cm_undo()
                    gui.settle()
                    panel.tick()
                    self.assertTrue((self.shapes() ^ self.old).is_empty())
                print(f"RATE {tool} {name}: {good}/{COUNT} {misses[:3]}", flush=True)
                with self.subTest(tool=tool, aim=name):
                    self.assertGreaterEqual(good, GOAL * COUNT)
            self.doCleanups()

    @shards.split
    def test_rates(self):
        rates, times, misses = {}, [], defaultdict(list)
        cases = (("path_beside", [BELOW]), ("path_clicked_bend", [BELOW]), ("box", [RIGHT]), ("polygon", [RIGHT]), ("move", [RIGHT]),
                 ("move_corner", [RIGHT, ABOVE]), ("partial", [RIGHT]))
        for layer, (name, peers) in shards.part([(layer, case) for layer in LAYERS for case in cases]):
            self.rng = random.Random(f"{layer} {name}")
            self.begin(layer, peers)
            exact, legal, clock = 0, 0, time.time()
            old = {f.rule for f in editor.snapshot(self.top, None).report(True)}
            for _ in range(COUNT):
                self.ed.guard.vetoed = False
                begun = time.process_time()
                getattr(self, name)()
                gui.settle()
                times.append(time.process_time() - begun)
                refused = self.ed.guard.vetoed
                changed = not (self.shapes() ^ self.old).is_empty()
                faults = [f.rule for f in editor.snapshot(self.top, None).report(True)
                          if f.rule not in old | {"OPEN"}]
                gaps = self.gaps(peers)
                legal += changed and not refused and not faults
                good = changed and all(g == self.space for g in gaps)
                exact += good
                if not good:
                    misses[layer, name].append((gaps, refused, faults, panel.status.text[:90]))
                self.key(qt.Key_Escape)
                if changed:
                    window.cm_undo()
                    gui.settle()
                self.assertTrue((self.shapes() ^ self.old).is_empty(), (layer, name))
                panel.tick()
            rates[layer, name] = legal, exact
            print(f"RATE {layer} {name}: {"(below the goal, open) " if (layer, name) in OPEN else ""}legal {legal}/{COUNT}, exact {exact}/{COUNT}, {time.time() - clock:.0f} s", flush=True)
            for miss in misses[layer, name][:3]:
                print("  MISS", miss)
            self.doCleanups()
        for (layer, name), (legal, exact) in rates.items():
            if (layer, name) not in OPEN:
                with self.subTest(layer=layer, operation=name):
                    self.assertGreaterEqual(min(legal, exact), GOAL * COUNT)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(os.environ.get("PENGUIN_RATE_TESTS", "test_sides test_lines test_rates test_gate_across_active").split(), SnapRate)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Snap rate failed")
