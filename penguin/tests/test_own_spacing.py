# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#445 The Path keeps the minimum spacing to its own earlier parts, like to the metal of another net.

Real mouse events (synthetic Qt events, offscreen), from all four sides. The unmodified official deck judges the
shown wires, and the same wires with their last part one grid step closer.
"""
from pathlib import Path
import os
import sys
import tempfile
import unittest

import pya
from penguin import own_wire, path_grid, path_keepout, stock_click

sys.path.insert(0, str(Path(__file__).resolve().parent))
from real_keys import CONTROL, SHIFT, press
from test_gate_trim import official
from test_path_turn import BACK, ENTER, SIZES, START, STEP, TURNS, B, P, R, Turn, gui, hooks, marks, panel, qt

window = gui.window
UNDO, REDO = ("Z", CONTROL), ("Z", CONTROL | SHIFT)


def shapes(w, s):
    """name -> (clicks, pointer, the end of the wire, the way in which its last part would come too close).

    All of them begin at START on y = 0. The pointer is in the gap in front of the earlier part.
    """
    h, e = w / 2, w / 2 + s
    far = 2 * w + s  # Room for one more leg inside.
    return {
        "against the first part": ([(4, 0), (4, 9), (-4, 9)], (-4, h + .3 * s), (-4, e), (0, -1)),
        "beside the first part": ([(4, 0), (4, w + s)], (-6, w + .5 * s), (-6, w + s), (0, -1)),
        "against the part before the last": ([(8, 0), (8, 14), (8 - 2 * far, 14), (8 - 2 * far, 14 - w - s)],
                                             (8 - h - .3 * s, 14 - w - s), (8 - e, 14 - w - s), (1, 0)),
        "in a spiral": ([(12, 0), (12, 14), (12 - 2 * far, 14), (12 - 2 * far, w + s), (12 - w - s, w + s)],
                        (12 - w - s, 14 - h - .3 * s), (12 - w - s, 14 - e), (0, 1)),
    }


WAYS = list(zip(TURNS, (1, -1, 1, -1), ("any", "ortho", "ortho", "any")))  # (turn, to which side it bends, angles)


def steps(w, s):
    """Heights of a step. A click closer than half a width to the last one makes no legal end."""
    return {"small": max(1, w / 2 + .1), "the width": w, "the spacing": s, "nearly both": w + s - .1}


class OwnSpacing(Turn):
    def draw(self, layer, clicks, turn=pya.Trans(), angle="any", side=1):
        self.begin(layer, [], turn, angle)
        for x, y in clicks:
            self.at(x, side * y)
            self.at(x, side * y, True)

    def leave(self):
        for _ in range(6):
            press(int(qt.Key_Escape))
        self.doCleanups()

    def last(self):
        return self.points()[-1]

    def past(self):
        return isinstance(hooks.steer.area, path_keepout.Past)

    def test_official(self):
        """The wire stops at exactly the spacing. One grid step further, every one of them breaks the rule."""
        fine, close, stairs = [], [], []

        def add(out, layer, points):
            place = pya.Trans(60000 * (len(out) % 10), 60000 * (len(out) // 10))
            path = pya.Path(points, SIZES[layer][0])
            out.append((layer, path.polygon().transformed(place)))

        for layer, (width, space) in SIZES.items():
            for name, (clicks, pointer, end, way) in shapes(width / 1000, space / 1000).items():
                for turn, side, angle in WAYS:
                    with self.subTest(layer=layer, name=name, turn=str(turn), side=side, angle=angle):
                        self.draw(layer, clicks, turn, angle, side)
                        self.at(pointer[0], side * pointer[1])
                        points = self.points()
                        self.assertEqual(points, [START, *(P(round(x * 1000), round(side * y * 1000)) for x, y in clicks),
                                                  P(round(end[0] * 1000), round(side * end[1] * 1000))], panel.status.text)
                        self.assertFalse(self.red())
                        self.assertIn(f"{space / 1000:g}", marks().split())
                        add(fine, layer, points)
                        by, d = pya.Vector(way[0] * STEP, side * way[1] * STEP), points[-1] - points[-2]
                        points[-1] += by
                        if d.vprod(by):
                            points[-2] += by  # The whole part runs beside the other one.
                        add(close, layer, points)
                    self.leave()
            for name, high in steps(width / 1000, space / 1000).items():
                for side, angle in ((1, "any"), (-1, "ortho")):
                    with self.subTest(layer=layer, name=name, side=side):
                        # Up, on, up, on: no part faces an earlier one, however small the steps are.
                        self.draw(layer, [(-4, 0), (-4, high), (2, high), (2, 2 * high)], angle=angle, side=side)
                        self.at(9, side * 2 * high)
                        points = self.points()
                        self.assertEqual(points[-1], P(9000, round(side * 2000 * high)), panel.status.text)
                        self.assertFalse(self.red())
                        self.assertEqual(marks(), "")
                        add(stairs, layer, points)
                    self.leave()
        for out, wrong in ((fine, False), (stairs, False), (close, True)):
            for layer in SIZES:
                with self.subTest(layer=layer, closer=wrong):
                    mine = [(i % 10, i // 10) for i, item in enumerate(out) if item[0] == layer]
                    found = self.official([item for item in out if item[0] == layer])
                    broken = {at for rule, at in found if rule == layer + ".S1"}
                    self.assertEqual(broken, set(mine) if wrong else set())
                    if layer != "GC" and not wrong:  # A gate alone has no contact.
                        self.assertEqual(found, [])
        print(f"RATE official: {len(fine)} wires at the exact spacing, {len(stairs)} with small steps")

    def test_slanted(self):
        """The same against an earlier part at 45°."""
        fine, close = [], []
        for layer, (width, space) in SIZES.items():
            for turn in TURNS:
                with self.subTest(layer=layer, turn=str(turn)):
                    self.draw(layer, [(-8, 0), (4, 12), (14, 12), (14, 3)], turn)
                    half, gap = width / 2000, space / 1000
                    border = half - 5 + (half + gap) * 2 ** .5  # A corner of its end comes to the part at 45°.
                    for x in (border + half - .1, border - .3):
                        self.at(x, 3)
                    points = self.points()
                    self.assertEqual(points, [START, P(-8000, 0), P(4000, 12000), P(14000, 12000), P(14000, 3000),
                                              P(points[-1].x, 3000)])
                    self.assertFalse(self.red())
                    place = pya.Trans(60000 * len(fine), 0)
                    fine.append((layer, self.result().transformed(place)))
                    points[-1] += pya.Vector(-STEP, 0)
                    metal, _ = path_grid.polygon_with_widths(pya.Path(points, width), STEP, width)
                    close.append((layer, metal.transformed(place)))
                self.leave()
        for out, wrong in ((fine, 0), (close, 1)):
            found = self.official(out)
            broken = {at[0] for rule, at in found if rule.endswith(".S1")}
            self.assertEqual(broken, set(range(len(out))) if wrong else set())

    def test_low_loop(self):
        """The click that closes a loop of the lowest legal height is refused if the loop is one step too narrow."""
        fine, close = [], []
        for layer, (width, space) in SIZES.items():
            for turn, side, angle in WAYS:
                self.draw(layer, [(4, 0)], turn, angle, side)
                self.at(4, side * 6)
                for out, inside in ((fine, space), (close, space - STEP)):
                    with self.subTest(layer=layer, turn=str(turn), side=side, angle=angle, inside=inside):
                        x, y = 4000 - width - inside, side * (width + space)
                        path = pya.Path([START, P(4000, 0), P(4000, y), P(x, y), P(x, 0)], width)
                        *before, _ = path.each_point()
                        for points, legal in ((before, True), (list(path.each_point()), out is fine)):
                            fault = stock_click.fixed(hooks, "path", pya.Path([turn * p for p in points], width))
                            self.assertEqual(fault and fault.rule, None if legal else layer + ".S1")
                        metal, = R(path.polygon()).merged().each()
                        out.append((layer, metal.transformed(pya.Trans(60000 * (len(out) % 10), 60000 * (len(out) // 10)))))
                self.leave()
        for out, wrong in ((fine, False), (close, True)):
            with self.subTest(narrow=wrong):
                broken = {at for rule, at in self.official(out) if rule.endswith(".S1")}
                self.assertEqual(broken, {(i % 10, i // 10) for i in range(len(out))} if wrong else set())

    def result(self):
        return hooks.steer.result.polygon.transformed(self.turn.inverted())

    def test_joins(self):
        """With the pointer in its own metal, the wire goes there as before. With Ctrl it goes anywhere."""
        for layer, (width, space) in SIZES.items():
            half = width / 2000
            for angle in ("any", "ortho"):
                with self.subTest(layer=layer, angle=angle):
                    self.draw(layer, [(4, 0), (4, 9), (-4, 9)], angle=angle)
                    for y in (half - .1, 0, .1 - half):
                        self.at(-4, y)
                        self.assertLessEqual(abs(self.last().y), width // 2)
                        self.assertFalse(self.red())
                    self.at(-4, half + .1)
                    self.assertEqual(self.last(), P(-4000, width // 2 + space))
                    self.mouse(-4, half + .3, click=False, mods=qt.ControlModifier)
                    self.assertEqual(self.last(), P(-4000, round(half * 1000) + 300))
                self.leave()

    def test_display(self):
        """The gap around the earlier parts is gray, their metal is not, and nothing is gray ahead of a bend."""
        self.draw("M1", [(4, 0), (4, 9), (-4, 9)])
        self.at(-4, 5)
        self.assertTrue(self.past())
        window_box, lit = hooks.steer.lit()

        def gray(x, y):
            p = P(round(x * 1000), round(y * 1000))
            return (lit & R(B(p, p).enlarged(10))).is_empty()

        for x, y in ((-4, 1.5), (0, 2.2), (2.5, 5), (2, 2)):
            self.assertTrue(gray(x, y), (x, y))
        for x, y in ((-4, 0), (4, 5), (0, 2.4), (1.6, 5), (6.4, 5), (6, 8.5), (-4, 6), (-6, 7.5)):
            self.assertFalse(gray(x, y), (x, y))

    def test_backspace(self):
        """A part that is taken back no longer counts, and one that comes again does."""
        self.draw("M1", [(4, 0), (4, 9), (-4, 9)])
        for _ in range(2):
            self.at(-4, 1.5)
            self.assertEqual(self.last(), P(-4000, 2300))
            press(BACK)
            press(BACK)
            self.at(4, 5)
            self.assertFalse(self.past())
            self.at(4, 9)
            self.at(4, 9, True)
            self.at(-4, 9)
            self.at(-4, 9, True)

    def test_layers(self):
        """Behind a via, the parts of the same layer count and those of the other one do not."""
        self.draw("M1", [])
        self.via(0, 0, "via_up")
        self.assertEqual(hooks.layer, "M2", panel.status.text)
        self.at(-8, 0)
        self.assertEqual(self.last().y, 0)  # Above the wire on M1.
        self.at(0, 9)
        self.assertFalse(self.past())
        self.at(0, 9, True)
        self.via(-6, 9, "via_down")
        self.assertEqual(hooks.layer, "M1", panel.status.text)
        self.at(-6, 1.5)
        self.assertEqual(self.points(), [P(-6000, 9000), P(-6000, 2300)])
        self.assertEqual(marks(), "1.4")
        self.at(-6, 0)
        self.assertEqual(self.last(), P(-6000, 0))  # It joins.
        self.at(-6, 1.5)
        self.at(-6, 1.5, True)
        press(ENTER)
        gui.settle()
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        folder = Path(tempfile.mkdtemp(dir=os.environ.get("PENGUIN_RESULTS")))
        codes = official(self.top, folder)
        self.assertFalse({c for c in codes if c.startswith(("M1", "M2", "V1"))}, codes)

    def test_layers_again(self):
        """Undo of a via and Redo, or another via instead, leave the parts that are there, and no others."""
        self.draw("M1", [])
        self.via(0, 0, "via_up")
        self.at(0, 9, True)
        self.via(-6, 9, "via_down")
        for again in ("redo", "place"):
            press(*UNDO)
            self.assertEqual(hooks.layer, "M2", panel.status.text)
            self.at(-6, 1.5)
            self.assertFalse(self.past())
            if again == "redo":
                press(*REDO)
            else:  # The via is at the pointer again.
                self.at(-7, 9, True)
                panel.tick()
            self.assertEqual(hooks.layer, "M1", panel.status.text)
            x = -6 if again == "redo" else -7
            self.at(x, 1.5)
            self.assertEqual(self.points(), [P(x * 1000, 9000), P(x * 1000, 2300)])
            self.assertEqual(marks(), "1.4")
        for _ in range(3):  # This via, the corner on M2 and the first via.
            press(*UNDO)
        self.assertEqual(hooks.layer, "M1", panel.status.text)
        self.at(0, 9)
        self.assertFalse(self.past())

    def test_next_wire(self):
        """A finished wire is plain metal of the net again, also when the next one begins with a via."""
        for first in ("click", "via"):
            with self.subTest(first=first):
                self.draw("M1", [])
                self.via(0, 0, "via_up")
                self.at(0, 9)
                self.at(0, 9, True)
                press(ENTER)
                gui.settle()
                self.assertEqual((len(self.ed.top.shapes(self.index)) > 1, hooks.layer), (True, "M2"), panel.status.text)
                if first == "click":
                    self.at(0, 6, True)
                    self.at(-6, 6)
                    self.at(-6, 6, True)
                    self.via(-9, 6, "via_down")
                    self.at(-9, 9)
                    self.assertEqual(len(hooks.steer.before), 3)
                    self.assertFalse(self.past())
                else:
                    self.via(0, 6, "via_down")
                    self.at(-6, 6)
                    self.assertEqual(len(hooks.steer.before), 3)
                    self.assertFalse(self.past())
            self.leave()

    def via(self, x, y, action):
        self.at(x, y)
        window.menu().action("@secrets." + action).trigger()
        gui.settle()
        self.at(x, y, True)
        panel.tick()

    def test_corners(self):
        """The straight parts of a wire. Points on the way do not divide them."""
        path = [P(0, 0), P(1, 0), P(1, 0), P(5, 0), P(3, 0), P(3, 4)]
        self.assertEqual(own_wire.corners(path), [P(0, 0), P(5, 0), P(3, 0), P(3, 4)])
        self.assertEqual(own_wire.corners(path[:1]), path[:1])


if __name__ == "__main__":
    names = [n for n in vars(OwnSpacing) if n.startswith("test_")]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, OwnSpacing)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Own spacing failed")
