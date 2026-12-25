# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""The scenes of docs/spec.md for Path, Box and Polygon: where the pointer is, where the drawing goes, which marks tell why.

The same table as test_snap_scenes, with the same values: 8 pixels to pull, 12 to hold, 6 between
two places. Synthetic Qt events, offscreen.
"""
from pathlib import Path
import random
import sys
import traceback
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_snap_scenes as scenes
from test_snap_scenes import marks
from test_path_keepout import B, P, WIDTH, gui, hooks, panel, pya, qt

WALL = B(2000, -8000, 8000, 12000)  # Another net.
PAD = B(-20000, -1500, -14000, 1500)  # Narrow metal of the first net, 3 µm high.
SIDE = .6  # x of the right side of a Box at the minimum spacing.
WIRE = -.4  # x of the center of a wire of 2 µm there.


class Spy(pya.EditorHooks):
    def create_shape(self, shape, view_trans):
        self.polygon = pya.Polygon(list(shape.polygon.each_point_hull()), True)
        self.path = list(shape.path.each_point()) if shape.is_path() else None


spy = Spy()
spy.register("penguin.test.drawing-scenes")


class DrawingScenes(scenes.Scenes):
    def begin(self, *peers, own=PAD, angle="ortho", layer="M1"):
        super().begin(peers, layer, own)
        self.view.set_config("edit-connect-angle-mode", angle)
        gui.settle()

    def go(self, x, y, dx=0, dy=0):
        """Hover at a place in µm and so many pixels beside it."""
        self.mouse(x + dx * self.px, y + dy * self.px, click=False)

    def corner(self, x, y, dx=0, dy=0):
        """The corner of a Box that started at (-8, -6), or the end of a Path."""
        self.go(x, y, dx, dy)
        if spy.path:
            p = hooks.steer.result.path if hooks.steer.result else None
            p = list(p.each_point())[-1] if p else spy.path[-1]
            return p.x / 1000, p.y / 1000
        box = spy.polygon.bbox()
        self.assertEqual((box.left, box.bottom), (-8000, -6000), "the first corner has moved")
        return box.right / 1000, box.top / 1000

    def rows(self, away, rows):
        for name, x, y, dx, dy, place, seen in rows:
            with self.subTest(name):
                self.go(*away)  # From somewhere without a snap.
                self.assertEqual(marks(), "", panel.status.text)
                now = self.corner(x, y, dx, dy)
                for got, want, raw in zip(now, place, (x + dx * self.px, y + dy * self.px)):
                    if want is None:
                        self.assertLessEqual(abs(got - raw), .076, panel.status.text)
                    else:
                        self.assertEqual(got, want, panel.status.text)
                self.assertEqual(marks(), seen, panel.status.text)
                self.assertFalse(self.red(), panel.status.text)

    PEER = B(-13000, 2000, -10000, 5000)  # Center (-11.5, 3.5).

    def test_box(self):
        self.begin(WALL, self.PEER)
        self.mode("box")
        self.mouse(-8, -6)
        self.rows((-4, -1), (
            ("in front of the border", SIDE, 1, -6, 0, (SIDE, None), "1.4"),
            ("exactly", SIDE, 1, 0, 0, (SIDE, None), "1.4"),
            ("in the gray area", SIDE, 1, 8, 0, (SIDE, None), "1.4"),
            ("deep in it", 1.6, 1, 0, 0, (SIDE, None), "1.4"),
            ("too far away", SIDE, 1, -10, 0, (None, None), ""),
            ("in line with a side", -3, 5, 0, 5, (None, 5), "-"),
            ("in line with a center", -3, 3.5, 0, 5, (None, 3.5), "- o"),
            ("nothing", -3, 5, 0, 10, (None, None), ""),
            ("border and side", SIDE, 5, -5, 5, (SIDE, 5), "- 1.4"),
            ("wall and side", SIDE, 5, 6, 5, (SIDE, 5), "- 1.4"),
        ))

    def test_box_holds(self):
        self.begin(WALL, self.PEER)
        self.mode("box")
        self.mouse(-8, -6)
        for sign in (-1, 1):
            for far, holds in ((0, False), (2, True), (10, True), (14, False), (10, False)):
                got = self.corner(-3, 5, 0, sign * far)[1] if far else self.corner(-3, 0)[1]
                self.assertEqual(got == 5, holds, (sign, far))
        for far, holds in ((2, True), (10, True), (14, False), (10, False)):
            self.assertEqual(self.corner(SIDE, 1, -far)[0] == SIDE, holds, far)

    def test_box_nearest(self):
        """In front of the wall the closer one wins. Less than 6 pixels before the border a line is not there."""
        for apart, line in ((14, True), (4, False)):
            self.begin(WALL)
            edge = round((SIDE - apart * self.px) / .05) * .05
            self.doCleanups()
            self.begin(WALL, B(round(edge * 1000) - 1800, 14000, round(edge * 1000), 16500))
            self.mode("box")
            self.mouse(-8, -6)
            with self.subTest(apart=apart):
                self.go(-4, -1)
                self.assertEqual(self.corner(SIDE, 1, -1)[0], SIDE)
                self.go(-4, -1)
                self.assertEqual(self.corner(edge, 1)[0], round(edge, 3) if line else SIDE, panel.status.text)
                self.assertEqual(marks(), "|" if line else "1.4")
            self.doCleanups()

    def test_path(self):
        self.begin(WALL)
        self.mode("path")
        self.mouse(-17, 0)
        self.rows((-10, 4.5), (
            ("beside the wall", WIRE, 5, -6, 0, (WIRE, None), "1.4"),
            ("from the gray area", WIRE, 5, 6, 0, (WIRE, None), "1.4"),
            ("too far away", WIRE, 5, -10, 0, (None, None), ""),
            ("straight on", -4, 0, 0, 5, (None, 0), ""),
            ("not straight", -4, 0, 0, 14, (None, None), ""),
        ))
        for far, holds in ((2, True), (10, True), (14, False), (10, False)):
            self.assertEqual(self.corner(-4, 0, 0, far)[1] == 0, holds, far)

    def test_path_start(self):
        """Anywhere in a narrow wire the nearest of its center line and its two sides."""
        self.begin(WALL, own=PAD)
        self.mode("path")
        for y, at in ((0.1, 0), (-.1, 0), (.4, .5), (1.4, .5), (-1.3, -.5)):
            with self.subTest(y):
                self.go(-17, 6)
                self.go(-17, y)
                self.assertEqual(panel.tracking.selected.point.y / 1000, at, panel.status.text)

    def test_polygon(self):
        self.begin(WALL, self.PEER, angle="any")
        self.mode("polygon")
        for p in ((-12, -12), (-4, -12), (-4, -9)):
            self.mouse(*p)
        first, last = P(-12000, -12000), P(-4000, -9000)

        def vertex(x, y, dx=0, dy=0):
            self.go(x, y, dx, dy)
            hull = list(spy.polygon.each_point_hull())
            self.assertIn(first, hull)
            self.assertIn(last, hull)
            return next((p.x / 1000, p.y / 1000) for p in hull if p not in (first, last, P(-4000, -12000)))

        for name, x, y, dx, dy, place, seen in (
                ("border", SIDE, 1, -6, 0, (SIDE, None), ""),
                ("gray area", SIDE, 1, 6, 0, (SIDE, None), ""),
                ("nothing", SIDE, 1, -10, 0, (None, None), ""),
                ("side of a neighbor", -2, 5, 0, 5, (None, 5), "- o"),
                ("center of a neighbor", -2, 3.5, 0, 5, (None, 3.5), "- o o"),
                ("row of the last click", -1, -9, 0, 5, (None, -9), ""),
                ("column of the first click", -12, -5, 5, 0, (-12, None), "o o |"),
                ("both", -12, -9, 5, 5, (-12, -9), "o o |")):
            with self.subTest(name):
                vertex(-9, -3)
                self.assertEqual(marks(), "", panel.status.text)
                now = vertex(x, y, dx, dy)
                for got, want, raw in zip(now, place, (x + dx * self.px, y + dy * self.px)):
                    if want is None:
                        self.assertLessEqual(abs(got - raw), .076, (now, panel.status.text))
                    else:
                        self.assertEqual(got, want, panel.status.text)
                if name not in ("border", "gray area"):
                    self.assertEqual(marks(), seen, panel.status.text)

    def test_stays_on_its_side(self):
        """Between two other nets the drawing stops in front of the first one, and never behind the second.

        The edges alone would fit behind both, but the drawing would then cover them.
        """
        left, right = B(-3300, 20000, -700, 36000), B(700, 20000, 3300, 36000)
        for tool, clicks in (("box", ((-8.3, 14.7),)), ("polygon", ((-5.3, 14.7), (-8.3, 14.7), (-8.3, 28))),
                             # No single corner closes this one.
                             ("polygon", ((-8.3, 14.7), (-5.3, 14.7), (-5.3, 28)))):
            self.begin(left, right, own=B(-30000, -30000, -28000, -28000))
            self.view.zoom_box(pya.DBox(-20, 5, 20, 45))
            gui.settle()
            for x in (-.6, -.3, 0, .3, .5, .6):
                with self.subTest(tool, clicks=len(clicks), x=x):
                    self.mode(tool)
                    for p in clicks:
                        self.mouse(*p)
                    self.go(-7, 25)
                    self.go(x, 28)
                    box = spy.polygon.bbox()
                    self.assertEqual((box.left, box.bottom, box.right), (-8300, 14700, -4700), panel.status.text)
                    self.assertFalse(hooks.faults, panel.status.text)
                    self.key(qt.Key_Escape)
            self.doCleanups()

    def test_around_a_block(self):
        """An outline that already covers a block can still stop at a wall beside the pointer. More corners follow."""
        block = B(-9000, -3000, -6000, 4000)
        self.begin(WALL, block)
        self.mode("polygon")
        for p in ((-3, -10), (-12, -10), (-12, 7)):
            self.mouse(*p)
        self.go(SIDE + .4, 7)
        self.assertEqual(spy.polygon.bbox().right / 1000, SIDE, panel.status.text)
        self.assertTrue(block.inside(spy.polygon.bbox()))

    def test_reason(self):
        """A device off the grid is no reason if the spacing is wrong as well."""
        for tool in ("polygon", "box"):
            self.begin(B(0, 3970, 3000, 12000), B(-9000, 3970, -6000, 12000), own=B(-30000, -30000, -28000, -28000))
            self.mode(tool)
            gui.ctrl(self.canvas, True)  # No snap
            for p in ((-4.95, 0), (1.5, 0), (1.5, 8)) if tool == "polygon" else ((-4.95, 0), (1.5, 8)):
                self.mouse(*p)
            if tool == "polygon":
                self.key(qt.Key_Return)
            with self.subTest(tool):
                self.assertIn("Rejected · M1.S1 space 1.05 < 1.4", panel.status.text)
            gui.ctrl(self.canvas, False)
            self.doCleanups()

    def test_nothing_fails_unseen(self):
        """An error in a snap only turns it off, with a text in the dock. Random drawings must never get there."""
        failed, say, count = [], panel.say, 0

        def listen(*args, **options):
            if sys.exc_info()[0]:
                failed.append((scene, traceback.format_exc()))
            return say(*args, **options)

        panel.say = listen
        self.addCleanup(setattr, panel, "say", say)
        rng = random.Random(12)
        WIDTH["GC"] = 2000
        metal = [WALL, self.PEER, B(-9000, -13000, -3000, -10000)]
        for layer in ("M1", "M2", "GC"):
            for angle in ("any", "ortho", "diagonal"):
                self.begin(*metal, layer=layer, angle=angle)

                def spot():
                    box = rng.choice([PAD, *metal])
                    x, y = rng.choice((box.left, box.center().x, box.right)), rng.choice((box.bottom, box.center().y, box.top))
                    return x / 1000 + rng.gauss(0, 1.5), y / 1000 + rng.gauss(0, 1.5)

                for tool in ("path", "box", "polygon") * 2:
                    scene = layer, angle, tool
                    self.mode(tool)
                    for _ in range(2 if tool == "box" else 5):
                        x, y = spot()
                        for _ in range(2):
                            scene += ((round(x, 3), round(y, 3)),)
                            self.mouse(x, y, click=False)
                            count += 1
                            x, y = x + rng.gauss(0, .15), y + rng.gauss(0, .15)
                        self.mouse(x, y)
                    self.key(qt.Key_Escape)
                self.doCleanups()
                panel.say = listen
        panel.say = say
        print(f"RATE drawings: {count} motions, {len(failed)} errors")
        self.assertFalse(failed, "\n".join(map(str, failed[0])) if failed else "")

    def test_ctrl(self):
        self.begin(WALL, self.PEER)
        self.mode("box")
        self.mouse(-8, -6)
        self.assertEqual(self.corner(-3, 5, 0, 5)[1], 5)
        gui.ctrl(self.canvas, True)
        self.assertEqual(marks(), "")
        self.assertNotEqual(self.corner(-3, 5, 0, 5)[1], 5)
        gui.ctrl(self.canvas, False)
        self.assertEqual(self.corner(-3, 5, 0, 5)[1], 5)


if __name__ == "__main__":
    names = [n for n in vars(DrawingScenes) if n.startswith("test_")]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, DrawingScenes)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Drawing scenes failed")
