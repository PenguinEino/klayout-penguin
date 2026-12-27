# SPDX-License-Identifier: GPL-3.0-or-later
"""#403 A drawing without a net stays at the minimum spacing until the pointer is on the other metal.

Path, Box and Polygon come up from every side in small steps, as a hand does. Real mouse events
(synthetic Qt events, offscreen), with the angle and the grid that a new design has.
"""
# penguin: default mode
from pathlib import Path
import random
import sys
import unittest

import pya
from penguin import native_snap

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import shards
import test_path_keepout as base
from test_path_keepout import B, P, R, editor, gui, hooks, panel, qt

METAL = B(-4000, -4000, 4000, 4000)
SPACE = {"M1": 1400, "M2": 2000, "GC": 1200}
SIDES = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]


class Spy(pya.EditorHooks):
    """What the canvas shows."""
    polygon = None

    def create_shape(self, shape, trans):
        self.polygon = pya.Polygon(list(shape.polygon.each_point_hull()), True)


spy = Spy()
spy.register("penguin.test.undecided-net")


def distance(polygon, metal):
    """Between the outlines, 0 if they touch. The preview of a Polygon can still be a line."""
    points = list(polygon.each_point_hull())
    edges = pya.Edges([pya.Edge(a, b) for a, b in zip(points, points[1:] + points[:1]) if a != b])
    region = R(metal)
    if not (edges & region).is_empty() or not (R(polygon) & region).is_empty():
        return 0
    return min((pya.EdgePair(e, f).distance() for e in edges.each() for f in region.edges().each()), default=None)


class UndecidedNet(base.PathKeepout):
    def begin(self, layer="M1", named=True, metal=METAL, angle="ortho"):
        self.start(layer, [], angle=angle)
        self.top.clear()
        self.metal = metal
        if named:
            editor.put(self.top, "VDD", {layer: R(metal)})
        else:
            self.top.shapes(self.index).insert(metal)
        self.view.set_config("edit-grid", "0.05")
        self.ed.refresh()
        gui.settle()
        self.old = self.shapes()

    def on_metal(self):
        """Is the pointer on the metal, at the grid of the design?"""
        return self.metal.contains(native_snap.hover_grid(self.ed, panel.tracking.pointer))

    def place(self, sx, sy):
        """The start is far from both sides, and the pointer passes the middle of a side or a corner."""
        return sx * 12 if sx else 11, sy * 11 if sy else -12

    def approach(self, tool, sx, sy, step=.1):
        """From the start onto the metal. Every place is (is the pointer on it, distance of the outline)."""
        self.mode(tool)
        self.mouse(*self.place(sx, sy))
        ends = [(sx or 0) * 4, (sy or 0) * 4]
        if tool == "polygon":
            # One more corner. The edge from there meets the side, or the metal beside its corner.
            self.mouse(*((sx * 12, sy * 3) if sx else (0, sy * 11)))
        seen = []
        for i in range(round(3.5 / step), round(-1.5 / step), -1):
            self.mouse(ends[0] + sx * i * step, ends[1] + sy * i * step, click=False)
            seen.append((self.on_metal(), distance(spy.polygon, self.metal), spy.polygon.dup()))
        self.key(qt.Key_Escape)
        return seen

    @shards.split
    def test_every_side(self):
        for layer, (named, net) in shards.part([(k, n) for k in ("M1", "M2") for n in ((True, ""), (False, ""), (False, "A"))]):
            self.begin(layer, named)
            if net:
                # The drawing starts on metal of a net. The other metal has none.
                for side in SIDES:
                    x, y = (round(1000 * v) for v in self.place(*side))
                    editor.put(self.top, net, {layer: R(B(x - 500, y - 500, x + 500, y + 500))})
                self.ed.refresh()
                gui.settle()
            for tool in ("path", "box", "polygon"):
                for side in SIDES:
                    with self.subTest(layer=layer, named=named, net=net, tool=tool, side=side):
                        seen = self.approach(tool, *side)
                        outside = [far for on, far, _ in seen if not on]
                        self.assertGreaterEqual(min(outside), SPACE[layer], [round(f) for f in outside])
                        self.assertLess(min(outside), SPACE[layer] + 60 + (0 if tool != "path" else base.WIDTH[layer]))
                        # It leaves the border once, onto the metal, and does not come back.
                        on = [far == 0 for inside, far, _ in seen if inside]
                        self.assertEqual(on, sorted(on))
                        self.assertTrue(on[-1])
            self.doCleanups()

    def test_every_pixel_of_the_gap(self):
        """The scene of the owner. The pointer was 0.26 µm in front of the metal, and the box joined it."""
        self.begin()
        self.mode("box")
        self.mouse(-12, 3)
        self.view.zoom_box(pya.DBox(-7, -3, -2, 3))
        gui.settle()
        for i in range(140, 0, -1):
            self.mouse(-4 - i / 100, -1, click=False)
            # Half a grid step in front of the edge, the pointer is on it.
            self.assertEqual(spy.polygon.bbox().right, METAL.left - (0 if self.on_metal() else 1400), (i, panel.status.text))
            self.assertEqual(self.on_metal(), i < 3, i)
        self.mouse(-3.9, -1, click=False)
        self.assertGreaterEqual(spy.polygon.bbox().right, METAL.left, panel.status.text)

    def test_box_along_the_border(self):
        """From the border, the box grows only along it. A flat box is no shape, and the first corner stays."""
        self.begin()
        self.mode("box")
        self.mouse(-5.4, 0)
        self.mouse(-2, -6, click=False)
        self.assertEqual(spy.polygon.bbox(), B(-5400, -6000, -5400, 0))
        self.mouse(-2, -6)
        self.assertEqual(self.top.shapes(self.index).size(), 1)
        self.mouse(-8, -6)
        self.assertEqual(str((self.shapes() - self.old).bbox()), "(-8000,-6000;-5400,0)")
        self.assertEqual(self.top.shapes(self.index).size(), 2)

    def test_orthogonal_corner(self):
        """The scene of the owner. An orthogonal drawing goes around the last corner and stops in front of the area."""
        for named in (True, False):
            self.begin(named=named)
            self.mode("polygon")
            for at in ((-14, 5), (-14, 0), (-12, 0), (-12, -3)):
                self.mouse(*at)
            self.mouse(-4.54, 0, click=False)
            self.mouse(-4.54, -3)
            self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
            corners = hooks.area.points
            self.assertEqual([str(p) for p in corners], ["-14000,5000", "-14000,0", "-12000,0",
                                                          "-12000,-3000", "-5400,-3000"])
            self.key(qt.Key_Escape)
            self.doCleanups()

    PIECES = [B(-9000, -9000, -4000, -5000), B(3000, -8000, 9000, -3000), B(-8000, 3000, -5000, 9000), B(2000, 4000, 9000, 7000)]

    def spread(self, layer, angle="ortho"):
        """Four pieces of metal: three nets, and the second piece without one."""
        self.begin(layer, metal=self.PIECES[0], angle=angle)
        for i, piece in enumerate(self.PIECES[1:]):
            if i:
                editor.put(self.top, "N" + str(i), {layer: R(piece)})
            else:
                self.top.shapes(self.index).insert(piece)
        self.ed.refresh()
        gui.settle()

    def canvas_width(self, width):
        window = gui.window
        self.addCleanup(window.resize, window.width, window.height)
        window.resize(window.width + width - self.canvas.width, window.height + 824 - self.canvas.height)
        gui.settle()
        self.view.zoom_box(pya.DBox(-24, -17, 18, 17))
        gui.settle()
        self.assertEqual((self.canvas.width, self.canvas.height), (width, 824))

    def test_half_step_after_a_diagonal(self):
        """#556 The last diagonal ends between edit grid lines. Do not step over the wall."""
        self.spread("M2", "diagonal")
        for width in (1054, 1053, 1055, 908):
            with self.subTest(width=width):
                self.canvas_width(width)
                self.mode("polygon")
                for at in ((-1.33, 11.72), (-1.99, 2.78), (12.91, 5.85), (-4.35, -4.04)):
                    self.mouse(*at, click=False)
                    self.mouse(*at)
                before = list(hooks.area.points)
                self.assertEqual(len(before), 4)
                self.mouse(4.84, -2.02, click=False)
                self.mouse(4.84, -2.02)
                points = hooks.area.points
                self.assertEqual(points[:-1], before)
                if width == 908:
                    self.assertTrue(self.PIECES[1].contains(points[-1]))  # Actual contact.
                else:
                    self.assertEqual(before[-1], P(-5575, -2825))
                    self.assertEqual(points[-1], before[-1])  # No edge at a gap of 0.175 µm.
                self.key(qt.Key_Return)
                self.assertEqual(self.top.shapes(self.index).size(), 4)
                self.key(qt.Key_Escape)

    def test_spacing_without_a_width_fault(self):
        """One loose piece. A plain trapezoid with a 1.15 µm gap breaks spacing alone."""
        self.begin("M2", named=False, metal=self.PIECES[1], angle="diagonal")
        self.canvas_width(1054)
        self.view.set_config("edit-grid", "0.1")  # The half step is on the 50 nm manufacturing grid.
        self.addCleanup(setattr, panel.snap, "checked", True)
        for snap in (True, False):
            panel.snap.checked = snap
            self.mode("polygon")
            for point in ((-12, 9), (-12, 3.6), (-6.5, -1.8)):
                self.mouse(*point)
            before = list(hooks.area.points)
            self.assertEqual(before[-1], P(-6550, -1850))
            self.mouse(11, -2, click=False)
            preview = distance(spy.polygon, self.metal)
            self.mouse(11, -2)
            self.assertEqual(hooks.area.points[:-1], before)
            if snap:
                self.assertGreaterEqual(preview, SPACE["M2"])
                self.assertEqual(hooks.area.points[-1], before[-1])
                self.key(qt.Key_Backspace)
                self.assertEqual(hooks.area.points, before)
            else:
                # The unfinished edge may still join this metal. The full
                # check at Enter must independently reject the actual gap.
                self.assertEqual(preview, 1150)
                self.mouse(11, 9, click=False)
                self.assertEqual([f.rule for f in hooks.faults], ["M2.S1"])
                self.key(qt.Key_Return)
                self.assertIn("M2.S1", panel.status.text)
                self.assertEqual(self.top.shapes(self.index).size(), 1)
            self.key(qt.Key_Escape)

    def test_contact_and_provisional_closing_edge(self):
        """Only clicked edges are fixed. A provisional return can still move, and actual contact is legal."""
        self.begin("M2", named=False, metal=self.PIECES[1])
        for points in (((-12, 9), (-12, -3), (7, -3), (7, 9)),
                       ((-12, -2), (-12, 9), (11, 9), (11, 1), (-1, 1), (-1, -2))):
            self.mode("polygon")
            fixed = []
            for x, y in points:
                self.mouse(x, y, click=False)
                if (x, y) == (11, 9):
                    self.assertIn("M2.S1", [f.rule for f in hooks.faults])
                self.mouse(x, y)
                fixed.append(P(1000 * x, 1000 * y))
                self.assertEqual(hooks.area.points, fixed)
            self.key(qt.Key_Return)
            self.assertEqual(self.top.shapes(self.index).size(), 2, panel.status.text)
            self.assertTrue((self.shapes() ^ (R(self.metal) + R(pya.Polygon(fixed)))).is_empty())
            gui.window.call_menu("cm_undo")
            gui.settle()
            panel.tick()
            self.assertTrue((self.shapes() ^ R(self.metal)).is_empty())

    def test_random_boxes(self):
        """The box also stays off all metal that it would only cover. The pointer has to be on it."""
        rng, joined = random.Random(4030), 0
        for layer in ("M1", "M2"):
            self.spread(layer)
            for _ in range(60):
                a, b = ((rng.uniform(-13, 13), rng.uniform(-13, 13)) for _ in range(2))
                with self.subTest(layer=layer, start=a, end=b):
                    self.mode("box")
                    self.mouse(*a)
                    start = hooks.area.points[0]
                    self.mouse(*b, click=False)
                    at = native_snap.hover_grid(self.ed, panel.tracking.pointer)
                    for piece in self.PIECES:
                        if piece.contains(start) or piece.contains(at):
                            joined += 1
                            continue
                        far = distance(spy.polygon, piece)
                        # Between two pieces the box can stay at its first corner.
                        self.assertGreaterEqual(SPACE[layer] if far is None else far, SPACE[layer] - 1, (str(start), str(spy.polygon)))
                self.key(qt.Key_Escape)
            self.doCleanups()
        print(f"RATE undecided: 120 boxes, {joined} contacts")

    @shards.split
    def test_random_polygons(self):
        """Clicks anywhere around four pieces of metal. No corner and no edge is too close to one it does not touch."""
        pieces = self.PIECES
        rng, corners, joined = random.Random(403), 0, 0
        rounds = [(layer, angle, [[(rng.uniform(-13, 13), rng.uniform(-13, 13)) for _ in range(5)] for _ in range(20)])
                  for layer in ("M1", "M2") for angle in ("ortho", "any", "diagonal")]
        for layer, angle, rounds in shards.part(rounds):
            self.spread(layer, angle)
            for places in rounds:
                with self.subTest(layer=layer, angle=angle, places=[(round(x, 2), round(y, 2)) for x, y in places]):
                    self.mode("polygon")
                    for at in places:
                        self.mouse(*at, click=False)
                        self.mouse(*at)
                    points = list(hooks.area.points)
                    edges = pya.Edges([pya.Edge(a, b) for a, b in zip(points, points[1:]) if a != b])
                    # Without a legal place the corner stays at the last click.
                    for piece in pieces if not edges.is_empty() else ():
                        region = R(piece)
                        if not (edges & region).is_empty() or any(piece.contains(p) for p in points):
                            joined += 1
                            continue
                        # One unit for a slanted side of the area between two grid points.
                        near = min(pya.EdgePair(e, f).distance() for e in edges.each() for f in region.edges().each())
                        self.assertGreaterEqual(near, SPACE[layer] - 1, [str(p) for p in points])
                    corners += len(points)
                self.key(qt.Key_Escape)
            self.doCleanups()
        print(f"RATE undecided: {corners} corners, {joined} contacts, no other metal closer than the minimum spacing")

    def test_back_over_the_last_edge(self):
        """At 45° the automatic closing corner can fall on the pointer. The other metal keeps its distance."""
        self.spread("M2", "diagonal")
        self.mode("polygon")
        for at in ((-5.09, 1.81), (6.06, -12.52), (-7.92, .93)):
            self.mouse(*at, click=False)
            self.mouse(*at)
        self.assertEqual([str(p) for p in hooks.area.points], ["-5000,1000", "1000,-5000", "1000,-5000"])
        self.key(qt.Key_Escape)

    def test_no_landmark_from_outside(self):
        """Far out, the edges of the metal are only a few pixels from the border. They do not attract either."""
        self.begin()
        for tool in ("box", "polygon"):
            self.mode(tool)
            self.mouse(-22, 14)
            self.view.zoom_box(pya.DBox(-90, -60, 90, 60))
            gui.settle()
            for i in range(60, 0, -1):
                self.mouse(-4 - i / 10, 0, click=False)
                if not self.on_metal():
                    self.assertGreaterEqual(distance(spy.polygon, METAL), 1400, (tool, i, panel.status.text))
            self.key(qt.Key_Escape)
            self.view.zoom_box(pya.DBox(-24, -17, 18, 17))
            gui.settle()

    def test_own_net_as_before(self):
        """From metal of the same net the wire and the box still go on to join it, before the pointer is there."""
        self.begin()
        editor.put(self.top, "VDD", {"M1": R(B(-20000, -2000, -16000, 2000))})
        self.ed.refresh()
        gui.settle()
        for tool in ("path", "box"):
            with self.subTest(tool=tool):
                self.mode(tool)
                self.mouse(-18, 0)
                self.mouse(-5.2, 3 if tool == "box" else 0, click=False)
                self.assertEqual(spy.polygon.bbox().right, METAL.left - 1400, panel.status.text)
                self.mouse(-4.3, 3 if tool == "box" else 0, click=False)
                self.assertGreaterEqual(spy.polygon.bbox().right, METAL.left, panel.status.text)
                self.key(qt.Key_Escape)


if __name__ == "__main__":
    suite = unittest.TestSuite(UndecidedNet(n) for n in vars(UndecidedNet) if n.startswith("test_"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Undecided net failed")
