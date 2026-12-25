# SPDX-License-Identifier: GPL-3.0-or-later
"""#294 In a wired NAND2 and a wired current mirror, what the snap alone puts down passes the official DRC.

Every gesture is a selection and clicks on the canvas, in the default mode. The pointer misses the
place it means by some pixels in both directions. All results go to one run of the official deck.
"""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import os
import random
import sys
import tempfile
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import live_official as live
import plain_circuits as plain
import test_device_rate as rate
from penguin import editor, landmarks, schematic, ui, verify

window, panel, gui, qt = rate.window, ui.panel, rate.gui, pya.Qt
D, B, T = pya.DPoint, pya.DBox, pya.DTrans
MISS, COUNT = 5, 6  # Pixels, and how often each place is aimed at


def mirror(top, spec):
    """Two devices side by side, a bar of poly above them, and a rail of ground below."""
    layout, library = top.layout(), schematic._library()
    bound = schematic._instances(top, spec)
    for uid, _, label in schematic._devices(spec):
        bound[uid].dtrans = T(0, False, dict(M1=0., M2=12.)[label], 0)
    ports = dict(REF=(-14, 6), OUT=(22, 14), GND=(0, -14))
    for index in (layout.layer(*pair) for pair in (editor.LAYERS["M1"], editor.LABELS["M1"])):
        for shape in top.shapes(index).each():
            net = next(p["net"] for p in spec["ports"] if schematic._uid(p["name"], "port") == shape.property(schematic._ID))
            now = shape.dtext.trans.disp if shape.is_text() else shape.dbbox().center() - D()
            shape.transform(T(pya.DVector(*ports[net]) - now))

    def cell(kind, x, y):
        variant = layout.add_pcell_variant(library, library.layout().pcell_id(kind), {})
        top.insert(pya.CellInstArray(variant, plain.at(x, y, layout.dbu)))

    metal, poly = plain.layer(top, "M1"), plain.layer(top, "GC")
    poly.insert(B(-3, 4.4, 14.5, 7.4))
    for x in (-2, 2, 10, 14):
        poly.insert(B(x - .5, 2, x + .5, 5))
    cell("cont_g", -.5, 6)
    cell("cont_p", -4, -8)
    for points in ([(0, 0), (0, 6)], [(-14, 6), (0, 6)], [(12, 0), (12, 14), (22, 14)], [(-4, -8), (16, -8)],
                   *([(x, 0), (x, -8)] for x in (-4, 4, 8, 16)), [(0, -14), (0, -8)]):
        metal.insert(pya.DPath([D(*p) for p in points], 1.8, .9, .9))


def _moved(label, dy):
    def draw(top, spec):
        mirror(top, spec)
        uid = next(uid for uid, _, name in schematic._devices(spec) if name == label)
        inst = schematic._instances(top, spec)[uid]
        inst.dtrans = T(0, False, inst.dtrans.disp.x, dy)
    return draw


mirror_raised, mirror_lowered = _moved("M2", 1.5), _moved("M1", -.8)


def nand(top, spec):
    plain.arrange(top, spec)
    plain.finish(top, spec)


class Near(float):
    """A coordinate that may end elsewhere too: at one of these places, or anywhere if there are none."""

    def __new__(cls, value, *also):
        self = super().__new__(cls, value)
        self.also = also
        return self


def ends(got, want):
    return abs(got - want) < 1e-6 or isinstance(want, Near) and (not want.also or any(abs(got - v) < 1e-6 for v in want.also))


# name: circuit, gesture, layer, where it is grabbed, the clicks on the way, and where that point is meant to go.
# Without Near, both coordinates have to end exactly there.
CASES = {
    "device/nand/M1 in the well": ("nand", "device", "M1", (12, 28), (Near(12), 27.6)),
    "device/nand/M7 in the well": ("nand", "device", "M1", (0, 28), (Near(0), 27.6)),
    "device/nand/M2 below the well": ("nand", "device", "M1", (12, 0), (12, Near(3.8, 3.6))),
    "device/nand/M3 below the well": ("nand", "device", "M1", (0, 0), (0, Near(3.8, 3.6))),
    "device/mirror/M2 back to its row": ("mirror_raised", "device", "M1", (10, 1.5), (10, 0)),
    "device/mirror/M1 back to its row": ("mirror_lowered", "device", "M1", (-2, -.8), (-2, 0)),
    "wire/nand/net1 up": ("nand", "wire", "M1", (6, 0), (6, 5.2)),
    "wire/nand/net1 down": ("nand", "wire", "M1", (6, 0), (6, -6.4)),
    "wire/nand/Y pad beside Y": ("nand", "wire", "M1", (21, 10), (18.8, 15)),
    "wire/nand/Y beside its pad": ("nand", "wire", "M1", (17, 9), (17, 12.8)),
    "wire/mirror/rail up": ("mirror", "wire", "M1", (12, -8), (12, -3.6)),
    "wire/mirror/GND beside GND": ("mirror", "wire", "M1", (4, -4), (4.4, Near(-4))),
    "copy/nand/net1 up": ("nand", "paste", "M1", (6, 0), (Near(6), 5.2)),
    "copy/mirror/GND beside GND": ("mirror", "paste", "M1", (16, -4), (19.6, Near(-4))),
    "copy/mirror/Duplicate, GND beside GND": ("mirror", "duplicate", "M1", (16, -4), (19.6, Near(-4))),
    "partial/nand/Y down": ("nand", "partial", "M1", (8, 19), (8, 12.8)),
    "partial/nand/VDD down": ("nand", "partial", "M1", (7, 40), (7, 34.6)),
    "partial/nand/well up": ("nand", "partial", "WN", (6, 15.5), (6, 15.9)),
    "partial/nand/Y pad": ("nand", "partial", "M1", (18.5, 10.2), (16.3, 10.2)),
    "partial/nand/B pad up": ("nand", "partial", "M1", (5, 10.5), (5, 16.7)),
    "partial/mirror/rail up": ("mirror", "partial", "M1", (12, -8), (12, -3.6)),
    "partial/mirror/poly down": ("mirror", "partial", "GC", (6, 4.4), (6, Near(2.9, 3))),
    "partial/mirror/GND pad up": ("mirror", "partial", "M1", (1.2, -12.5), (1.2, -10.3)),
    "path/nand/VDD beside Y": ("nand", "path", "M1", (10, 40), (17.6, Near(24))),
    "path/nand/A beside M7": ("nand", "path", "M1", (-10, 9), (-5.6, Near(30))),
    "path/nand/A corner, beside M7": ("nand", "path", "M1", (-10, 9), (-10, 16), (-5.6, Near(30))),
    "path/nand/GND below net1": ("nand", "path", "M1", (4, -10), (8, -10), (8, -3.6), (Near(17), -3.6)),
    "path/mirror/REF beside OUT": ("mirror", "path", "M1", (0, 6), (8.8, Near(12))),
    "path/mirror/OUT beside GND": ("mirror", "path", "M1", (22, 14), (19.6, Near(.5))),
}


class SnapOfficial(unittest.TestCase):
    attach, close, send, click = rate.DeviceRate.attach, rate.DeviceRate.close, rate.DeviceRate.send, rate.DeviceRate.click

    @classmethod
    def setUpClass(cls):
        rate.DeviceRate.setUpClass.__func__(cls)
        cls.out = Path(tempfile.mkdtemp(prefix="snap-official-", dir=os.environ.get("PENGUIN_RESULTS")))
        cls.sheets = rate.examples.make(cls.out / "sch")

    def open(self, circuit):
        self.project = schematic.read(self.sheets[circuit.split("_")[0]])
        cv = window.create_layout(editor.PROCESS.name, 1)
        self.addCleanup(self.close)
        self.view, self.layout = window.current_view(), cv.layout()
        self.top = cv.cell = self.layout.create_cell(self.project["cell"])
        schematic.apply(self.top, self.project, plain=True)
        globals()[circuit](self.top, self.project)
        self.attach()
        self.view.add_missing_layers()
        self.assertEqual(self.ed.issues, [])
        self.assertEqual((panel.mode.currentText, panel.snap.checked), ("While drawing", True))
        self.clean = verify.revision(self.top)

    def layer(self, name):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[name]:
            node.next()
        self.view.current_layer = node

    def near(self, p, rng):
        """The pointer misses in both directions, by two pixels at least."""
        return [v + rng.choice((-1, 1)) * rng.uniform(2, MISS) * self.pixel for v in p]

    def shapes(self, layer):
        """The points of all shapes that are drawn on a layer, and those of a box as its corners."""
        found = []
        for s in self.top.shapes(self.layout.layer(*editor.LAYERS[layer])).each():
            if not s.is_text():
                box = s.dbbox()
                found.append(tuple((p.x, p.y) for p in (s.dpath.each_point() if s.is_path() else (box.p1, box.p2))))
        return found

    def draw(self, gesture, layer, first, *rest, rng):
        """One gesture. Returns where the point that was grabbed ends."""
        aims = [self.near(p, rng) for p in rest]
        old, units = self.shapes(layer), [i.dtrans.disp for i in self.top.each_inst()]
        if gesture == "path":
            self.layer(layer)
            self.view.switch_mode("path")
            gui.settle()
            pya.Dispatcher.instance().set_config("edit-path-width", "1.8")
        elif gesture == "partial":
            self.view.switch_mode("partial")
        else:
            self.view.switch_mode("select")
            self.click(*first)
            self.assertEqual({o.is_cell_inst() for o in self.view.each_object_selected()}, {gesture == "device"})
            if gesture in ("paste", "duplicate"):
                for name in dict(paste=("copy", "paste_interactive"), duplicate=("duplicate_interactive",))[gesture]:
                    window.call_menu("cm_" + name)
                gui.settle()
            else:
                self.view.switch_mode("move")
        if gesture not in ("paste", "duplicate"):
            self.click(*first)
        for p in aims:
            self.click(*p)
        if gesture == "path":
            self.send(pya.QEvent.MouseButtonDblClick, *aims[-1], qt.LeftButton)
            self.send(pya.QEvent.MouseButtonRelease, *aims[-1], qt.LeftButton)
        gui.settle()
        self.assertFalse(self.view.is_transacting(), panel.status.text)
        if gesture == "device":
            now = [i.dtrans.disp for i in self.top.each_inst()]
            shifts = {(b.x - a.x, b.y - a.y) for b in now for a in units if b not in units and a not in now}
        else:
            now = self.shapes(layer)
            new, gone = [s for s in now if s not in old], [s for s in old if s not in now]
            if gesture == "path":
                self.assertEqual(len(new), 1, panel.status.text)
                return new[0][-1]
            if gesture in ("paste", "duplicate"):
                gone = [s for s in old if self.length(s) == self.length(new[0]) and self.holds(s, first)]
            # The points of one shape stay or all go the same way. Shapes that follow go this way as well.
            pairs = [{(round(q[0] - p[0], 6), round(q[1] - p[1], 6)) for p, q in zip(a, b)} - {(0, 0)}
                     for a in gone for b in new if len(a) == len(b)]
            shifts = min(pairs, key=len, default=())
        self.assertEqual(len(shifts), 1, panel.status.text)
        (x, y), = shifts
        return first[0] + x, first[1] + y

    @staticmethod
    def length(points):
        return round(sum(D(*a).distance(D(*b)) for a, b in zip(points, points[1:])), 6)

    @staticmethod
    def holds(points, p):
        return any(pya.DEdge(D(*a), D(*b)).distance_abs(D(*p)) < 1 for a, b in zip(points, points[1:]))

    def back(self):
        self.view.cancel()
        if verify.revision(self.top) != self.clean:
            window.cm_undo()
        window.cm_unselect_all()
        gui.settle()
        panel.tick()
        self.assertEqual(verify.revision(self.top), self.clean)

    def look(self, points):
        """These places on the screen, with room around them."""
        box = pya.DPolygon([D(*p) for p in points]).bbox() if len(points) > 2 else B(D(*points[0]), D(*points[1]))
        half = max(17, .65 * box.width(), .9 * box.height())
        center = box.center()
        self.view.zoom_box(B(center.x - half, center.y - .9 * half, center.x + half, center.y + .9 * half))
        gui.settle()
        self.pixel = landmarks.pixel_size(self.ed)

    def judge(self, kind):
        """All cases of a kind. The place is exact, and the official deck finds nothing."""
        batch, done = live.Batch(), []
        for name, (circuit, gesture, layer, *clicks) in CASES.items():
            if not name.startswith(kind + "/"):
                continue
            self.open(circuit)
            done.append((name, "before", batch.add(self.top), True))
            self.look(clicks)
            rng = random.Random(name)
            for i in range(COUNT):
                with self.subTest(name, number=i):
                    end = self.draw(gesture, layer, *clicks, rng=rng)
                    good = all(ends(*pair) for pair in zip(end, clicks[-1]))
                    done.append((name, tuple(round(v, 3) for v in end), batch.add(self.top), good))
                    self.back()
            self.doCleanups()
        # The deck would see a fault in such a copy.
        self.open("nand")
        control = batch.add(self.top, [("M1", pya.Box(16200, 24000, 18000, 32000))])
        folder = self.out / kind
        folder.mkdir()
        found = batch.official(folder)
        self.assertEqual({rule for rule, _ in found.pop(control)}, {"M1.S1", "ER0045"})
        for name in dict.fromkeys(name for name, *_ in done):
            rows = [row for row in done if row[0] == name and row[1] != "before"]
            print(f"OFFICIAL {name}: clean {sum(n not in found for *_, n, _ in rows)}/{COUNT}, exact {sum(row[3] for row in rows)}/{COUNT}", flush=True)
        for name, end, n, good in done:
            with self.subTest(name, end=end):
                self.assertEqual({rule for rule, _ in found.get(n, ())}, set())
                self.assertTrue(good, CASES[name][-1])

    def test_devices(self):
        self.judge("device")

    def test_wires(self):
        self.judge("wire")

    def test_copies(self):
        self.judge("copy")

    def test_partial(self):
        self.judge("partial")

    def test_paths(self):
        self.judge("path")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SnapOfficial)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("What the snap put down breaks a rule")
