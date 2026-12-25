# SPDX-License-Identifier: GPL-3.0-or-later
"""What one mouse motion costs while something is drawn or carried: CPU time in a plain NAND2 and in the DFFS of the PDK.

A scene over its limits is opened again, and each motion counts with its faster run. So a hiccup of the
computer does not count, but work that is done again for every motion does. The limits are about
twice what the Linux machine needs. They catch what makes the pointer lag, not a few percent.
PENGUIN_MOTIONS=<words> runs only the scenes with one of these words in the name, PENGUIN_PROFILE=<folder> profiles them.
"""
# penguin: default mode
# penguin: default devices
# penguin: timed
import cProfile
import math
import os
from pathlib import Path
import random
import statistics
import sys
import tempfile
import time
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import examples
import plain_circuits as plain
import test_stock_gui as gui
from penguin import editor, landmarks, schematic, ui

window, panel, app, qt = pya.MainWindow.instance(), ui.panel, pya.QApplication, pya.Qt
D, E = pya.DBox, pya.QEvent
VIEW = {"nand": D(-32, -20, 44, 56), "dffs": D(-28, -10, 72, 66), "row": D(-28, -10, 72, 66), "chain": D(80, 60, 156, 126)}
START = {"nand": (-10, 9), "dffs": (-21, 31), "row": (-21, 31)}  # Metal of a net.
ACROSS = {"nand": ((-6, -6), (18, 38)), "dffs": ((2, 4), (64, 56)), "row": ((2, 4), (64, 56))}  # Through all shapes.


def line(a, b, count=40):
    """A hand is never quite straight."""
    rng = random.Random(1)
    return [tuple(p + (q - p) * i / count + rng.uniform(-.15, .15) for p, q in zip(a, b)) for i in range(count)]


def around(x, y, radius, count=40):
    return [(x + radius * math.cos(i / 3) * (i % 20) / 20, y + radius * math.sin(i / 3) * (i % 20) / 20) for i in range(count)]


class MotionCost(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="motion-cost-")
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.nand = examples.make(cls.folder / "sch")["nand"]
        window.resize(1400, 960)
        window.show()

    # The designs

    def open(self, design):
        self.design, self.project = design, None
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(self.close)
        self.view, self.layout = window.current_view(), cv.layout()
        if design in ("nand", "chain"):
            self.project = schematic.read(self.nand if design == "nand" else self.chain())
            self.top = self.layout.create_cell(self.project["cell"])
            schematic.apply(self.top, self.project, plain=True)
            placed = schematic._instances(self.top, self.project)
            self.units = {label: placed[uid] for uid, _, label in schematic._devices(self.project)}
            if design == "nand":
                plain.place(self.top, self.project)
                plain.finish(self.top, self.project)
            else:
                for label, unit in self.units.items():
                    i = int(label[1:]) - 1
                    unit.dtrans = pya.DTrans(0, False, 12. * (i % 20), 24. * (i // 20))
        else:
            self.layout.read(str(Path(os.environ["PDK_ROOT"]) / "TR-1um/STDLIB/LogicCells/gds/DFFS.gds"))
            cell = self.top = self.layout.cell("DFFS")
            if design == "row":  # Twelve of them below a cell.
                self.top, size = self.layout.create_cell("ROW"), cell.bbox()
                for i in range(12):
                    self.top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans(
                        (size.width() + 20000) * (i % 4 - 1), (size.height() + 20000) * (i // 4 - 1))))
            for layer, box in (("M1", pya.Box(-24000, 28000, -18000, 34000)), ("M2", pya.Box(-24000, 40000, -18000, 46000))):
                editor.put(self.top, "OWN", {layer: pya.Region(box)})
        cv.cell = self.top
        self.ed = panel.add_editor(self.view, self.top, self.project)
        self.view.add_missing_layers()
        self.view.max_hier()
        gui.settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        for key, value in (("edit-grid", ".05"), ("edit-connect-angle-mode", "ortho"), ("edit-move-angle-mode", "any"),
                           ("edit-snap-to-objects", "false"), ("combine-mode", "add")):
            self.config(key, value)
        self.view.zoom_box(VIEW[design])
        gui.settle()

    def chain(self):
        file = self.folder / "Chain.sch"
        if not file.exists():
            sheet = examples._Sheet({"IN": "ipin", "GND": "iopin"})
            for i in range(200):
                sheet.nmos(260 * (i % 20), 200 * (i // 20), f"M{i + 1}", f"N{i + 1}", f"N{i}" if i else "IN", "GND")
            sheet.write(file)
        return file

    def close(self):
        self.view.cancel()
        gui.settle()
        panel.cancel()
        window.close_current_view()
        gui.settle()

    # Input

    def config(self, key, value):
        main = pya.Dispatcher.instance()
        self.addCleanup(main.set_config, key, main.get_config(key))
        main.set_config(key, value)

    def send(self, kind, x, y, button=qt.NoButton):
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        at = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        app.sendEvent(self.canvas, pya.QMouseEvent(kind, at, button, button, qt.NoModifier))
        app.processEvents()

    def hover(self, x, y):
        self.send(E.MouseMove, x, y)

    def click(self, x, y):
        self.hover(x, y)
        self.send(E.MouseButtonPress, x, y, qt.LeftButton)
        self.send(E.MouseButtonRelease, x, y, qt.LeftButton)
        gui.settle()

    def tool(self, mode, layer=None, *clicks):
        if layer:
            node = self.view.begin_layers()
            while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[layer]:
                node.next()
            self.view.current_layer = node
        self.view.switch_mode(mode)
        gui.settle()
        for at in clicks:
            self.click(*at)

    def path(self, at=None, layer="M1", width="1.8", angle="ortho"):
        self.config("edit-connect-angle-mode", angle)
        self.tool("path", layer)
        self.config("edit-path-width", width)
        self.click(*(at or START[self.design]))

    # The scenes begin a gesture and return its motions.

    def across(self):
        return line(*ACROSS[self.design])

    def path_edge(self):
        """Along metal of another net, at the minimum spacing."""
        self.path()
        if self.design == "nand":
            return line((-5.2, 8), (-5.2, -9))
        metal = pya.Region(self.top.begin_shapes_rec(self.layout.layer(*editor.LAYERS["M1"]))).merged()
        side = min((e for p in metal.each() for e in p.each_edge() if not e.dx() and e.dy() > 8000 and e.x1 > -15000),
                   key=lambda e: (e.x1, -e.length())).to_dtype(.001)
        return line((side.x1 - 2.3, side.y1), (side.x1 - 2.3, side.y2))

    def path_45(self):
        self.path(angle="diagonal")
        return line((-8, -15), (12, -13)) if self.design == "nand" else line((-10, 60), (30, 64.5))

    def path_terminal(self):
        self.path((20, 9) if self.design == "nand" else None)
        return around(14, 28, 3) if self.design == "nand" else around(-18.5, 33, 3)

    def path_crowd(self):
        self.path()
        return self.across()

    def path_M2(self):
        self.path((-20, 20) if self.design == "nand" else (-21, 43), "M2", "3")
        return self.across()

    def path_GC(self):
        self.path((-20, 20), "GC", "1")
        return self.across()

    def via(self, at=None):
        """The via of the V key follows the pointer."""
        self.path(at)
        self.hover((at or START[self.design])[0] + 3, (at or START[self.design])[1])
        self.hover(*ACROSS[self.design][0])
        window.menu().action("@secrets.via_up").trigger()
        gui.settle()
        return self.across()

    def via_loose(self):
        """The same for a wire that no net reaches yet."""
        return self.via((-20, 20))

    def polygon(self):
        x, y = START[self.design]
        self.tool("polygon", "M1", (x, y), (x, y + 6), (x + 4, y + 6))
        return self.across()

    def polygon_free(self, layer, clicks, aims):
        """At any angle. The hand trembles over gates."""
        self.config("edit-connect-angle-mode", "any")
        self.tool("polygon", layer, *clicks)
        far, rng = 4 * landmarks.pixel_size(self.ed), random.Random(3)
        return [(x + rng.uniform(-far, far), y + rng.uniform(-far, far)) for x, y in aims for _ in range(20)]

    def polygon_gate(self):
        return self.polygon_free("M1", [(3.95, 28.5), (7.9, 9.9)], [(1.7, 25), (0, 28), (12, 27)])

    def polygon_GC(self):
        return self.polygon_free("GC", [(5, 14), (8, 14)], [(5, 9), (12, 9), (12, 28), (0, 2)])

    def box(self):
        self.tool("box", "M1", START[self.design])
        return self.across()

    def box_well(self):
        self.tool("box", "WN", (-20, 12))
        return self.across()

    def move_device(self):
        center = self.units["M2" if self.design == "nand" else "M110"].dbbox().center()
        self.tool("move", None, (center.x, center.y))
        return line((center.x, center.y), (center.x + 14, center.y - 9))

    def move_wire(self):
        at = (17, 9) if self.design == "nand" else START[self.design]
        self.tool("select", None, at)
        self.tool("move", None, at)
        return line(at, ACROSS[self.design][1])

    def paste(self):
        center = self.units["M2"].dbbox().center() if self.design == "nand" else None
        x, y = (center.x, center.y) if center else START[self.design]
        self.tool("select", None, (x, y))
        window.call_menu("cm_copy")
        window.call_menu("cm_paste_interactive")
        gui.settle()
        self.hover(x + 1, y)
        return line((x, y), ACROSS[self.design][1])

    def partial(self):
        self.tool("partial", None, (-18, 31))
        return line((-18, 31), (30, 31))

    # Milliseconds: median, 95 %, longest.
    LIMITS = {
        "path_edge/nand": (35, 45, 60),
        "path_45/nand": (40, 60, 70),
        "path_terminal/nand": (40, 65, 70),
        "path_crowd/dffs": (40, 50, 100),
        "path_crowd/row": (50, 70, 75),
        "path_M2/dffs": (35, 40, 60),
        "path_GC/nand": (55, 95, 130),
        "path_GC/row": (55, 320, 335),
        "via/nand": (70, 205, 230),
        "via/dffs": (80, 110, 155),
        "via_loose/dffs": (110, 160, 200),
        "polygon/dffs": (25, 30, 60),
        "polygon_gate/nand": (50, 75, 130),
        "polygon_GC/nand": (55, 155, 270),
        "box/dffs": (60, 100, 110),
        "box_well/dffs": (100, 170, 175),
        "move_device/nand": (25, 35, 70),
        "move_device/chain": (45, 55, 70),
        "move_wire/nand": (85, 120, 120),
        "move_wire/dffs": (80, 100, 110),
        "paste/nand": (20, 30, 60),
        "paste/dffs": (50, 55, 60),
        "partial/dffs": (75, 110, 205),
    }

    def measure(self, name):
        gesture, design = name.split("/")
        self.open(design)
        found, says = [], set()
        points = getattr(self, gesture)()
        folder = os.environ.get("PENGUIN_PROFILE")
        profile = cProfile.Profile() if folder else None
        for at in points:
            begun = time.thread_time()
            if profile:
                profile.runcall(self.hover, *at)
            else:
                self.hover(*at)
            found.append((time.thread_time() - begun) * 1e3)
            says.add(panel.status.text)
        if profile:
            profile.dump_stats(Path(folder) / f"{gesture}-{design}.prof")
        self.assertFalse([s for s in says if "preview unavailable" in s], name)
        self.assertIn("Native", "".join(says), name)  # The gesture was live.
        self.doCleanups()
        return found

    def test_motions(self):
        words = os.environ.get("PENGUIN_MOTIONS", "").split()
        for name, limits in self.LIMITS.items():
            if words and not any(word in name for word in words):
                continue
            times = None
            for _ in range(3):
                found = self.measure(name)
                times = list(map(min, zip(times, found))) if times else found
                order = sorted(times)
                found = statistics.median(order), order[int(len(order) * .95)], order[-1]
                if all(t <= most for t, most in zip(found, limits)):
                    break
            print(f"MOTION {name}: " + ", ".join(f"{t:.1f}" for t in found) + f" ms, limits {limits}", flush=True)
            with self.subTest(scene=name):
                self.assertTrue(all(t <= most for t, most in zip(found, limits)), (found, limits))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MotionCost)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Motion cost failed")
