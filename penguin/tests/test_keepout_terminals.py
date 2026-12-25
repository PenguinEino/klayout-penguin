# SPDX-License-Identifier: GPL-3.0-or-later
"""#294 From a terminal every place around it leads to a legal wire.

The owner tried to leave the terminals of M7 in a NAND at a slant or a little to
the side. The wire was red with "M1.S1 notch 1.25 < 1.4 · No verified snap" over
and over. Real mouse clicks (synthetic Qt events) in the default mode.
"""
# penguin: default mode
from collections import Counter
import os
from pathlib import Path
import random
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import main, panel, qt
from test_draw_nand import Nand

STARTS = "M7.BG", "M7.S", "M7.D", "M7.G", "M2.BG", "M2.S"
HOVERS, CLICKS = 60, 8


class FromTerminals(Nand):
    def test_draw(self):
        self.rng, self.failed = random.Random(294), 0
        self.wires()
        self.around("wired")
        self.assertEqual(self.failed, 0)

    def devices(self):
        super().devices()
        # Without any wire, as when the owner began.
        self.around("bare")
        self.zoom(-42, -20, 95, 62)

    def around(self, name):
        hooks = panel.stock_preview
        count, took = Counter(), []
        for label in STARTS:
            at = self.at(label)
            self.zoom(at.x - 14, at.y - 11, at.x + 14, at.y + 11)
            self.tool("path", "M1", 1.8)
            self.click(at.x, at.y)
            places = [(at.x + self.rng.uniform(-7, 7), at.y + self.rng.uniform(-5, 5)) for _ in range(HOVERS)]
            for x, y in places:
                begun = time.process_time()
                self.hover(x, y)
                took.append(time.process_time() - begun)
                count["hover"] += 1
                if hooks.faults:
                    print("RED", name, label, (round(x - at.x, 2), round(y - at.y, 2)), panel.status.text[:200])
                    count["red"] += 1
            self.key(qt.Key_Escape)
            for x, y in places[:CLICKS]:
                old = self.revision
                known = {str(v) for v in panel.require().issues}
                self.tool("path", "M1", 1.8)
                self.click(at.x, at.y)
                self.click(x, y, double=True)
                self.ready()
                count["click"] += 1
                new = [v for v in panel.require().issues if v.rule not in ("OPEN", "UNKNOWN") and str(v) not in known]
                if new or self.ed.guard.vetoed:
                    print("BAD", name, label, (round(x - at.x, 2), round(y - at.y, 2)), panel.status.text[:200], new[:1])
                    count["bad"] += 1
                self.key(qt.Key_Escape)
                if self.revision != old:
                    self.menu("cm_undo")
                    self.ready()
                self.assertEqual(self.revision, old)
        took.sort()
        print(f"RATE from terminals, {name}: red {count['red']}/{count['hover']}, refused or illegal "
              f"{count['bad']}/{count['click']}, hover CPU p50 {statistics.median(took)*1000:.0f} ms, "
              f"p95 {took[int(len(took)*.95)]*1000:.0f} ms", flush=True)
        if os.environ.get("PENGUIN_RESULTS"):
            self.shot(name)
        self.failed += count["red"] + count["bad"]


if __name__ == "__main__":
    main(FromTerminals)
