# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""The scenes of docs/spec.md as a table: where the pointer is, where the shape snaps, and which marks tell why.

Real mouse events (synthetic Qt events, offscreen). Distances to a place are in pixels, so the
values of the specification show: 8 to pull, 12 to hold, 6 between two places.
"""
from pathlib import Path
import sys
import time
import unittest
from unittest import mock

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_keepout as base
from test_path_keepout import B, P, R, editor, gui, hooks, panel, qt, window
from penguin import alignment, landmarks, snap_marks, stock_move

WALL = B(2000, -8000, 8000, 12000)  # Another net.
OWN = B(-20000, -4000, -17000, -1000)  # What moves, with its center at (-18.5, -2.5).
STOP = (WALL.left - 1400 - OWN.right) / 1000  # The displacement at the minimum spacing.


def marks():
    """The visible reasons, as text: 1.4 is a dimension, o a circle, | and - are lines."""
    found = []
    for m in hooks.guides:
        if m._destroyed():
            continue
        if type(m) is snap_marks.Gap:
            found.append(m.value)
        elif type(m) is snap_marks.Node:
            found.append("o")
        elif type(m) is snap_marks.Through:
            found.append("-" if abs(m.edge.dy()) < 1e-9 else "|" if abs(m.edge.dx()) < 1e-9 else "/")
    return " ".join(sorted(found))


def shown():
    return [m for m in hooks.guides if not m._destroyed() and isinstance(m, snap_marks._Mark)]


def told(axis, spots=()):
    """Does a mark tell about this axis, 0 for x? ``spots`` are the points of the shape that follow the pointer."""
    for m in shown():
        if isinstance(m, snap_marks.Gap):
            across = m.b - m.a
        elif isinstance(m, snap_marks.Through):  # A line along y tells about x, and one at an angle about both.
            d = m.edge.d()
            across = pya.DVector(d.y, d.x) if not d.x or not d.y else d
        elif isinstance(m, snap_marks.Stop):
            across = m.inward
        elif isinstance(m, snap_marks.Node):
            # Two points meet. A circle anywhere else only belongs to its line.
            if m.way or any(m.at.distance(p) < .001 for p in spots):
                return True
            continue
        else:
            if isinstance(m, snap_marks.Way):
                return True
            continue
        if abs(across.y if axis else across.x) > 1e-6:
            return True
    return False


class Scenes(base.PathKeepout):
    away = -3, -3  # A displacement without a snap.

    def begin(self, peers, layer="M1", own=OWN):
        self.start(layer, [], angle="ortho")
        self.view.set_config("edit-grid", "0.05")
        shapes = self.top.shapes(self.index)
        shapes.clear()
        for i, shape in enumerate([own, *peers]):
            shapes.insert(shape).set_property(editor.NET, editor.PREFIX + f"N{i}")
        self.ed.refresh()
        gui.settle()
        self.px = landmarks.pixel_size(self.ed)
        self.assertGreater(1.4 / 2, 13 * self.px)  # Half of the spacing is no limit here.

    def grab(self, tool, at=(-18.5, -2.5)):
        if tool == "move":
            self.mode("select")
            self.mouse(*at)
        self.mode(tool)
        self.mouse(*at)
        self.at = at

    def go(self, x, y=0., dx=0, dy=0):
        """To this displacement in µm and so many pixels. Returns the displacement that comes out."""
        self.mouse(self.at[0] + x + dx * self.px, self.at[1] + y + dy * self.px, click=False)
        (key, now), = hooks.move.final[2].items()
        d = now.bbox().p1 - key[1].bbox().p1
        return round(d.x / 1000, 3), round(d.y / 1000, 3)

    def table(self, rows):
        for name, x, y, dx, dy, place, seen in rows:
            with self.subTest(name):
                self.go(self.away[0], self.away[1] if y else 0)
                self.assertEqual(marks(), "")
                now = self.go(x, y, dx, dy)
                for got, want in zip(now, place):
                    if want is not None:
                        self.assertEqual(got, round(want, 3), panel.status.text)
                if place == (None, None):
                    self.assertNotIn(STOP, now)
                self.assertEqual(marks(), seen, panel.status.text)

    def test_move_border(self):
        """Beside another net: the minimum spacing, from both sides, and always a way through."""
        self.begin([WALL])
        self.grab("move")
        self.table((
            ("in front", STOP, 9, -6, 0, (STOP, None), "1.4"),
            ("inside", STOP, 9, 6, 0, (STOP, None), "1.4"),
            ("exactly", STOP, 9, 0, 0, (STOP, None), "1.4"),
            ("too far away", STOP, 9, -10, 0, (None, None), ""),
            ("pushed through", STOP, 9, 10, 0, (None, None), ""),
        ))

    def test_hold(self):
        """It holds a little longer than it pulls."""
        self.begin([WALL])
        self.grab("move")
        for sign in (-1, 1):
            self.assertEqual(self.go(STOP, 9, 2 * sign)[0], STOP)
            self.assertEqual(self.go(STOP, 9, 10 * sign)[0], STOP)
            self.assertNotEqual(self.go(STOP, 9, 14 * sign)[0], STOP)
            self.assertNotEqual(self.go(STOP, 9, 10 * sign)[0], STOP)

    def test_move_lines(self):
        """In line with a neighbor: its sides and its center, and the row where the move began."""
        peer = B(-14000, 5000, -8000, 9000)
        self.begin([peer])
        self.grab("move")
        middle, top, bottom = 7 + 2.5, 9 + 1, 5 + 4
        self.table((
            ("center", 15, middle, 0, 5, (None, middle), "- o o"),
            ("upper sides", 15, top, 0, 5, (None, top), "-"),
            ("lower sides", 15, bottom, 0, -5, (None, bottom), "-"),
            ("own row", 15, 0, 0, 5, (None, 0), "- o o"),
            ("nothing", 15, top, 0, 11, (None, None), ""),
        ))

    def test_nearest(self):
        """Outside of the gap the nearer one wins, whatever it is."""
        for apart, line in ((14, True), (4, False)):
            # The left side of the peer is a line some pixels in front of the border.
            self.begin([WALL])
            edge = round((STOP - apart * self.px) / .05) * .05
            left = round((OWN.left / 1000 + edge) * 1000)
            self.doCleanups()
            self.begin([WALL, B(left, -15000, left + 1800, -11000)])
            self.grab("move")
            with self.subTest(apart=apart):
                self.assertEqual(self.go(STOP, 9, -1)[0], STOP)
                self.go(-3)
                # On the line. Too close to the border it is not there.
                self.assertEqual(self.go(edge, 9)[0], round(edge, 3) if line else STOP, panel.status.text)
                self.assertEqual(marks(), "|" if line else "1.4")
            self.doCleanups()

    def test_two_axes(self):
        """Each axis has its own place."""
        above = B(-14000, 8000, -1000, 12000)
        self.begin([WALL, above])
        self.grab("move")
        up = (above.bottom - 1400 - OWN.top) / 1000
        self.assertEqual(self.go(STOP, up, -4, -4), (STOP, up), panel.status.text)
        self.assertEqual(marks(), "1.4 1.4")
        # The pointer is just behind the one and still far from the other.
        self.go(-3, up - 3)
        self.assertEqual(self.go(STOP, up, 2, -7), (STOP, up), panel.status.text)
        self.assertEqual(marks(), "1.4 1.4")
        # Only one of them is near. The other axis stays with the pointer.
        self.go(-3)
        self.assertEqual(self.go(STOP - 2, up, 0, -4)[1], up, panel.status.text)
        self.assertEqual(marks(), "1.4")

    def test_partial(self):
        """The same for one side of a box."""
        self.begin([WALL, B(-9000, -14000, -5000, -9000)])
        self.grab("partial", (-17, -2.5))
        self.table((
            ("border", STOP, 0, -6, 0, (0, 0), "1.4"),
            ("from inside", STOP, 0, 6, 0, (0, 0), "1.4"),
            ("side", 12, 0, 5, 0, (0, 0), "|"),
            ("center", 10, 0, -5, 0, (0, 0), "o |"),
        ))
        for x, dx in ((STOP, -6), (STOP, 6), (12, 5), (10, -5)):
            self.go(-1)
            self.go(x, 0, dx)
            (key, now), = hooks.move.final[2].items()
            self.assertEqual(now.bbox().right - key[1].bbox().right, round(x * 1000))
            # It holds longer than it pulls, like a Move.
            for far, holds in ((10, True), (14, False), (10, False)):
                self.go(x, 0, far if dx > 0 else -far)
                (key, now), = hooks.move.final[2].items()
                self.assertEqual(now.bbox().right - key[1].bbox().right == round(x * 1000), holds, (x, far))

    def shrink(self, start, sign, axis, width, rows):
        """Take one side to this width and so many pixels further, for each (pixels, place) of ``rows``."""
        for px, place in rows:
            with self.subTest(px=px):
                way = (start - width) / 1000 + px * self.px
                self.mouse(*(at + (sign * way if i == axis else 0) for i, at in enumerate(self.at)), click=False)
                yield px, place

    def test_minimum_width(self):
        """A side that Partial moves meets the minimum width from both sides alike, and the width is on the drawing."""
        arm = [(-20000, -4000), (-20000, 8000), (-14000, 8000), (-14000, 2000)]
        box = B(-20000, -4000, -14000, 6000)
        with mock.patch.dict(base.WIDTH, GC=1000):
            for layer, width in (("M1", 1800), ("M2", 3000), ("GC", 1000)):
                for form, own, at, sign, axis in (
                        ("right", box, (-14, 1), -1, 0), ("left", box, (-20, 1), 1, 0),
                        ("top", B(-20000, -4000, -10000, 2000), (-15, 2), -1, 1),
                        ("end of a Path", pya.Path([P(-20000, 0), P(-14000, 0)], width, 0, 0), (-14, 0), -1, 0),
                        ("arm", pya.Polygon([P(*p) for p in (*arm, (-4000, 2000), (-4000, -4000))]), (-14, 5), -1, 0),
                        ("sloped elsewhere", pya.Polygon([P(*p) for p in (*arm, (-5000, 2000), (-4000, 1000), (-4000, -4000))]),
                         (-14, 5), -1, 0)):
                    with self.subTest(layer=layer, form=form):
                        self.begin([], layer=layer, own=own)
                        self.grab("partial", at)
                        for rows in (((-14, None), (-10, None), (-7, 0), (-4, 0), (0, 0), (4, 0), (7, 0), (11, 0), (14, None)),
                                     ((14, None), (10, None), (7, 0), (4, 0), (-4, 0), (-7, 0), (-11, 0), (-14, None))):
                            for px, place in self.shrink(6000, sign, axis, width, rows):
                                (key, now), = hooks.move.final[2].items()
                                line = {(e.y1 if axis else e.x1) for e in now.each_edge()} - {
                                    (e.y1 if axis else e.x1) for e in key[1].each_edge()}
                                now = 6000 - abs(line.pop() - round(at[axis] * 1000))
                                if place is None:
                                    self.assertNotEqual(now, width, panel.status.text)
                                    self.assertAlmostEqual(now, width - px * self.px * 1000, delta=51)
                                self.assertEqual((now == width, marks()), (place == 0, f"{width / 1000:g}" if place == 0 else ""),
                                                 panel.status.text)
                        self.doCleanups()

    def test_width_of_all_metal(self):
        """The width counts together with other metal. What that metal fills already is no place to stop."""
        rows = (-10, -7, -4, 0, 4, 7)
        for below, stops in ((B(-20000, -4000, -10000, 6000), None), (B(-20600, -4000, -19400, 6000), 1200)):
            with self.subTest(below=str(below)):
                self.begin([below], own=B(-20000, -4000, -14000, 6000))
                self.one_net()
                self.grab("partial", (-14, 1))
                for px, _ in self.shrink(6000, -1, 0, 1800, [(px, None) for px in rows]):
                    if stops is None:
                        self.assertNotIn("1.8", marks())
                for px, _ in self.shrink(6000, -1, 0, stops or 1800, [(px, None) for px in rows[1:]] if stops else ()):
                    (_, now), = hooks.move.final[2].items()
                    self.assertEqual((now.bbox().width(), marks()), (stops, "1.8"), panel.status.text)
                self.doCleanups()

    def test_width_alone(self):
        """One dimension on the axis, although the side that stays keeps its spacing as well. Nothing with Ctrl."""
        self.begin([B(-28000, -8000, -21400, 12000)], own=B(-20000, -4000, -13400, 6000))
        self.grab("partial", (-13.4, 1))
        self.go(-6.6 + 1.8, 0, 3)
        self.assertEqual(marks(), "1.8")
        self.go(-3)
        self.assertEqual(marks(), "")
        gui.ctrl(self.canvas, True)
        for px, _ in self.shrink(6600, -1, 0, 1800, ((5, None), (0, None), (-5, None))):
            (_, now), = hooks.move.final[2].items()
            self.assertAlmostEqual(now.bbox().width(), 1800 - px * self.px * 1000, delta=51)
            self.assertEqual(marks(), "")
        gui.ctrl(self.canvas, False)
        self.assertEqual(marks(), "1.8")

    def beside_layers(self, layers=("GR", "V1", "AN", "AP")):
        """GC beside each layer that it keeps a distance from: (layer, distance, dimension)."""
        for other in layers:
            space = .4 if other in ("AN", "AP") else 1.2
            with self.subTest(other=other):
                self.start("GC", [], angle="ortho")
                self.view.set_config("edit-grid", "0.05")
                self.top.clear()
                self.top.shapes(self.top.layout().layer(*editor.LAYERS[other])).insert(B(0, -6000, 6000, 8000))
                self.ed.refresh()
                gui.settle()
                self.px = landmarks.pixel_size(self.ed)
                yield other, space, " ".join(("–".join(sorted((other, "GC"))), f"{space:g}"))
                self.doCleanups()

    def test_draw_beside_other_layers(self):
        """The distance from GC to another layer is on the drawing as well, with both names."""
        with mock.patch.dict(base.WIDTH, GC=1000):
            for other, space, text in self.beside_layers():
                for tool, start, end, seen in (
                        ("box", (-14, 14), (4.3, 8 + space), text), ("path", (-14, -3), (1.3, 8.5 + space), text),
                        ("path", (-14, -3), (1.3, 9.5 + space), "")):
                    with self.subTest(tool=tool, seen=seen):
                        self.view.cancel()
                        self.mode(tool)
                        self.mouse(*start)
                        self.mouse(*end, click=False)
                        self.assertEqual(marks(), seen, panel.status.text)
                self.view.cancel()

    def test_gate_wire_waits(self):
        """GC that cannot become a gate yet waits in front of the diffusion. Past it, the wire crosses."""
        with mock.patch.dict(base.WIDTH, GC=1000):
            for other, space, text in self.beside_layers(("AN", "AP")):
                self.mode("path")
                self.mouse(-14, 1)
                for x, end, seen in ((-3, -3, ""), (-.3, -.4, text), (2, -.4, text), (8.5, 8.5, ""), (2, -.4, text), (-3, -3, "")):
                    with self.subTest(x=x):
                        self.mouse(x, 1, click=False)
                        *_, last = hooks.steer.result.path.each_point()
                        self.assertAlmostEqual(last.x / 1000, end, delta=.03 if end != -.4 else 0)
                        self.assertEqual((last.y, marks()), (1000, seen), panel.status.text)
                self.view.cancel()

    def bare(self, layer, *shapes):
        """[(layer, box)] that belong to nothing."""
        self.start(layer, [], angle="ortho")
        self.view.set_config("edit-grid", "0.05")
        self.top.clear()
        for other, box in shapes:
            self.top.shapes(self.top.layout().layer(*editor.LAYERS[other])).insert(box)
        self.ed.refresh()
        gui.settle()
        panel.tick()

    def test_wire_beside_a_bare_mask(self):
        """A wire too narrow to cover a mask stops at the closest legal place, and says why (#545). At 0 it is a line."""
        far, cut, hole = B(0, -6000, 6000, 8000), B(0, -700, 1400, 700), B(0, -500, 1000, 500)
        for layer, width, other, peer, stop, seen in (
                ("GC", 1000, "AR", far, -1.05, "AR–GC 1.05"), ("GC", 1000, "AC", far, -1.45, "AC–GC 1.45"),
                ("M1", 2000, "PO", far, -3, "M1–PO 3"), ("M2", 3000, "PO", far, -2, "M2–PO 2"),
                ("M1", 2000, "V1", cut, 0, "|"), ("M2", 3000, "V1", cut, 0, "|"),
                ("M1", 2000, "CO", hole, 0, "|"), ("GC", 1000, "CO", hole, -.05, "|")):
            with self.subTest(layer=layer, other=other), mock.patch.dict(base.WIDTH, {layer: width}):
                self.bare(layer, (other, peer))
                self.mode("path")
                self.mouse(-14, 0)
                for x, end, text in ((stop - 1.5, None, ""), (stop + .1, stop, seen), (.6, stop, seen), (stop - 1.5, None, "")):
                    self.mouse(x, 0, click=False)
                    if end is not None:
                        self.assertEqual((self.end().x, self.end().y), (round(1000 * end), 0), panel.status.text)
                    (self.assertIn if text == "|" else self.assertEqual)(text, marks(), (x, panel.status.text))
                bright = hooks.steer.area.lit()
                for x, gray in ((stop - .1, False), (stop / 2, stop < -.1), (.5, False)):
                    self.assertEqual((bright & R(B(-1, -1, 1, 1).moved(round(1000 * x), 0))).is_empty(), gray, x)
            self.doCleanups()

    def test_wide_wire_covers_a_cut(self):
        """Wide enough, the wire waits in front of the cut only until it covers it as a whole."""
        for layer, width, other, peer, whole in (
                ("M1", 2600, "CO", B(0, -500, 1000, 500), 1.8), ("M1", 3400, "V1", B(0, -700, 1400, 700), 2.4)):
            with self.subTest(other), mock.patch.dict(base.WIDTH, {layer: width}):
                self.bare(layer, (other, peer))
                self.mode("path")
                self.mouse(-14, 0)
                for x, end in ((.4, 0), (whole, whole), (6, 6), (.4, 0)):
                    self.mouse(x, 0, click=False)
                    self.assertEqual((self.end().x, self.end().y), (round(1000 * end), 0), (x, panel.status.text))
            self.doCleanups()

    def test_wire_comes_close_to_a_tap(self):
        """The wire goes on up to the diffusion, also beside the line of its first click and over the contact (#545)."""
        with mock.patch.dict(base.WIDTH, GC=1000):
            self.bare("GC", ("AN", B(-1300, -1300, 1300, 1300)), ("CO", B(-500, -500, 500, 500)))
            self.view.set_config("edit-connect-angle-mode", "any")
            self.mode("path")
            self.mouse(-7, .3)
            # Over the contact as well. What is level with it decides on the side.
            for x, y in (-.8, -1), (-.3, .4), (.2, -.2), (-.3, .4), (-.8, -1):
                self.mouse(x, y, click=False)
                far = (self.end() - P(round(1000 * x), round(1000 * y))).length()
                self.assertLess(far, 2500, (x, y, str(self.end())))
                self.assertIn("AN–GC 0.4", marks(), (x, y, panel.status.text))

    def test_drawing_far_beside_a_corner(self):
        """What holds a drawing that comes from far away. Each dimension is the one between the two closest points."""
        def follow(layer, tool, clicks, at):
            self.start(layer, [B(0, -6000, 6000, 8000)], angle="any")
            self.view.set_config("edit-grid", "0.05")
            gui.settle()
            self.mode(tool)
            for click in clicks:
                self.mouse(*click)
            self.mouse(*at, click=False)
            return sorted(m.value for m in shown() if isinstance(m, snap_marks.Gap))

        with mock.patch.dict(base.WIDTH, GC=1000):
            with self.subTest("the end of a straight wire, corner to corner"):
                self.assertEqual(follow("GC", "path", [(-14, 9.5)], (-.3, 9.5)), ["1.22"], panel.status.text)
                *_, end = hooks.steer.result.path.each_point()
                self.assertEqual(end, P(-700, 9500))
            self.doCleanups()
            with self.subTest("a box that takes its minimum width"):
                self.assertEqual(follow("M1", "box", [(-14, 3)], (-1.25, 1.34)), ["1.4", "1.8"], panel.status.text)
            self.doCleanups()
            with self.subTest("the neck where a box covers a corner"):
                self.assertEqual(follow("M1", "box", [(-10, 14)], (1.3, 7.05)), ["1.82"], panel.status.text)
            self.doCleanups()
            with self.subTest("an edge at 45° goes on to where it can turn, and what is beside it does not pull"):
                self.assertEqual(follow("GC", "polygon", [(-14, 1), (-9, 1)], (-1.16, 8.84)), [], panel.status.text)
                self.assertEqual([m.at for m in shown()], [pya.DPoint(-.8, 9.2)])
            self.doCleanups()

    def test_does_not_fly_away(self):
        """Where the wire cannot reach the pointer behind a corner, it waits in front of it and not beside its last click."""
        with mock.patch.dict(base.WIDTH, GC=1000):
            for other, peer, start, at, reach in (
                    ("AN", B(0, -6000, 6000, 8000), (-9, -3), (1.3, 9.9), 1),
                    ("GC", B(0, -6000, 6000, 8000), (-9, -3), (1.3, 7.85), 3.1),
                    ("V1", B(0, 0, 1400, 1400), (-14, 3), (.35, 1.9), 2.6)):
                with self.subTest(other):
                    self.start("GC", [], angle="any")
                    self.view.set_config("edit-grid", "0.05")
                    self.top.clear()
                    self.top.shapes(self.top.layout().layer(*editor.LAYERS[other])).insert(peer)
                    self.ed.refresh()
                    gui.settle()
                    self.mode("path")
                    self.mouse(*start)
                    self.mouse(*at, click=False)
                    *_, end = hooks.steer.result.path.each_point()
                    self.assertLess(end.to_dtype(.001).distance(pya.DPoint(*at)), reach, str(end))
                    self.assertTrue(told(0) or told(1), panel.status.text)
                self.doCleanups()

    def test_edit_beside_other_layers(self):
        """The same while a gate moves, or a side of it."""
        with mock.patch.dict(base.WIDTH, GC=1000):
            for other, space, text in self.beside_layers():
                self.top.shapes(self.index).insert(B(-14000, -4000, -10000, 1000))
                self.ed.refresh()
                gui.settle()
                for tool, at in (("move", (-12, -2)), ("partial", (-10, -2))):
                    with self.subTest(tool=tool):
                        self.view.cancel()
                        self.grab(tool, at)
                        found = {}
                        for px in (-1, 0, 1):
                            self.go(1, 3)
                            self.assertEqual(marks(), "")
                            self.go(10 - space, 3, px)
                            (_, now), = hooks.move.final[2].items()
                            found[now.bbox().right] = marks()
                        self.assertEqual(found[round(-1000 * space)], text, (found, panel.status.text))
                self.view.cancel()

    def test_gate_with_its_via(self):
        """What moves along is no neighbor, and its old place is empty."""
        with mock.patch.dict(base.WIDTH, GC=1000):
            self.begin([], layer="GC", own=B(-14000, -4000, -10000, 1000))
            self.top.shapes(self.top.layout().layer(*editor.LAYERS["V1"])).insert(B(-13000, 2200, -11600, 3600))
            self.ed.refresh()
            self.view.add_missing_layers()
            gui.settle()
            self.view.select_all()
            self.mode("move")
            self.mouse(-12, -2)
            for x in (0, .5, 1):
                self.mouse(-12 + x, -2, click=False)
                self.assertEqual(len(hooks.move.final[2]), 2)
                self.assertEqual(marks(), "", panel.status.text)

    def test_room_for_a_bend(self):
        """A wire is held half a width before the metal begins, where it could still turn. The dimension says so."""
        self.begin([], own=B(0, -6000, 6000, 8000))
        self.mode("path")
        self.mouse(-14, -3)
        self.mouse(.2, 9)
        for x in (-.4, 0, .4):
            with self.subTest(x=x):
                self.mouse(x, 9, click=False)
                *_, end = hooks.steer.result.path.each_point()
                self.assertEqual((end.y, marks().split()[0]), (10400, "1.4"), panel.status.text)

    def test_along(self):
        """What rests at the minimum spacing keeps its distance in view on the whole way along the metal."""
        own = B(OWN.left, OWN.bottom, WALL.left - 1400, OWN.top)
        self.begin([WALL], own=own)
        for tool, x, offsets in (("move", own.center().x / 1000, (0, 1, 3, -3, 7)), ("partial", own.right / 1000, (1, 3, 7))):
            for off in offsets:
                self.grab(tool, (x, -2.5))
                seen = []
                for i in range(1, 40):
                    self.assertEqual(self.go(0, i * .35, off)[0], 0)
                    seen.append(marks())
                self.assertEqual([i for i, text in enumerate(seen) if "1.4" not in text], [], (tool, off, seen))
                self.key(qt.Key_Escape)
                self.key(qt.Key_Escape)
        # Away and back to where it was.
        self.grab("partial", (own.right / 1000, -2.5))
        self.go(-1)
        self.assertEqual(marks(), "")
        self.go(0)
        self.assertEqual(marks(), "1.4")

    def test_sloped(self):
        """Around the corner of the metal the distance is a sloped one, and never missing where the wire is held."""
        self.begin([WALL])
        self.grab("move")
        self.go(STOP, 9, -5)
        corner, seen = pya.Point(WALL.left, WALL.top), []
        for i in range(20):
            # Beside the corner, up to where no sides face each other, and around it.
            self.go(STOP + max(i - 8, 0) * .1, (WALL.top - OWN.bottom) / 1000 - .4 + i * .1)
            own, = hooks.move.final[2].values()
            near = own.bbox()
            near = pya.Point(near.right, max(near.bottom, WALL.top)).distance(corner)
            if near < 1450:
                self.assertGreaterEqual(near, 1400)
                self.assertIn(f"{round(near / 1000, 2):g}", marks().split(), i)
                seen.append(near)
        self.assertGreater(len(set(seen)), 2, seen)
        self.key(qt.Key_Escape)
        # The corner of a Box in work.
        self.mode("box")
        self.mouse(-6, 18)
        self.mouse(1, 13, click=False)
        self.assertTrue(1.4 <= float(marks()) < 1.44, marks())

    def test_before_the_first_click(self):
        """The first point of a drawing shows the distance that it keeps, without the area."""
        with mock.patch.dict(base.WIDTH, GC=1000):
            for layer, value in (("M1", "1.4"), ("M2", "2"), ("GC", "1.2")):
                self.begin([WALL], layer=layer)
                space, shown = float(value), []
                for tool in ("path", "box", "polygon"):
                    self.mode(tool)
                    half = base.WIDTH[layer] / 2000 if tool == "path" else 0
                    x = WALL.left / 1000 - space - half
                    for name, at, dx, seen in (
                            ("in front", (x, 0), -6, value), ("inside", (x, 0), 6, value), ("exactly", (x, 0), 0, value),
                            ("too far away", (x, 0), -14, ""), ("above", (3.7, 12 + space + half + .05), 0, value)):
                        with self.subTest(layer=layer, tool=tool, at=name):
                            self.mouse(at[0] + dx * self.px, at[1], click=False)
                            self.assertEqual(marks(), seen, panel.status.text)
                            self.assertIsNone(hooks.area.shown)
                            shown.append(seen)
                    with self.subTest(layer=layer, tool=tool, at="corner"):
                        self.mouse(x + .3 * space, 12 + half + .7 * space, click=False)
                        self.assertTrue(space <= float(marks()) < space + .04, marks())
                    with self.subTest(layer=layer, tool=tool, at="in the metal"):
                        self.mouse(4, 3, click=False)
                        self.assertFalse(set(marks()) - set("o -|"))
                    self.mouse(x, 0, click=False)
                    gui.ctrl(self.canvas, True)
                    self.mouse(x, 0, click=False)
                    self.assertEqual(marks(), "")
                    gui.ctrl(self.canvas, False)
                    self.mouse(x - 4 * self.px, 0, click=False)
                    self.assertEqual(marks(), value)
                    # The first click is where the mark was.
                    self.mouse(x - 4 * self.px, 0)
                    self.mouse(x - 4 * self.px, 3, click=False)
                    self.assertIsNotNone(hooks.area.shown)
                    self.key(qt.Key_Escape)
                self.assertEqual(len(shown), 15)
                self.doCleanups()

    def one_net(self):
        for shape in self.top.shapes(self.index).each():
            shape.set_property(editor.NET, editor.PREFIX + "N0")
        self.ed.refresh()
        gui.settle()

    def test_same_net(self):
        """Metal of the same net keeps the same distance or is joined, whichever is closer. Partial does the same."""
        rows = (("in front", 1.4, 6, 1.4, "1.4"), ("inside", 1.4, -6, 1.4, "1.4"), ("exactly", 1.4, 0, 1.4, "1.4"),
                ("too far away", 1.4, 10, None, ""), ("between", .7, 0, None, ""), ("nearly there", 0, 6, 0, "|"),
                ("touching", 0, 0, 0, "|"), ("a little deeper", 0, -6, 0, "|"), ("joined", 0, -12, None, ""))
        for peer in (WALL, B(-14000, -8000, -9000, 12000)):
            for tool, at, y, off in (("move", (-18.5, -2.5), 0, -1), ("move", (-18.5, -2.5), 9, 0), ("partial", (-17, -2.5), 0, -1)):
                if tool == "partial" and peer is WALL:
                    continue  # It would become wide.
                self.begin([peer])
                self.one_net()
                self.grab(tool, at)
                for name, gap, dx, place, seen in rows:
                    with self.subTest(name, tool=tool, y=y, peer=str(peer)):
                        self.go(off, y - 3 if y else 0)
                        self.go((peer.left - OWN.right) / 1000 - gap, y, -dx)
                        (_, now), = hooks.move.final[2].items()
                        left = (peer.left - now.bbox().right) / 1000
                        if place is None:
                            self.assertNotIn(left, (0, 1.4))
                        else:
                            self.assertEqual(left, place, panel.status.text)
                        self.assertEqual(marks(), seen, panel.status.text)
                self.key(qt.Key_Escape)
                self.doCleanups()

    def test_same_net_wide(self):
        """Beside metal wider than 10 µm the distance is the larger one, as beside another net."""
        wide = B(-13000, -8000, 2000, 12000)
        self.begin([wide])
        self.one_net()
        self.grab("move")
        for dx in (-6, 6):
            self.go(-1, 0)
            self.assertEqual(self.go((wide.left - OWN.right) / 1000 - 2, 0, dx)[0], 2, panel.status.text)
            self.assertEqual(marks(), "2")

    def test_part_of_the_wire(self):
        """What the selection touches does not hold it off, and it leaves its own old place without a trace."""
        arm = B(OWN.left, OWN.top, OWN.right, 9000)
        self.begin([arm])
        self.one_net()
        self.grab("move")
        for i in range(1, 30):
            x = i * .1
            self.assertAlmostEqual(self.go(x)[0], x, delta=.051, msg=panel.status.text)
            self.assertNotIn("1.4", marks())
        # Once it has left the arm, the gap counts.
        self.go(1, -3)
        self.assertEqual(self.go(1, -1.4, 0, 5)[1], -1.4, panel.status.text)
        self.assertIn("1.4", marks())

    def test_joined_beside_another_net(self):
        """While the selection stays on metal of its own, the other nets hold it as ever."""
        self.begin([WALL])
        bus = self.top.shapes(self.index).insert(B(-24000, -3500, 0, -1500))
        bus.set_property(editor.NET, editor.PREFIX + "N0")
        self.ed.refresh()
        gui.settle()
        self.grab("move")
        for y in (0, .4):
            for dx in (-6, 0, 6):
                with self.subTest(y=y, dx=dx):
                    self.go(STOP - 4, y)
                    self.assertEqual(self.go(STOP, y, dx)[0], STOP, panel.status.text)
                    self.assertIn("1.4", marks().split())

    def test_joined_beside_its_own_net(self):
        """The metal that the selection stays on does not hold it off. Another piece of the same net does."""
        peer = B(2000, -8000, 5000, 12000)
        self.begin([B(-24000, -3500, 0, -1500), peer])
        self.one_net()
        for cost in (0, 1):  # The same while the check waits.
            self.grab("move")
            self.go(1, .4)
            for y in (0, .4):
                for gap, dx, place, seen in ((1.4, -6, 1.4, "1.4"), (1.4, 6, 1.4, "1.4"), (.7, 0, None, ""), (0, -6, 0, "|")):
                    with self.subTest(cost=cost, y=y, gap=gap, dx=dx):
                        self.go(8, y)
                        hooks.move.cost = cost
                        self.go((peer.left - OWN.right) / 1000 - gap, y, dx)
                        (_, now), = hooks.move.final[2].items()
                        left = (peer.left - now.bbox().right) / 1000
                        if place is None:
                            self.assertNotIn(left, (0, 1.4), panel.status.text)
                        else:
                            self.assertEqual(left, place, panel.status.text)
                        self.assertEqual([m for m in marks().split() if m in ("1.4", "|")], seen.split())
            self.key(qt.Key_Escape)

    def test_only_what_holds(self):
        """A line on one axis does not make a border on the other one pull from further away."""
        self.begin([WALL])
        self.grab("move")
        for y in (0, 9):
            with self.subTest(y=y):
                self.go(-3, y)
                self.go(STOP - 1, y, 0, 3)
                self.assertNotEqual(self.go(STOP, y, 10, 3)[0], STOP, panel.status.text)
                self.assertEqual(self.go(STOP, y, 6, 3)[0], STOP, panel.status.text)
                self.assertEqual(self.go(STOP, y, 10, 3)[0], STOP, panel.status.text)

    def test_beside(self):
        """Only what a band around the shape meets first counts. Nothing behind it does."""
        near, far = B(-10000, 5000, -8000, 9000), B(-4000, 8000, 0, 12600)
        for peers, rows in (
                ([far], (("lower sides", 4, 12, 0, 5, (None, 12), "-"), ("upper sides", 4, 13.6, 0, 5, (None, 13.6), "-"))),
                ([near, far], (("hidden", 4, 12, 0, 5, (None, None), ""), ("past the first one", 4, 13.6, 0, 5, (None, 13.6), "-")))):
            self.begin(peers)
            self.grab("move")
            self.table(rows)
            if len(peers) > 1:
                self.assertNotEqual(self.go(4, 12, 0, 5)[1], 12)
            self.doCleanups()
        self.begin([B(-9000, -9000, -5000, -6000), B(-12000, -14000, -6000, -11000)])
        self.grab("partial", (-17, -2.5))
        self.table((("past the first one", 5, 0, 5, 0, (0, 0), "|"), ("hidden", 11, 0, 5, 0, (0, 0), "")))

    def test_first_met(self):
        """The shapes on each side of a wire from (0, -1) to (4, 1), by name."""
        bend = pya.Polygon([P(*p) for p in ((7000, -9000), (7000, 6000), (-9000, 6000), (-9000, 7000), (8000, 7000), (8000, -9000))])
        frame = pya.Polygon(B(-15000, -9000, 15000, 9000))
        frame.insert_hole(B(-14000, -8000, 14000, 8000))
        shapes = dict(
            right=B(6000, -3000, 7000, 3000), behind=B(10000, -4000, 11000, 4000), left=B(-9000, 0, -7000, 4000),
            higher=B(9000, 1200, 10000, 5000), above=B(1000, 3000, 2000, 5000), over=B(3000, 7000, 5000, 9000),
            crossing=B(2000, -9000, 3000, 9000), bend=bend, frame=frame)
        self.begin([])
        self.view.zoom_box(pya.DBox(-24, -14, 24, 14))
        enter = 8 * landmarks.pixel_size(self.ed)
        self.assertTrue(.2 < enter < .5, enter)
        for axis, names, expected in (
                (1, "right behind left", "right left"),
                (1, "higher behind", "higher"),  # Less than 8 pixels beside the band.
                (1, "crossing right behind", "crossing right"),  # It covers this one, which hides nothing.
                (0, "above over", "above"),
                (0, "over crossing", "over crossing"),
                (1, "bend behind", "bend"),
                (0, "bend over", "bend"),
                (1, "frame right", "frame right"),  # The first one on the left.
                (1, "frame right left", "right left")):
            with self.subTest(names, axis=axis):
                metal = self.top.shapes(self.index)
                metal.clear()
                for name in names.split():
                    metal.insert(shapes[name])
                wire = B(0, -1000, 4000, 1000)
                (low, high), extent = alignment._span(wire, axis), alignment._span(wire, 1 - axis)
                found = alignment.beside(self.ed, "M1", axis, [low, high], extent)
                self.assertEqual({str(polygon) for polygon, _, _ in found},
                                 {str(pya.Polygon(shapes[name]) if isinstance(shapes[name], pya.Box) else shapes[name])
                                  for name in expected.split()})

    def test_slow_check(self):
        """A check that takes too long for every motion waits for the pointer to rest. The snap does not."""
        self.begin([WALL, B(-14000, 5000, -8000, 9000)])
        for tool, at, rows in (
                ("move", (-18.5, -2.5), (("border", STOP, 9.5, -6, 5, (STOP, 9.5), "- 1.4 o o"),
                                         ("inside", STOP, 1.5, 6, 0, (STOP, None), "1.4"),
                                         ("side", 15, 10, 0, 5, (None, 10), "-"),
                                         ("nothing", 15, 10, 0, 11, (None, None), ""))),
                ("partial", (-17, -2.5), (("border", STOP, 0, -6, 0, (0, 0), "1.4"),
                                          ("side", 9, 0, 5, 0, (0, 0), "|")))):
            self.grab(tool, at)
            self.go(-1)
            hooks.move.cost = 1
            # On a busy machine the pointer may count as at rest before the next line. This is about the motion alone.
            with mock.patch.object(hooks.move, "rest", return_value=None):
                self.table(rows)
                self.assertTrue(hooks.move.deferred, panel.status.text)
            self.key(qt.Key_Escape)
        # What a click leaves behind.
        self.grab("move")
        self.go(-1)
        hooks.move.cost = 1
        self.mouse(self.at[0] + STOP - 6 * self.px, self.at[1] + 3)
        own, = [s.bbox() for s in self.top.shapes(self.index).each() if s.property(editor.NET) == editor.PREFIX + "N0"]
        self.assertEqual(own.right, WALL.left - 1400)

    def side(self, peer, gap, dx, cost=None):
        """Bring the right side of the shape from away to this gap and so many pixels. Returns the gap that comes out."""
        self.go(-1)
        if cost is not None:
            hooks.move.cost = cost
        self.go((peer.left - OWN.right) / 1000 - gap, 0, -dx)
        (_, now), = hooks.move.final[2].items()
        return (peer.left - now.bbox().right) / 1000

    def test_slow_check_beside_metal(self):
        """While the check waits, Partial still joins what it may join, and nothing else."""
        peer = B(-14000, -8000, -9000, 12000)
        for net, joins in (("N0", True), (None, True), ("N1", False)):
            self.begin([peer])
            other, = [s for s in self.top.shapes(self.index).each() if s.bbox() == peer]
            other.delete_property(editor.NET)
            if net:
                other.set_property(editor.NET, editor.PREFIX + net)
            self.ed.refresh()
            gui.settle()
            self.grab("partial", (-17, -2.5))
            with mock.patch.object(hooks.move, "rest", return_value=None):
                for cost in (0, 1):
                    for gap, dx in ((0, 6), (0, 0), (0, -6), (1.4, 6), (1.4, -6)):
                        with self.subTest(net=net, cost=cost, gap=gap, dx=dx):
                            left = self.side(peer, gap, dx, cost)
                            self.assertEqual(hooks.move.deferred, bool(cost), panel.status.text)
                            if gap or joins:
                                self.assertEqual((left, marks()), (gap, "1.4" if gap else "|"), panel.status.text)
                            else:
                                self.assertAlmostEqual(left, dx * self.px, delta=.051, msg=panel.status.text)
                                self.assertEqual(marks(), "", panel.status.text)
            self.key(qt.Key_Escape)
            self.doCleanups()

    def test_one_wait(self):
        """A check that a busy computer keeps waiting does not count as slow. Real work does, until the pointer rests."""
        peer = B(-14000, -8000, -9000, 12000)
        self.begin([peer])
        self.one_net()
        check, held = stock_move.MoveSession._evaluate, []

        def work():
            end = time.thread_time() + .06
            while time.thread_time() < end:
                pass

        def once(hold):
            """The first check of the next motion takes 60 ms more."""
            held.clear()

            def late(session, changes):
                if not held:
                    held.append(True)
                    hold()
                return check(session, changes)

            with mock.patch.object(stock_move.MoveSession, "_evaluate", late):
                self.go(-2)
            self.assertTrue(held)

        self.grab("partial", (-17, -2.5))
        for hold, waits in ((lambda: time.sleep(.06), False), (work, True)):
            with self.subTest(waits=waits):
                with mock.patch.object(hooks.move, "rest", return_value=None):
                    once(hold)
                    self.go(-1.5)
                    self.assertEqual(hooks.move.deferred, waits, panel.status.text)
                    self.assertEqual(self.side(peer, 0, 6), 0, panel.status.text)
                    self.assertEqual(marks(), "|")
                    self.assertEqual(hooks.move.deferred, waits, panel.status.text)
                hooks._rested()
                self.go(-1.5)
                self.assertFalse(hooks.move.deferred, panel.status.text)

    def test_via_beside_other_layers(self):
        """V: what holds the via is its cut or one of its landings, not the wire. The distance is the one of that."""
        def gaps():
            return [m.value for m in shown() if isinstance(m, snap_marks.Gap)]

        for layer, peer, half, space, text in (
                ("CO", B(0, -500, 1000, 500), .7, 1, "CO–V1 1"), ("V1", B(0, -700, 1400, 700), .7, 1.5, "1.5"),
                ("GC", B(0, -5000, 1000, 5000), .7, 1.2, "GC–V1 1.2"), ("M1", B(0, -5000, 3000, 5000), 1.7, 1.4, "1.4"),
                ("M2", B(0, -5000, 3000, 5000), 1.7, 2, "2"), ("PO", B(0, -5000, 10000, 5000), 1.7, 1.6, "M1–PO 1.6")):
            with self.subTest(layer):
                self.start("M1", [], angle="ortho")
                self.view.set_config("edit-grid", "0.05")
                self.top.clear()
                self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer])).insert(peer)
                self.ed.refresh()
                gui.settle()
                self.mode("path")
                self.mouse(-14, 0)
                self.mouse(-6, 0, click=False)
                window.menu().action("@secrets.via").trigger()
                gui.settle()
                stop = -half - space
                for off, seen in ((-1, []), (.1, [text]), (.5, [text]), (0, [text]), (-1, [])):
                    self.mouse(stop + off, 0, click=False)
                    self.assertEqual(gaps(), seen, (off, panel.status.text))
                self.mouse(stop + .3, 0)
                place, = [i.trans.disp for i in self.top.each_inst()]
                self.assertEqual((place.x, place.y), (round(1000 * stop), 0))
            self.doCleanups()

    def test_ctrl(self):
        """With Ctrl nothing snaps and nothing is marked."""
        self.begin([WALL])
        self.grab("move")
        self.assertEqual(self.go(STOP, 9, -5)[0], STOP)
        gui.ctrl(self.canvas, True)
        self.assertEqual(marks(), "")
        self.assertNotEqual(self.go(STOP, 9, -5)[0], STOP)
        gui.ctrl(self.canvas, False)
        self.assertEqual(self.go(STOP, 9, -5)[0], STOP)


if __name__ == "__main__":
    names = [n for n in vars(Scenes) if n.startswith("test_")]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, Scenes)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Snap scenes failed")
