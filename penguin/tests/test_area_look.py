# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#392 The gray area ends at the exact minimum spacing. What is drawn touches it where it stops.

Real mouse events (synthetic Qt events, offscreen).
"""
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_keepout as base
from test_path_keepout import B, R, SPACE, WIDTH, gui, hooks, panel, qt, window
from penguin import closed_area, snap_marks

WALL = B(-3000, -8000, 5000, 4000)
LOOKS = closed_area.SOLID, closed_area.RIM, closed_area.HATCH


class AreaLook(base.PathKeepout):
    def begin(self, layer="M1", tool="path", width=None):
        self.start(layer, [WALL], angle="ortho")
        self.view.set_config("edit-grid", "0.05")
        if width:
            self.view.set_config("edit-path-width", str(width / 1000))
        self.mode(tool)

    def gap(self, metal, layer):
        """How far the metal can grow until it enters the gray. None if it is already inside."""
        closed = hooks.steer._place(self.ed, self.ed.base, layer, WIDTH[layer], 0, "A").closed
        if not (metal & closed).is_empty():
            return None
        return next(k for k in range(0, 3000, 5) if not (metal.sized(k + 5) & closed).is_empty())

    def pixels(self):
        gui.settle()
        return self.canvas.grab().toImage()

    def test_exact_spacing(self):
        """The same area for every width and tool, and the place where the wire stops stays wider."""
        for layer in WIDTH:
            seen = []
            for width in (WIDTH[layer], WIDTH[layer] + 400):
                self.begin(layer, width=width)
                self.mouse(-17, 0)
                self.mouse(-12, 0, click=False)
                area = hooks.steer.area
                self.assertEqual(str(area.closed.bbox()), str(WALL.enlarged(SPACE[layer])))
                self.assertEqual(str(area.region.bbox()), str(WALL.enlarged(SPACE[layer] + width // 2)))
                window_, lit = hooks.steer.lit()
                gray = R(window_) - lit
                self.assertTrue((gray & R(WALL)).is_empty())  # The metal keeps its pattern.
                self.assertTrue((gray ^ (area.closed - R(WALL))).is_empty())
                seen.append(str(area.closed))
                self.key(qt.Key_Escape)
            self.assertEqual(seen[0], seen[1])
            self.begin(layer, "box")
            self.mouse(-15, 8)
            self.mouse(-9, 10, click=False)
            # Without a net it is around the pad of the start as well.
            beside = [p for p in hooks.corner.area.closed.each() if p.bbox().right > WALL.left]
            self.assertEqual([str(p.bbox()) for p in beside], [str(WALL.enlarged(SPACE[layer]))])
            self.key(qt.Key_Escape)

    def test_wire_touches_the_gray(self):
        """Beside the metal the side of the wire is on the border, at every width."""
        for layer in WIDTH:
            for width in (WIDTH[layer], WIDTH[layer] + 400):
                with self.subTest(layer=layer, width=width):
                    self.begin(layer, width=width)
                    self.mouse(-17, 0)
                    self.mouse(1, WALL.top / 1000 + 1, click=False)
                    wire = R(hooks.steer.result.path.polygon())
                    self.assertEqual(self.gap(wire, layer), 0)
                    self.key(qt.Key_Escape)

    def test_head_on(self):
        """The flush end touches the gray. Half a width before it, where the wire can turn, is the hatched line."""
        self.begin()
        self.mouse(-17, 0)
        self.mouse(-3.5, 0, click=False)
        wire = R(hooks.steer.result.path.polygon())
        self.assertEqual(self.gap(wire, "M1"), 0)
        self.assertFalse([m for m in hooks.guides if type(m) is snap_marks.Stop and not m._destroyed()])
        self.mouse((self.end().x - WIDTH["M1"] // 2) / 1000, 0, click=False)
        wire = R(hooks.steer.result.path.polygon())
        self.assertEqual(self.gap(wire, "M1"), WIDTH["M1"] // 2)
        mark, = [m for m in hooks.guides if type(m) is snap_marks.Stop and not m._destroyed()]
        self.assertAlmostEqual(mark.at.x, self.end().x / 1000)

    def test_via_touches_the_gray(self):
        """The pad of a via is wider than the wire. Its side is on the same border."""
        self.begin()
        self.mouse(-17, 0)
        self.mouse(-17, 12)
        self.mouse(-1, 12)
        self.mouse(-1, 6, click=False)
        window.menu().action("@secrets.via_up").trigger()
        gui.settle()
        pad = next(iter(panel.via_options)).pads["M1"]
        self.assertGreater(2 * pad, WIDTH["M1"])
        self.mouse(-1, 5.5, click=False)
        self.mouse(-1, 5.5)
        inst, = [i for i in self.top.each_inst()]
        at = inst.trans.disp
        self.assertEqual(self.gap(R(B(at.x - pad, at.y - pad, at.x + pad, at.y + pad)), "M1"), 0)

    def test_looks(self):
        """One value changes the appearance. All are clearer than the first gray, and leave no trace."""
        self.assertIn(closed_area.LOOK, LOOKS)
        self.addCleanup(setattr, closed_area, "LOOK", closed_area.LOOK)
        for background in ("#000000", "#ffffff"):
            seen = []
            for look in LOOKS:
                closed_area.LOOK = look
                self.begin()
                self.view.set_config("background-color", background)
                self.mouse(-17, 0)
                self.mouse(-12, 6, click=False)
                shown = self.pixels()
                self.key(ord("A"))
                plain = self.pixels()
                height = shown.height()
                scale = height / self.view.viewport_height()
                q = self.view.viewport_trans() * pya.DPoint(-4.4 + .02, 0)
                x, y = round(q.x * scale), height - 1 - round(q.y * scale)

                def light(image, px, py):
                    c = pya.QColor(image.pixel(px, py))
                    return (c.red + c.green + c.blue) / 3
                # The mean over the gap beside the metal, without the border line and the metal.
                inner = [(px, py) for px in range(x + 3, x + 15) for py in range(y - 20, y + 20)]
                change = sum(abs(light(shown, *p) - light(plain, *p)) for p in inner) / len(inner)
                edge = max(abs(light(shown, px, y) - light(plain, px, y)) for px in range(x - 3, x + 4))
                metal = self.view.viewport_trans() * pya.DPoint(1, -2)
                mx, my = round(metal.x * scale), height - 1 - round(metal.y * scale)
                self.assertEqual([shown.pixel(mx + i, my + j) for i in range(20) for j in range(20)],
                                 [plain.pixel(mx + i, my + j) for i in range(20) for j in range(20)])
                self.assertGreater(change, 26, (background, look))
                if look.rim:
                    self.assertGreater(edge, change + 20, (background, look))
                seen.append(shown)
                self.key(ord("A"))
                self.key(qt.Key_Escape)
            self.assertFalse(any(seen[i] == seen[j] for i, j in ((0, 1), (0, 2), (1, 2))))

    def test_painted_once(self):
        """Motions copy the picture of the lines. A new view or the end of the drawing changes it."""
        self.begin()
        self.mouse(-17, 0)
        self.mouse(-12, 0, click=False)
        self.pixels()
        sheet = hooks.area.lines.sheet
        self.assertTrue(sheet.borders)
        first = sheet.key
        painted, render = [], sheet._render
        sheet._render = lambda *args: (painted.append(1), render(*args))[1]
        for i in range(5):
            self.mouse(-12 + i, 3, click=False)
            self.pixels()
        self.assertFalse(painted)
        self.view.zoom_box(pya.DBox(-20, -14, 14, 14))
        self.mouse(-10, 3, click=False)
        self.pixels()
        self.assertEqual(len(painted), 1)
        self.assertNotEqual(sheet.key, first)
        self.key(qt.Key_Escape)
        panel.tick()
        self.assertFalse(sheet.borders)
        self.assertFalse(sheet.failed)


if __name__ == "__main__":
    suite = unittest.TestSuite(AreaLook(n) for n in vars(AreaLook) if n.startswith("test_"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Area look failed")
