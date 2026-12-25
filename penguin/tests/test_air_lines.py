# SPDX-License-Identifier: GPL-3.0-or-later
"""Lines of missing connections end on the closest real metal, also after edits by mouse."""
# penguin: default mode
from itertools import combinations
from math import hypot
from pathlib import Path
import random
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, editor, main, panel
from penguin import air_lines, net_guides
from penguin.physical import Anchor, Physical

P, B = pya.Point, pya.Box


def reference(a, b):
    """Distance of two polygons, measured the slow way."""
    if not (pya.Region(a) & pya.Region(b)).is_empty():
        return 0
    def onto(e, p):
        dx, dy = e.x2 - e.x1, e.y2 - e.y1
        t = max(0, min(1, ((p.x - e.x1) * dx + (p.y - e.y1) * dy) / (dx * dx + dy * dy)))
        return hypot(e.x1 + t * dx - p.x, e.y1 + t * dy - p.y)
    return min(onto(e, p) for u, v in ((a, b), (b, a)) for e in u.each_edge() for p in v.each_point_hull())


def landings(state, key):
    """M1 and M2. Only a piece without them ends on its poly, beside the diffusion."""
    net = state._circuit.net_by_cluster_id(key)
    m1, m2, poly = (state._ext.shapes_of_net(net, state._conductors[k], True) for k in ("M1", "M2", "GC"))
    beside = poly - state.layers["AN"] - state.layers["AP"]
    return [p for r in ((m1, m2) if not (m1 + m2).is_empty() else (beside,)) for p in r.each_merged()]


def inside(metal, point, depth=1):
    """All around the point is metal of one piece."""
    return (pya.Region(B(point, point).enlarged(depth)) - pya.Region(metal)).is_empty()


def part(key, polygon, depth=0):
    return air_lines.Part(key, polygon, polygon.bbox(), depth)


def shortest(pieces, distance):
    """Length of the smallest tree, by trying every pair."""
    sets, length = air_lines.Sets(), 0
    for d, a, b in sorted((min(distance(p, q) for p in pieces[a] for q in pieces[b]), a, b)
                          for a, b in combinations(pieces, 2)):
        if sets.join(a, b):
            length += d
    return length


class Lines(Drawing):
    example = "nand"

    def agree(self):
        """Every line is as short as the metal allows, for every net."""
        state, found = panel.require().base, 0
        for net, groups in state._groups.items():
            metal = {key: landings(state, key) for key in groups}
            lines = state.flightlines(net)
            self.assertEqual(len(lines), len(groups) - 1, net)
            for _, p, q in lines:
                owners = [{key for key, items in metal.items() if any(m.inside(end) for m in items)} for end in (p, q)]
                self.assertTrue(owners[0] and owners[1] and owners[0] | owners[1] != owners[0] & owners[1], (net, p, q))
            self.assertAlmostEqual(sum(p.distance(q) for _, p, q in lines), shortest(metal, reference), delta=2, msg=net)
            found += len(lines)
        drawn = sorted((net, str(e)) for net, e, _ in panel.flights)
        self.assertEqual(drawn, sorted((net, str(pya.Edge(p, q))) for net, p, q in state.flightlines()))
        # What is drawn goes on into the metal of the same two pieces.
        for net, edge, line in panel.flights:
            if isinstance(line.shape, pya.DEdge):
                shape = line.shape.to_itype(self.ed.dbu)
                for near, end in ((edge.p1, shape.p1), (edge.p2, shape.p2)):
                    self.assertTrue(any(m.inside(near) and inside(m, end) for key in state._groups[net]
                                        for m in landings(state, key)), (net, str(edge), str(shape),
                                     [str(m) for key in state._groups[net] for m in landings(state, key)]))
        return found


class AirLines(Lines):
    def test_draw(self):
        self.zoom(-50, -40, 130, 100)
        self.place(M3=(20, 0), M2=(62, 0), M7=(20, 34), M1=(62, 34))
        self.zoom(-42, -20, 95, 62)
        at = self.at
        self.agree()
        for low, high in (("M3.G", "M7.G"), ("M2.G", "M1.G")):
            self.path(at(low), at(high))
        drain = at("M2.D")
        self.path(drain, at("M1.D"))
        self.path(at("port.Y"), (drain.x, at("port.Y").y))
        before = self.agree()
        self.shot("wired")
        # The wires stay behind. The line spans the gap to them, not the 25 µm back to a pin.
        self.move_device("M2", 9, -3)
        self.assertGreater(self.agree(), before)
        self.assertTrue(any(p.distance(q) < 10000 for _, p, q in panel.require().base.flightlines("Y")))
        self.shot("moved")
        # A wire that no longer has a device keeps its net and is a partner.
        self.erase((drain.x, 24))
        self.agree()
        self.shot("erased")
        # Cut a wire in the middle: the line spans just the cut.
        gate = at("M7.G").x
        self.tool("select")
        self.menu("cm_undo")
        self.ready()
        self.cut(pya.Box(round(1000 * gate) - 3000, 10000, round(1000 * gate) + 3000, 14000))
        self.agree()
        # The mouse can miss the asked place by a pixel.
        self.assertTrue(any(abs(p.distance(q) - 4000) <= 200 for _, p, q in panel.require().base.flightlines("A")))
        self.shot("cut")

    def cut(self, box):
        """Erase with a Box, like a user with Add set to Erase."""
        self.view.set_config("combine-mode", "erase")
        try:
            unit = self.ed.dbu
            self.box((box.left * unit, box.bottom * unit), (box.right * unit, box.top * unit))
        finally:
            self.view.set_config("combine-mode", "add")


class GatePad(Lines):
    def test_gate_pad(self):
        """A gate over the end of a wire is no place to connect. Its contact pad is."""
        self.zoom(-50, -40, 130, 100)
        self.place(M3=(20, 0), M2=(62, 0), M7=(20, 34), M1=(62, 34))
        self.path(self.at("M3.G"), self.at("M7.G"))
        for step, (dx, dy) in enumerate(((6, -15), (-9, 4))):
            self.move_device("M7", dx, dy)
            self.agree()
            self.shot(f"gate-{step}")
            state = panel.require().base
            for net, p, q in state.flightlines():
                for end in (p, q):
                    spot = pya.Region(pya.Box(end, end).enlarged(1))
                    self.assertFalse(((state.layers["M1"] + state.layers["M2"]) & spot).is_empty(), (net, end))


class Metal(unittest.TestCase):
    def test_random_metal(self):
        """The search and its shortcut give the smallest tree, for boxes and slanted outlines."""
        rng = random.Random(326)
        for turn in range(25):
            parts = []
            for i in range(rng.choice((2, 5, 14))):
                for _ in range(rng.randint(1, 3)):
                    x, y, w, h = (rng.randrange(0, 60000, 100), rng.randrange(0, 60000, 100),
                                  rng.randrange(1000, 9000, 100), rng.randrange(1000, 20000, 100))
                    outline = [P(x, y), P(x + w, y), P(x + w + rng.choice((0, h)), y + h), P(x, y + h)]
                    parts.append(part(i, pya.Polygon(outline), 450))
            pieces = {}
            for key, p, *_ in parts:
                pieces.setdefault(key, []).append(p)
            wanted = shortest(pieces, reference)
            links = air_lines.tree([air_lines.Field(parts)])
            self.assertEqual(len(links), len(pieces) - 1)
            self.assertAlmostEqual(sum(link[0] for link in links), wanted, delta=1.5 * len(links))
            for d, p, q, a, b in links:
                self.assertAlmostEqual(d, p.distance(q), delta=1)
                shape = air_lines.shape((d, p, q, a, b), 100)
                if isinstance(shape, pya.Edge):
                    self.assertTrue(inside(a.polygon, shape.p1) and inside(b.polygon, shape.p2), (a, b, shape))
            still = air_lines.Field(p for p in parts if p.key % 3)
            links = air_lines.extend(still, air_lines.tree([still]),
                                     [p for p in parts if not p.key % 3], air_lines.Sets())
            self.assertAlmostEqual(sum(link[0] for link in links), wanted, delta=1.5 * len(pieces))

    def test_ends_inside(self):
        """A line ends half of the smallest wire inside the metal, or in the middle of what is narrower."""
        def end(polygon, p, q, depth=900):
            polygon = polygon if isinstance(polygon, pya.Polygon) else pya.Polygon(polygon)
            found = air_lines.inward(polygon, P(*p), P(*q), depth)
            self.assertTrue(inside(polygon, found), (polygon, found))
            return found.x, found.y
        # Wide metal, with the partner beside it and across its corner.
        wide = B(0, 0, 50000, 20000)
        self.assertEqual(end(wide, (50000, 10000), (60000, 10000)), (49100, 10000))
        self.assertEqual(end(wide, (50000, 20000), (60000, 30000)), (49100, 19100))
        # The end and the side of a smallest wire: its center line.
        wire = B(0, 0, 50000, 1800)
        self.assertEqual(end(wire, (50000, 900), (60000, 900)), (49100, 900))
        self.assertEqual(end(wire, (20000, 1800), (20000, 9000)), (20000, 900))
        # A pad and something thinner than allowed.
        self.assertEqual(end(B(0, 0, 1000, 1000), (1000, 500), (9000, 500)), (500, 500))
        self.assertEqual(end(B(0, 0, 50000, 600), (20000, 600), (20000, 9000)), (20000, 300))
        # A bent wire, at its outer corner, at one leg, and one below the smallest width.
        for width in (1800, 1000, 4000):
            reach, bent = min(900, width // 2), pya.Path([P(0, 0), P(20000, 0), P(20000, 20000)], width).polygon()
            for p, q, wanted in (((20000 + width // 2, 10000), (40000, 10000), (20000 + width // 2 - reach, 10000)),
                                 ((20000 + width // 2, -width // 2), (40000, -20000),
                                  (20000 + width // 2 - reach, reach - width // 2)),
                                 ((10000, -width // 2), (10000, -9000), (10000, reach - width // 2))):
                found = end(bent, p, q)
                self.assertLess(P(*found).distance(P(*wanted)), 40, (width, p, found, wanted))
        slanted = pya.Path([P(0, 0), P(20000, 0), P(30000, 10000)], 1800).polygon()
        x, y = end(slanted, (25636, 4364), (40000, -10000))
        self.assertLess(P(x, y).distance(P(25000, 5000)), 60)
        # A pad below a wire. The wire is closer to the partner, the end stays beside the corner.
        gate = (pya.Region(B(0, 0, 2600, 2600)) + pya.Region(B(400, 2600, 2200, 20000))).merged()[0]
        x, y = end(gate, (2600, 2600), (6000, 4200))
        self.assertTrue(x >= 1299 and 1700 <= y <= 2600, (x, y))
        # A narrow arm of wide metal: the line stays in the arm.
        comb = (pya.Region(B(0, 0, 30000, 30000)) + pya.Region(B(30000, 14500, 40000, 15500))).merged()[0]
        x, y = end(comb, (40000, 15000), (50000, 15000))
        self.assertTrue(x > 39000 and abs(y - 15000) < 40, (x, y))

    def test_straight(self):
        """A corner chosen as the closest point does not tilt a line that can be straight."""
        def shape(first, second):
            a, b = part("a", pya.Polygon(first), 900), part("b", pya.Polygon(second), 900)
            return air_lines.shape((*air_lines.closest(a.polygon, b.polygon), a, b), 100)
        pad, tall, ell = B(0, 0, 2600, 2600), B(9000, -5000, 12000, 1000), pya.Polygon(
            [P(9000, -5000), P(9000, 9000), P(12000, 9000), P(12000, -3000), P(20000, -3000), P(20000, -5000)])
        for second in (tall, ell):
            for edge in (shape(pad, second), shape(second, pad).swapped_points()):
                self.assertEqual(abs(edge.dy()) > 2, second is tall, edge)
                self.assertTrue(edge.x1 == 1700 and 9899 <= edge.x2 <= 9900, edge)
        self.assertEqual(str(shape(tall, pad)), "(9900,100;1700,900)")

    def test_poly(self):
        """Poly without a contact is an end only beside the diffusion, or for a wire on poly."""
        layout = pya.Layout()
        layout.dbu = .001
        top = layout.create_cell("TOP")
        def draw(layer, *box):
            top.shapes(layout.layer(*editor.LAYERS[layer])).insert(B(*box))
        draw("GC", 0, 0, 2000, 30000)
        draw("AN", -5000, 5000, 7000, 25000)
        draw("M1", 20000, 14000, 24000, 16000)
        draw("GC", 12000, 14000, 24000, 16000)
        draw("CO", 21500, 14500, 22500, 15500)
        anchors = [Anchor("A", "GC", P(1000, 1000)), Anchor("A", "M1", P(20500, 15000))]
        state = Physical(top, anchors, editor.PROCESS)
        def ends(**extra):
            (_, p, q), = state.flightlines("A", **extra)
            return sorted((p, q), key=lambda p: p.x)
        self.assertEqual([p.x for p in ends()], [2000, 20000])
        self.assertIn(ends()[0].y, (5000, 25000))
        self.assertEqual([p.x for p in ends(drawn="GC")], [2000, 12000])
        self.assertEqual([p.x for p in ends(drawn="M2")], [2000, 20000])
        # A guide of a Path on M1 or GC follows the same rule.
        joined = {state._cluster("GC", P(1000, 1000))}
        tip = pya.Polygon(B(2000, 15000, 2000, 15000))
        self.assertEqual([air_lines.nearest(net_guides.ends(state, "A", joined, k), tip)[0] for k in ("M1", "GC")],
                         [18000, 10000])

    def test_layers_and_unknown_metal(self):
        """Another layer counts. Metal without a net does not."""
        layout = pya.Layout()
        layout.dbu = .001
        top = layout.create_cell("TOP")
        def draw(layer, *box):
            top.shapes(layout.layer(*editor.LAYERS[layer])).insert(B(*box))
        draw("M1", 0, 0, 20000, 2000)
        draw("M2", 25000, 0, 60000, 2000)
        draw("M1", 50000, 30000, 60000, 32000)
        draw("M1", 21500, 0, 24000, 2000)  # Nobody knows its net.
        anchors = [Anchor("A", "M1", P(1000, 1000)), Anchor("A", "M2", P(59000, 1000)), Anchor("A", "M1", P(51000, 31000))]
        state = Physical(top, anchors, editor.PROCESS)
        self.assertEqual([sorted((str(p), str(q))) for _, p, q in state.flightlines()],
                         [["20000,1000", "25000,1000"], ["55000,2000", "55000,30000"]])
        # The lines go on into the metal: 0.9 µm on M1, 1.5 µm or to the middle on M2.
        self.assertEqual({str(shape) for *_, shape in state.flights()},
                         {"(19100,1000;26500,1000)", "(55000,30900;55000,1000)"})
        # The guide of a Path looks at the same metal.
        start = state._cluster("M1", P(1000, 1000))
        _, open_ = net_guides.metal(state, "A", {start}, P(1000, 1000))
        d, point, target = air_lines.nearest(open_, pya.Polygon(B(20000, 1000, 20000, 1000)))
        self.assertEqual((d, str(point), target.layer), (5000, "25000,1000", "M2"))
        # Joined pieces count as one.
        end = state._cluster("M2", P(59000, 1000))
        self.assertEqual(len(state.flightlines("A", {start, end})), 1)
        # Overlap on two layers needs a via there, so the place is still shown.
        draw("M2", 55000, 0, 58000, 40000)
        state = Physical(top, anchors, editor.PROCESS)
        lines = state.flightlines()
        self.assertIn(("56500,31000", "56500,31000"), [(str(p), str(q)) for _, p, q in lines])
        # The frame stays on the overlap.
        self.assertIn("(56000,30500;57000,31500)", {str(shape) for *_, shape in state.flights()})


main(AirLines)
main(GatePad)
if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Metal)).wasSuccessful():
    raise RuntimeError("Air lines failed")
