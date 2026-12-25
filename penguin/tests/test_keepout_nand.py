# SPDX-License-Identifier: GPL-3.0-or-later
"""#294 Wires beside the real wires of a drawn NAND end up at the exact spacing.

The pointer runs roughly along a wire of another net, some pixels too close or
too far. Both clicks are ordinary clicks in the default mode.
"""
# penguin: default mode
import os
from pathlib import Path
import sys
import tempfile

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import D, editor, main, panel, qt, window
from test_draw_nand import Nand
from test_drawing_boundaries import compare

B, R = pya.Box, pya.Region
WIDTH = {"M1": 1800, "M2": 3000}
SPACE = {"M1": 1400, "M2": 2000}
GOAL = .95


class BesideNand(Nand):
    def test_draw(self):
        self.wires()
        self.beside()

    def devices(self):
        super().devices()
        self.between()
        self.zoom(-42, -20, 95, 62)

    def between(self):
        """Polygon and Box from above, with the pointer between the source and the drain of a transistor."""
        a, b = self.at("M7.S"), self.at("M7.D")
        x, y = (a.x + b.x) / 2, a.y
        metal = self.metal("M1").merged()
        left, = (p.bbox() for p in metal.each() if p.inside(a.to_itype(.001)))
        side = left.left - SPACE["M1"]
        self.zoom(x - 20, y - 15, x + 20, y + 20)
        for tool in ("polygon", "box"):
            for dx in (-.4, 0, .3, .5):
                with self.subTest(tool, dx=dx):
                    old, before = self.revision, self.metal("M1")
                    self.tool(tool, "M1")
                    if tool == "polygon":  # Around the same place, one corner after the other
                        self.click(x - 5.2, y + 13.2)
                    self.click(x - 7.2, y + 13.2)
                    if tool == "polygon":
                        self.click(x - 7.2, y)
                    self.hover(x - 6, y + 5)
                    self.click(x + dx, y, double=tool == "polygon")
                    self.ready()
                    self.assertNotEqual(self.revision, old, panel.status.text)
                    drawn = self.metal("M1") - before
                    self.assertEqual(drawn.bbox().right, side, panel.status.text)
                    self.assertFalse([v for v in panel.require().issues if v.rule not in ("OPEN", "UNKNOWN")])
                    self.key(qt.Key_Escape)
                    self.menu("cm_undo")
                    self.ready()
                    self.assertEqual(self.revision, old)

    def lanes(self, layer):
        """Straight wire sides with room for one more wire at the exact spacing."""
        work, width, space = self.ed.base, WIDTH[layer], SPACE[layer]
        metal = R(self.top.begin_shapes_rec(self.top.layout().layer(*editor.LAYERS[layer]))).merged()
        cuts = R()
        for k in ("V1", "CO") if layer == "M1" else ("V1",):
            cuts += R(self.top.begin_shapes_rec(self.top.layout().layer(*editor.LAYERS[k])))
        near = metal.sized(space - 5)
        for edge in metal.edges().each():
            d = edge.d()
            if edge.length() < 7000 or d.x and d.y:
                continue
            # The metal is on the right of its edges.
            out = pya.Vector(-d.y, d.x) * (1 / d.length())
            inset = (1000 if d.length() < 14000 else 5000) / d.length()  # Clear of the vias at the ends.
            a, b = edge.p1 + d * inset, edge.p2 - d * inset
            lane = B(a + out * space, b + out * (space + width))
            if (R(lane) & (near + cuts)).is_empty() and lane.width() and lane.height():
                yield work.probe(layer, edge.p1 - out * 10), a, b, out, lane

    def beside(self):
        self.zoom(-42, -20, 95, 62)
        pixel = 1 / self.view.viewport_trans().mag
        hooks = panel.stock_preview
        clean = exact = tried = 0
        results = {"M1": [], "M2": []}
        for layer in WIDTH:
            lanes = list(self.lanes(layer))
            print("LANES", layer, len(lanes), flush=True)
            self.assertTrue(lanes)
            self.tool("path", layer, WIDTH[layer] / 1000)
            for i, (nets, a, b, out, lane) in enumerate(lanes[:10]):
                for first, last in ((-4, -3), (3, -6), (-3, 4))[i % 3:][:2]:
                    ideal = SPACE[layer] + WIDTH[layer] / 2
                    p, q = ((end + out * ideal).to_dtype(.001) + pya.DVector(out.x, out.y) * (away * pixel)
                            for end, away in ((a, first), (b, last)))
                    tried += 1
                    old, before = self.revision, self.metal(layer)
                    self.click(p.x, p.y)
                    self.hover(q.x, q.y)
                    path = hooks.steer.result and str(hooks.steer.result.path)
                    red = bool(hooks.faults)
                    self.click(q.x, q.y, double=True)
                    self.ready()
                    drawn = self.metal(layer) - before
                    fine = not red and self.revision != old and not [
                        v for v in panel.require().issues if v.rule not in ("OPEN", "UNKNOWN")]
                    clean += fine
                    gap = min((abs((e.p1.x - a.x) * out.x + (e.p1.y - a.y) * out.y) for e in drawn.edges().each()),
                              default=None)
                    exact += fine and gap == SPACE[layer]
                    if not fine or gap != SPACE[layer]:
                        print("MISS", layer, sorted(nets), a, b, out, (first, last), gap, str(p), str(q), path, panel.status.text)
                    if fine:
                        results[layer].append(before + drawn)
                    self.key(qt.Key_Escape)
                    if self.revision != old:
                        self.menu("cm_undo")
                        self.ready()
                    self.assertEqual(self.revision, old)
                    self.tool("path", layer, WIDTH[layer] / 1000)
        print(f"RATE beside NAND wires: legal {clean}/{tried}, exact spacing {exact}/{tried}", flush=True)
        for layer, regions in results.items():
            shapes = [(layer, p.moved(200000 * i, 0)) for i, r in enumerate(regions) for p in r.merged().each()]
            local, deck = compare(Path(tempfile.mkdtemp(prefix="deck-", dir=os.environ.get("PENGUIN_RESULTS"))), shapes)
            self.assertFalse(set(local) | set(deck))
        self.assertGreaterEqual(clean, GOAL * tried)
        self.assertGreaterEqual(exact, GOAL * tried)

    def metal(self, layer):
        shapes = self.top.begin_shapes_rec(self.top.layout().layer(*editor.LAYERS[layer]))
        return R(shapes).remove_properties().merged()


if __name__ == "__main__":
    main(BesideNand)
