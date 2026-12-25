# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#391 The reason of a snap is visible on the drawing: a dimension, a circle or a line.

Real mouse events (synthetic Qt events, offscreen).
"""
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_keepout as base
from test_path_keepout import B, P, R, editor, gui, hooks, panel, qt
from penguin import landmarks, snap_marks

RIGHT = B(-3000, -8000, 5000, 12000)
ABOVE = B(-24000, 9000, -6000, 14000)
BELOW = B(-10000, -3000, 12000, 5000)


class SnapMarks(base.PathKeepout):
    def marks(self, kind):
        return [m for m in hooks.guides if type(m) is kind and not m._destroyed()]

    def dimensions(self):
        """(value, horizontal, distance in µm)"""
        return sorted((m.value, m.a.y == m.b.y, round(m.a.distance(m.b), 4)) for m in self.marks(snap_marks.Gap))

    def begin(self, layer="M1", peers=(RIGHT,), **options):
        self.start(layer, list(peers), angle="ortho", **options)
        self.view.set_config("edit-grid", "0.05")
        self.near = 3 * landmarks.pixel_size(self.ed)

    def pick(self):
        self.mode("select")
        self.mouse(-17, 0)
        self.assertEqual(self.view.selection_size(), 1)

    def test_wire_move(self):
        """One dimension per axis, gone in the same repaint once the shape leaves."""
        self.begin(peers=(RIGHT, ABOVE))
        self.pick()
        self.mode("move")
        self.mouse(-17, 0)
        self.assertFalse(self.dimensions())
        x, y = (RIGHT.left - 1400) / 1000 - 3, (ABOVE.bottom - 1400) / 1000 - 3
        self.mouse(x + self.near, 1, click=False)
        self.assertEqual(self.dimensions(), [("1.4", True, 1.4)])
        self.mouse(x + self.near, y - self.near, click=False)
        self.assertEqual(self.dimensions(), [("1.4", False, 1.4), ("1.4", True, 1.4)])
        gap = next(m for m in self.marks(snap_marks.Gap) if m.a.y == m.b.y)
        self.assertEqual({gap.a.x, gap.b.x}, {RIGHT.left / 1000 - 1.4, RIGHT.left / 1000})
        self.mouse(x - 3, 1, click=False)
        self.assertFalse(self.dimensions())
        # Exactly at the place there is nothing to correct, and the mark is still there.
        self.mouse(x, 1, click=False)
        self.assertEqual(self.dimensions(), [("1.4", True, 1.4)])
        self.key(qt.Key_Escape)
        self.assertFalse(self.marks(snap_marks.Gap))

    def test_wide(self):
        """Beside wide metal the value is the larger spacing, and never the ordinary one."""
        self.begin(peers=(B(-3000, -15000, 15000, 15000),))
        wide = self.ed.base.clearance("M1", True)
        self.assertGreater(wide, 1400)
        self.pick()
        self.mode("move")
        self.mouse(-17, 0)
        self.mouse((-3000 - wide) / 1000 - 3 + self.near, .7, click=False)
        self.assertEqual(self.dimensions(), [(f"{wide / 1000:g}", True, wide / 1000)])

    def test_drawing(self):
        for layer in ("M1", "M2"):
            self.begin(layer)
            space = self.ed.base.rules[layer].space / 1000
            edge = RIGHT.left / 1000 - space
            wanted = [(f"{space:g}", True, space)]
            with self.subTest(layer=layer, tool="box"):
                self.mode("box")
                self.mouse(-17, -2)
                self.mouse(edge + self.near, 2, click=False)
                self.assertEqual(self.dimensions(), wanted, panel.status.text)
                self.mouse(edge - 4, 2, click=False)
                self.assertFalse(self.dimensions())
                self.key(qt.Key_Escape)
            with self.subTest(layer=layer, tool="polygon"):
                self.mode("polygon")
                self.mouse(-17, -2)
                self.mouse(edge + self.near, -2)
                self.mouse(edge + self.near, 2, click=False)
                self.assertEqual(self.dimensions(), wanted, panel.status.text)
                self.key(qt.Key_Escape)
            with self.subTest(layer=layer, tool="partial"):
                self.mode("partial")
                self.mouse(base.PAD.right / 1000, 0)
                self.mouse(edge + self.near, .4, click=False)
                self.assertEqual(self.dimensions(), wanted, panel.status.text)
                self.mouse(edge - 4, .4, click=False)
                self.assertFalse(self.dimensions())
                self.key(qt.Key_Escape)

    def test_wire_beside(self):
        """The leg after a bend follows the pointer sideways."""
        self.begin(peers=(BELOW,))
        self.mode("path")
        self.mouse(-17, 0)
        self.mouse(8, (BELOW.top + 1400 + 1000) / 1000 - self.near, click=False)
        self.assertEqual(self.dimensions(), [("1.4", False, 1.4)])
        self.mouse(8, BELOW.top / 1000 + 5, click=False)
        self.assertFalse(self.dimensions())

    def test_no_snap(self):
        """Without Smart snap nothing is shown, even at the exact place."""
        self.begin()
        self.pick()
        self.mode("move")
        self.mouse(-17, 0)
        x = (RIGHT.left - 1400) / 1000 - 3
        self.mouse(x, 1, click=False)
        self.assertTrue(self.dimensions())
        panel.snap.checked = False
        self.addCleanup(setattr, panel.snap, "checked", True)
        self.mouse(x - .05, 1, click=False)
        self.mouse(x, 1, click=False)
        self.assertFalse([m for m in hooks.guides if isinstance(m, snap_marks._Mark)])

    def test_center_and_side(self):
        """Centers show a circle, flush sides only a line through both."""
        peer = B(2000, 9000, 8000, 12000)
        self.begin(peers=(peer,))
        self.pick()
        self.mode("move")
        self.mouse(-17, 0)
        self.mouse(5 + self.near / 2, -2, click=False)  # Both are 6 µm wide.
        lines, nodes = self.marks(snap_marks.Through), self.marks(snap_marks.Node)
        self.assertTrue(lines, panel.status.text)
        self.assertEqual({m.edge.p1.x for m in lines}, {m.edge.p2.x for m in lines})
        x = lines[0].edge.p1.x
        self.assertIn(x, (2, 5, 8))
        self.assertEqual(len(nodes), 2 if x == 5 else 0)
        # A wider partner has another center than side.
        self.key(qt.Key_Escape)
        self.key(qt.Key_Escape)

    def test_start(self):
        """A wire that starts on the center of a pad."""
        self.begin()
        self.mode("path")
        self.mouse(-17 + self.near / 2, 0, click=False)
        node, = self.marks(snap_marks.Node)
        self.assertEqual((node.at.x, node.at.y, node.center), (-17, 0, True))
        self.assertFalse(self.marks(snap_marks.Gap))

    def test_head_on(self):
        """A wire that stops short of the minimum spacing shows the border, and never a wrong distance."""
        for layer in ("M1", "M2"):
            with self.subTest(layer=layer):
                self.begin(layer)
                self.mode("path")
                self.mouse(-17, 0)
                self.mouse(-12, 0, click=False)
                self.assertFalse(self.marks(snap_marks.Stop))
                self.mouse(RIGHT.left / 1000 - .5, 0, click=False)
                left = (RIGHT.left - self.outline().bbox().right) / 1000
                space = self.ed.base.rules[layer].space / 1000
                if left > space:
                    stop, = self.marks(snap_marks.Stop)
                    self.assertFalse(self.dimensions())
                    self.assertAlmostEqual(stop.at.x, RIGHT.left / 1000 - left, 3)
                    self.assertGreater(stop.inward.x, .99)
                else:
                    self.assertEqual(self.dimensions(), [(f"{space:g}", True, space)])
                    self.assertFalse(self.marks(snap_marks.Stop))
                self.mouse(-12, 0, click=False)
                self.assertFalse(self.marks(snap_marks.Stop))
                self.key(qt.Key_Escape)

    def outline(self):
        return hooks.steer.result.polygon if hooks.steer.result else hooks.pending or hooks.snapped[0]

    def test_wire_sides(self):
        """In wider metal: a dot in the center, a line where the sides are flush."""
        metal = B(0, 0, 2600, 14000)
        for aim, x in ((.9, 0), (1.3, None), (1.7, 2.6)):
            with self.subTest(aim=aim):
                self.begin(peers=())
                editor.put(self.top, "C", {"M1": R(metal) + R(B(14000, -9000, 20000, -3000))})
                self.ed.refresh()
                gui.settle()
                self.view.set_config("edit-path-width", "1.8")
                self.mode("path")
                self.mouse(17, -5)
                self.view.zoom_box(pya.DBox(-6, -5, 8, 5))
                self.mouse(aim, 3, click=False)
                *_, end = hooks.steer.result.path.each_point()
                self.assertEqual(end.x, round(aim * 1000), panel.status.text)
                lines, nodes = self.marks(snap_marks.Through), self.marks(snap_marks.Node)
                if x is None:
                    self.assertTrue(nodes, panel.status.text)
                    self.assertFalse(lines)
                else:
                    self.assertEqual({(m.edge.p1.x, m.edge.p2.x) for m in lines}, {(x, x)})
                    self.assertFalse(nodes)
                    # In the corner of the metal the end is pulled on both axes. Both say so.
                    self.mouse(aim, .8, click=False)
                    *_, end = hooks.steer.result.path.each_point()
                    self.assertEqual((end.x, end.y), (round(aim * 1000), 900), panel.status.text)
                    lines = self.marks(snap_marks.Through)
                    self.assertEqual([m.edge.p1.x for m in lines if m.edge.dx() == 0], [x])
                    self.assertEqual([m.edge.p1.y for m in lines if m.edge.dy() == 0], [0])

    def test_ctrl(self):
        """No mark while Ctrl is down. It is back on release, without a motion."""
        def marks():
            return [m for m in hooks.guides if isinstance(m, snap_marks._Mark) and not m._destroyed()]
        edge = (RIGHT.left - 1400) / 1000
        for tool, clicks, at in (("path", [(-17, 0)], (-3.6, 0)), ("box", [(-17, -2)], (edge + .1, 2)),
                                 ("polygon", [(-17, -2), (edge + .1, -2)], (edge + .1, 2)),
                                 ("move", [(-17, 0)], (edge - 3 + .1, 1)),
                                 ("partial", [(base.PAD.right / 1000, 0)], (edge + .1, .4))):
            with self.subTest(tool=tool):
                self.begin()
                self.addCleanup(gui.pressed.__setitem__, 0, qt.NoModifier)
                if tool == "move":
                    self.pick()
                self.mode(tool)
                for click in clicks:
                    self.mouse(*click)
                self.mouse(*at, click=False)
                self.assertTrue(marks(), panel.status.text)
                gui.ctrl(self.canvas, True)
                self.assertFalse(marks())
                self.mouse(at[0] - .05, at[1], click=False)
                self.mouse(*at, click=False)
                self.assertFalse(marks())
                gui.ctrl(self.canvas, False)
                self.assertTrue(marks(), panel.status.text)
                self.key(qt.Key_Escape)

    def pixels(self):
        gui.settle()
        return self.canvas.grab().toImage()

    def test_looks(self):
        """Visible on dark and light canvases, and gone without a trace. Far out there is no value."""
        self.begin()
        self.addCleanup(self.view.set_config, "background-color", self.view.get_config("background-color"))
        for background in ("#000000", "#ffffff"):
            self.view.set_config("background-color", background)
            plain = self.pixels()
            mark = snap_marks.Gap(self.view, pya.DPoint(-12, -12), pya.DPoint(-7, -12), "1.4")
            self.assertNotEqual(self.pixels(), plain)
            mark._destroy()
            self.assertEqual(self.pixels(), plain)
        drawn, plain = [], snap_marks.Gap._value
        self.addCleanup(setattr, snap_marks.Gap, "_value", plain)
        snap_marks.Gap._value = lambda mark, *args: (drawn.append(mark), plain(mark, *args))
        mark = snap_marks.Gap(self.view, pya.DPoint(-12, -12), pya.DPoint(-10.6, -12), "1.4")
        for zoom, shown in ((8, True), (200, False)):
            self.view.zoom_box(pya.DBox(-zoom - 12, -zoom - 12, zoom - 12, zoom - 12))
            drawn.clear()
            self.pixels()
            self.assertEqual(bool(drawn), shown, zoom)
        mark._destroy()

    def test_whole_pixels(self):
        """Straight lines have their full color on whole pixels, at both scales and with an odd or even width."""
        self.begin()
        self.addCleanup(self.view.set_config, "background-color", self.view.get_config("background-color"))
        for paper in (0x000000, 0xffffff):
            self.view.set_config("background-color", f"#{paper:06x}")
            self.whole_pixels(paper)

    def whole_pixels(self, paper):
        self.addCleanup(setattr, snap_marks, "LOOK", snap_marks.LOOK)
        view, width, height = self.view, self.view.viewport_width(), self.view.viewport_height()
        D, mag = pya.DPoint, view.viewport_trans().mag
        for ratio in (1, 2):
            for look in (snap_marks.LOOK._replace(opacity=.7, width=.5), snap_marks.LOOK._replace(width=1), snap_marks.LOOK):
                snap_marks.LOOK = look
                wide = max(1, int(look.width * ratio + .5))
                line = look.paper if paper else look.line
                full = tuple((line >> k & 255) * look.opacity + (paper >> k & 255) * (1 - look.opacity) for k in (16, 8, 0))
                thin = min(wide, ratio)
                for name, mark, at, tall, count in (
                        ("side", snap_marks.Through(view, pya.DEdge(-12.013, -8, -12.013, 3)), D(-12.013, -3), True, wide),
                        ("side", snap_marks.Through(view, pya.DEdge(-15, 7.017, -3, 7.017)), D(-9, 7.017), False, wide),
                        ("arrow", snap_marks.Gap(view, D(-15, 5.011), D(-3, 5.011), "1.4"), D(-9, 5.011), False, wide),
                        ("bar", snap_marks.Gap(view, D(-15.007, 5), D(-3, 5), "1.4"), D(-15.007, 5 + 2 * ratio / mag), True, wide),
                        ("small", snap_marks.Gap(view, D(-9, -5.019), D(-8.55, -5.019), "1.4"), D(-8.775, -5.019), False, thin)):
                    with self.subTest(paper=paper, ratio=ratio, look=look, mark=name, tall=tall):
                        image = pya.QImage(width, height, pya.QImage.Format_RGB32)
                        image.fill(paper)
                        painter = pya.QPainter(image)
                        painter.setRenderHint(pya.QPainter.Antialiasing, True)
                        snap_marks._Pen(painter, view, ratio, height).draw([mark])
                        painter.end()
                        mark._destroy()
                        q = view.viewport_trans() * at
                        x, y = round(q.x), height - 1 - round(q.y)
                        reach = wide // 2 + 1
                        cut = [pya.QColor(image.pixel(x + k * tall, y + k * (not tall))) for k in range(-reach, reach + 1)]
                        cut = [(c.red, c.green, c.blue) for c in cut]
                        empty = paper >> 16, paper >> 8 & 255, paper & 255
                        lit = [c for c in cut if c != empty]
                        self.assertEqual(len(lit), count, cut)
                        for c in lit:
                            self.assertTrue(all(abs(u - v) <= 2 for u, v in zip(c, full)), (cut, full))
                        if wide % 2:
                            self.assertNotEqual(cut[reach], empty, cut)  # Where KLayout paints an edge.

    def test_gaps(self):
        """The geometry alone, against KLayout's own check."""
        import random
        self.begin()
        rng = random.Random(391)
        for _ in range(200):
            a = B(0, 0, rng.randrange(1000, 5000, 100), rng.randrange(1000, 5000, 100))
            x, y = rng.choice((a.right + 1400, a.right + 1500, -4400, rng.randrange(-6000, 6000, 100))), rng.randrange(-6000, 6000, 100)
            b = B(x, y, x + 3000, y + 3000)
            if a.touches(b):
                continue
            around = snap_marks.around(self.ed.base, (50, 50), lambda layer, box: [pya.Polygon(b)] if b.touches(box) else [])
            found = {(p.y == q.y, gap) for p, q, gap, _ in
                     snap_marks.gaps([("M1", list(pya.Polygon(a).each_edge()), False)], around)}
            pairs = R(a).separation_check(R(b), 1450, metrics=pya.Region.Projection).each()
            wanted = {(p.first.x1 == p.first.x2, p.distance()) for p in pairs if p.distance() >= 1400}
            self.assertEqual(found, wanted, (a, b))


for name in [n for n in dir(base.PathKeepout) if n.startswith("test_")]:
    setattr(SnapMarks, name, None)  # Run by their own suite.
suite = unittest.defaultTestLoader.loadTestsFromTestCase(SnapMarks)
result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
sys.stdout.flush()
assert result.wasSuccessful()
