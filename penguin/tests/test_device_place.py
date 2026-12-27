# SPDX-License-Identifier: GPL-3.0-or-later
"""#404 Where a Move of devices snaps, and that the marks always tell the same.

The pointer sweeps past another device in steps of two pixels. Wherever the device is not at the
place of the pointer there is a mark, and without a mark it is there. One rule per neighbor holds
it, at the distance of the table in test_device_limits. Further inside it is free, except on top
of another device where the terminals of one net can share their diffusion.
"""
# penguin: default mode
# penguin: default devices
from collections import Counter
from math import cos, pi, sin
from pathlib import Path
import sys
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import plain_circuits
import shards
import test_device_rate as rate
from test_snap_scenes import told
from test_device_limits import BEFORE, TABLE
from penguin import editor, landmarks, schematic, snap_marks, stock_preview, ui

window, panel, hooks = rate.window, ui.panel, stock_preview.hooks
D, T, STEP = pya.DBox, pya.DTrans, .05
SIDES = dict(right=(1, 0), left=(-1, 0), above=(0, 1), below=(0, -1))
KINDS = dict(M1="PMOS", M7="PMOS", M2="NMOS", M3="NMOS", TN="NTAP", TP="PTAP")
LOOSE = dict(TN=("cont_n", {}), TP=("cont_p", {}), DN=("diode_n", dict(x=5, y=5)), DP=("diode_p", dict(x=5, y=5)),
             POLY=("res_poly", dict(w=4, l=20)), DIFF=("res_diff", {}), CAP=("moscap", {}))


class Spy(pya.EditorHooks):
    def create_instance(self, instance, view_trans):
        self.array = instance.cell_inst.dup()


spy = Spy()
spy.register("penguin.test.device-place")


class DevicePlace(unittest.TestCase):
    setUpClass = classmethod(rate.DeviceRate.setUpClass.__func__)
    open, close, attach = rate.DeviceRate.open, rate.DeviceRate.close, rate.DeviceRate.attach
    send, click = rate.DeviceRate.send, rate.DeviceRate.click

    def find(self, name):
        if name in LOOSE:
            return next(i for i in self.top.each_inst() if i.cell.basic_name() == LOOSE[name][0])
        return schematic._instances(self.top, self.project)[self.names[name]]

    def start(self, moved, home, fixed, wells=(), view=D(-32, -30, 36, 34)):
        """The devices without wires. The others are far away. The schematic does not know those of LOOSE."""
        self.open(self.nand_sheet, {})
        library = schematic._library()
        places = {**fixed, moved: home}
        for name in places:
            if name in LOOSE:
                kind, values = LOOSE[name]
                variant = self.layout.add_pcell_variant(library, library.layout().pcell_id(kind), values)
                self.top.insert(pya.CellInstArray(variant, pya.Trans(0, 0)))
        for name, place in places.items():
            self.find(name).dtrans = T(0, False, *place)
        for box in wells:
            rate.layer(self.top, "WN").insert(box)
        self.attach()
        self.view.zoom_box(view)
        rate.gui.settle()
        self.pixel = landmarks.pixel_size(self.ed)
        self.home, self.box, self.moved = home, view, moved

    def grab(self):
        self.view.zoom_box(self.box + D(self.home[0] - 9, self.home[1] - 9, self.home[0] + 9, self.home[1] + 9))
        rate.gui.settle()
        self.view.switch_mode("move")
        offset = self.pointer_offset(self.home)
        self.click(*self.home)
        self.view.zoom_box(self.box)
        rate.gui.settle()
        return offset

    def pointer_offset(self, start):
        """Where send() can actually press, in the view used for the grab."""
        view = self.view.viewport_trans()
        scale = self.view.viewport_width() / self.canvas.width
        intended = pya.DPoint(*start)
        pixel = view * intended
        at = pya.DPoint(round(pixel.x / scale) * scale, round(pixel.y / scale) * scale)
        return view.inverted() * at - intended

    def hover(self, x, y):
        """The place of the device in micron, and that of the pointer on the grid."""
        self.send(pya.QEvent.MouseMove, x, y)
        if self.moved not in LOOSE:
            self.assertNotIn("unavailable", panel.status.text)
        move = hooks.move
        self.assertEqual(len(move.applied), 1)
        shift = pya.CplxTrans(self.layout.dbu) * pya.ICplxTrans.from_s(next(iter(move.applied))).disp
        want = move.placed[0][0] if move.placed else shift.to_itype(self.layout.dbu)
        return tuple(round(h + v, 3) for h, v in zip(self.home, (shift.x, shift.y))), tuple(
            round(round((h + v * self.layout.dbu) / STEP) * STEP, 3) for h, v in zip(self.home, (want.x, want.y)))

    def marks(self, kind=snap_marks._Mark):
        return [m for m in hooks.guides if isinstance(m, kind) and not m._destroyed()]

    def dimensions(self):
        return [m.value for m in self.marks(snap_marks.Gap)]

    def agree(self, at):
        """The marks and the place tell the same. Returns the place and the distances shown."""
        got, plain = self.hover(*at)
        held, values = hooks.move.devices.held, self.dimensions()
        off = max(abs(g - p) for g, p in zip(got, plain)) > STEP + 1e-6
        if off or held:
            self.assertTrue(self.marks(), (at, got, plain, held))
        for axis, (g, p) in enumerate(zip(got, plain)):
            # The circle on a shared contact tells about both axes.
            self.assertTrue(abs(g - p) <= STEP + 1e-6 or told(axis) or held.share, (axis, at, got, plain, held))
        if self.marks():
            self.assertIsNotNone(held, (at, got))
            self.assertEqual(bool(values), bool(held.rules), (at, got))
            self.assertLessEqual(len(values), len(held.rules))
        for m in self.marks(snap_marks.Gap):
            self.assertAlmostEqual(float(m.value.split()[-1]), m.a.distance(m.b), delta=.006)
        return got, values

    def sweep(self, dx, dy, near, far, across=.3):
        """From outside to the inside. Returns {place: (distances, how many positions of the pointer)} along the axis."""
        found = {}
        self.grab()
        for i in range(int((far - near) / (2 * self.pixel))):
            d = far - 2 * i * self.pixel
            got, values = self.agree((d * dx + across * abs(dy), d * dy + across * abs(dx)))
            place = got[0] * dx + got[1] * dy
            if hooks.move.devices.held and (0 if dx else 1) in hooks.move.devices.held.rules:
                found.setdefault(round(place, 3), []).append(tuple(values))
        self.view.cancel()
        rate.gui.settle()
        return found

    def compare(self, names, distances, wells=()):
        moved, still = names
        for side, (dx, dy) in SIDES.items():
            axis = int(bool(dy))
            distance = distances[axis]
            home = (distance + 9) * dx + 2 * abs(dy), (distance + 9) * dy + 2 * abs(dx)
            self.start(moved, home, {still: (0, 0)}, wells, D(-40, -40, 40, 40))
            with self.subTest(moved=moved, still=still, wells=bool(wells), side=side):
                found = self.sweep(dx, dy, max(distance - 5, .5), distance + 2)
                self.assertEqual(list(found), [distance], found)
                self.assertGreater(len(found[distance]), 3)
                for values in found[distance]:
                    self.assertEqual(len(values), 1)
            self.doCleanups()

    def test_table_before(self):
        kinds = {tuple(row[:2]): row[2:] for row in BEFORE + TABLE[1:2]}
        for names in (("M2", "M1"), ("M1", "M2"), ("M1", "M7"), ("M2", "M3"), ("TP", "TN")):
            pair = tuple(KINDS[n] for n in names)
            self.compare(names, kinds.get(pair) or kinds[pair[::-1]])

    def test_table_after(self):
        """The well of the device at rest is drawn."""
        kinds = {tuple(row[:2]): row[2:] for row in TABLE}
        pmos, tap = D(-10.3, -12.1, 10.3, 12.1), D(-6.3, -6.3, 6.3, 6.3)
        for names, wells in ((("M2", "M1"), [pmos]), (("M7", "M1"), [pmos]), (("TP", "M1"), [pmos]), (("TP", "TN"), [tap]),
                             (("M2", "TN"), [tap])):
            pair = tuple(KINDS[n] for n in names)
            self.compare(names, kinds.get(pair) or kinds[pair[::-1]], wells)

    def test_wired(self):
        """In a finished NAND2 the active area comes near the gate wire of its own device. This is no neighbor."""
        self.open(self.nand_sheet, {})
        plain_circuits.place(self.top, self.project)
        plain_circuits.finish(self.top, self.project)
        self.attach()
        well = max((p.bbox() for p in pya.Region(self.top.begin_shapes_rec(
            self.layout.layer(*editor.LAYERS["WN"]))).merged().each()), key=lambda b: b.area()).to_dtype(self.layout.dbu)
        home = self.find("M2").dtrans.disp
        self.moved, self.home, self.box = "M2", (home.x, home.y), D(-14, -8, 26, 26)
        self.view.zoom_box(self.box)
        rate.gui.settle()
        self.pixel = landmarks.pixel_size(self.ed)
        # Straight up until the active area is 10 µm below the well.
        y = round(well.bottom - 10 - 1.7, 3)
        for off in (0, 3):
            self.grab()
            self.hover(home.x, 1)
            got, values = self.agree((home.x, y + off * self.pixel))
            self.assertEqual((got[1], "WN–AN 10" in values), (y, True), (off, got, values))
            self.view.cancel()
            rate.gui.settle()

    def test_names(self):
        """The layers beside a distance between two layers, and a number alone for one."""
        self.start("M2", (30, 0), dict(M1=(0, 0)), [D(-10.3, -12.1, 10.3, 12.1)], D(-40, -40, 40, 40))
        self.assertEqual(set(sum(self.sweep(1, 0, 22, 25)[23.6], ())), {"WN–AN 10"})
        self.doCleanups()
        self.start("M2", (30, 0), dict(M3=(0, 0)))
        self.assertEqual(set(sum(self.sweep(1, 0, 7, 9)[8], ())), {"1.4"})

    @shards.split
    def test_all_devices(self):
        """Every kind of device past every other, straight and askew."""
        for moved, home, fixed, size in shards.part((("DN", (40, 3), dict(M2=(0, 0)), 24), ("DP", (40, 3), dict(M1=(0, 0)), 24),
                                         ("POLY", (60, 3), dict(M2=(0, 0)), 34), ("DIFF", (70, 3), dict(M1=(0, 0)), 40),
                                         ("CAP", (90, 3), dict(M2=(0, 0)), 50), ("M2", (90, 3), dict(CAP=(0, 0)), 50),
                                         ("M1", (90, 3), dict(DIFF=(0, 0)), 50), ("TN", (60, 3), dict(POLY=(0, 0)), 34))):
            self.start(moved, home, fixed, (), D(-size, -size, size, size))
            self.grab()
            held = 0
            with self.subTest(moved=moved, fixed=list(fixed)):
                for across in (.4, size / 5, size / 2.5):
                    for i in range(120):
                        self.agree((size - i * size / 60, across + i * .01))
                        held += bool(hooks.move.devices.held)
                self.assertGreater(held, 3)
            self.doCleanups()

    def test_corner(self):
        """Corner to corner one sloped distance is shown."""
        self.start("M2", (30, 30), dict(M1=(0, 0)), [D(-10.3, -12.1, 10.3, 12.1)], D(-40, -40, 40, 40))
        self.grab()
        # 10 µm along the diagonal from the corner of the well.
        at = 10.3 + 3.3 + 7.05, 12.1 + 1.7 + 7.05
        got, values = self.agree((at[0] - .2, at[1] - .2))
        self.assertEqual(len(values), 1, (got, values))
        self.assertTrue(values[0].startswith("WN–AN 10"), values)
        self.view.cancel()

    def along(self, x, y, value, count=60, moves=2):
        """Up along a border from (x, y), some pixels beside it. The value is there at every step."""
        for off in (0, 3, -3, 7):
            self.grab()
            for i in range(1, count):
                got, values = self.agree((x + off * self.pixel, y + i * moves * self.pixel))
                self.assertEqual((got[0], [v for v in values if v == value]), (x, [value]), (off, i, got, values))
            self.view.cancel()
            rate.gui.settle()

    def test_along_a_border(self):
        """What rests at a border keeps the place and the distance while it moves along."""
        well, far = [D(-10.3, -12.1, 10.3, 12.1)], D(-30, -25, 40, 25)
        self.start("M2", (23.6, -8), dict(M1=(0, 0)), well, far)
        self.along(23.6, -8, "WN–AN 10")
        self.doCleanups()
        self.start("M2", (8, -2), dict(M3=(0, 0)), (), D(-16, -12, 20, 12))
        self.along(8, -2, "1.4", 40)

    def test_past_another_net(self):
        """Metal that it cannot join breaks a rule on the way. The border that holds it stays, and nothing new attracts."""
        well = [D(-10.3, -12.1, 10.3, 12.1)]
        self.start("M2", (23.6, -8), dict(M1=(0, 0)), well, D(-30, -25, 40, 25))
        rate.layer(self.top, "M1").insert(D(16, -1, 40, 1)).set_property(editor.NET, editor.PREFIX + "OTHER")
        self.attach()
        self.view.zoom_box(self.box)
        rate.gui.settle()
        self.along(23.6, -8, "WN–AN 10")
        self.grab()
        self.agree((26, -8))
        self.assertNotEqual(self.agree((23.6 + 3 * self.pixel, 0))[0][0], 23.6)
        self.view.cancel()

    def test_around_a_corner(self):
        """Wherever the pointer is within the range of the well a distance shows, also beside its round corner."""
        self.start("M2", (30, 30), dict(M1=(0, 0)), [D(-10.3, -12.1, 10.3, 12.1)], D(-10, -10, 40, 40))
        self.grab()
        missing = []
        # Along the arc around the corner of the well, 4 pixels outside.
        for i in range(0, 91, 3):
            angle = i * pi / 180
            far = 10 + 4 * self.pixel
            at = 10.3 + 3.3 + far * cos(angle), 12.1 + 1.7 + far * sin(angle)
            self.agree((at[0] + 1.5, at[1] + 1.5))
            _, values = self.agree(at)
            if not any(v.startswith("WN–AN 10") for v in values):
                missing.append(i)
        self.assertEqual(missing, [])
        self.view.cancel()

    def test_shared_diffusion(self):
        """M2 and M3 share net1 at 4.00, on both sides of M3 (#420). No pair of other nets does."""
        self.start("M2", (30, 0), dict(M3=(0, 0)), (), D(-14, -12, 16, 12))
        self.grab()
        for off in ((6, 5), (-6, -7), (0, 0)):
            got, values = self.agree((4 + off[0] * self.pixel, off[1] * self.pixel))
            self.assertEqual((got, values), ((4, 0), []))
            self.assertTrue(self.marks(snap_marks.Node) and self.marks(snap_marks.Through))
            node, = self.marks(snap_marks.Node)
            self.assertEqual((round(node.at.x, 3), round(node.at.y, 3)), (2, 0))
        for at in ((4.9, 1.1), (3.1, 0), (0.1, .1)):  # Further away, and all on top of each other.
            got, _ = self.agree(at)
            self.assertFalse(self.marks(), at)
        self.assertEqual(self.agree((-4.1, .1))[0], (-4, 0))  # Both are then the other way round.
        self.click(4 + 5 * self.pixel, 0)
        rate.gui.settle()
        place = self.find("M2").dtrans.disp
        self.assertEqual((round(place.x, 3), round(place.y, 3)), (4, 0))
        near = editor.snapshot(self.top, self.project).report(True)
        self.assertFalse({f.rule for f in near} & {"CO.GG", "CO.WM", "GA.AN", "M1.S1", "SHORT"}, [f.rule for f in near])
        self.doCleanups()
        # GND on the right of M3 leaves net1 on the left.
        self.start("M2", (30, 0), dict(M3=(0, 0)), (), D(-14, -12, 16, 12))
        rate.layer(self.top, "M1").insert(D(1.5, -.5, 2.5, .5)).set_property(editor.NET, editor.PREFIX + "GND")
        self.attach()
        self.view.zoom_box(self.box)
        rate.gui.settle()
        self.grab()
        self.agree((4 + 3 * self.pixel, 0.05))
        self.assertFalse(self.marks())  # Y or net1 on GND
        self.assertEqual(self.agree((-4.1, .1))[0], (-4, 0))
        self.view.cancel()
        self.doCleanups()
        # Two devices in parallel share either net.
        self.start("M1", (30, 0), dict(M7=(0, 0)), (), D(-14, -12, 16, 12))
        self.grab()
        for x in (4, -4):
            self.assertEqual(self.agree((x + 3 * self.pixel, 0.05))[0], (x, 0))
        self.view.cancel()

    def test_neighbors_only(self):
        """The rows of the devices on both sides count, those behind them and above do not."""
        self.start("M2", (30, 14), dict(M3=(-12, 0), M1=(-24, 4), TN=(12, -1)), (), D(-32, -20, 32, 28))
        self.grab()
        rows = {}
        for i in range(160):
            got, _ = self.agree((-1.5, 3.2 - i * .04))
            held = hooks.move.devices.held
            if held and 1 in held.lines:
                rows.setdefault(got[1], held.lines[1].box.center().y)
        self.assertEqual(set(rows.values()), {0, -1000}, rows)
        self.view.cancel()

    def test_closest_wins(self):
        """A row and the border of a rule: the one closer to the pointer, and the border alone if they nearly meet."""
        # Above M3 an NMOS stops at 7.00. The tap on the right has its center at the given height.
        for height, rows in ((7.9, {7., 7.9}), (7.2, {7.})):
            self.start("M2", (30, 14), dict(M3=(0, 0), TP=(14, height)), (), D(-18, -8, 22, 20))
            self.grab()
            found = {}
            for i in range(120):
                got, _ = self.agree((.3, 9 - i * .02))
                held = hooks.move.devices.held
                if held and (1 in held.rules or 1 in held.lines and held.lines[1].box.center().y == round(height * 1000)):
                    kind = "rule" if 1 in held.rules else "row"
                    if held.lines.get(1) is None or held.lines[1].at == round((height - 14) * 1000):
                        found.setdefault(got[1], kind)
            with self.subTest(height=height):
                self.assertEqual({y for y in found}, rows, found)
                self.assertEqual(found[7.], "rule")
            self.view.cancel()
            self.doCleanups()

    def test_holds_on(self):
        """It attracts from 8 pixels and lets go at 12."""
        self.start("M2", (30, 0), dict(M3=(0, 0)), (), D(-12, -12, 14, 12))
        self.grab()
        for off, before, after in ((7, True, True), (10, False, True), (13, False, False)):
            self.hover(20, 0)
            self.assertEqual(self.hover(8 + off * self.pixel, 0)[0][0] == 8, before, off)
            self.hover(8 + 2 * self.pixel, 0)
            self.assertEqual(self.hover(8 + off * self.pixel, 0)[0][0] == 8, after, off)
        self.view.cancel()

    def test_small_gap_seen_from_far(self):
        """It attracts from half of the spacing at most."""
        self.start("M2", (30, 0), dict(M3=(0, 0)), (), D(-150, -150, 160, 150))
        self.assertGreater(6 * self.pixel, .9)
        self.grab()
        self.hover(60, 0)
        self.assertNotEqual(self.hover(9.2, 0)[0][0], 8)
        self.hover(60, 0)
        self.assertEqual(self.hover(8.4, 0)[0][0], 8)
        self.view.cancel()

    def test_new_instance(self):
        """The Instance tool puts the same device where a Move of it would rest, with the same marks."""
        beside = [(x, y) for x in (-.6, -.3, 0, .3, .9) for y in (-.78, -.26, .26, .9)]
        for moved, fixed, wells, points in (
                ("M2", dict(M3=(0, 0), TP=(-14, 2)), (), [(8 + x, y) for x, y in beside] + [(.3, 7 + y) for y in (-.4, 0, .3)]),
                ("M7", dict(M1=(0, 0)), [D(-10, -16, 30, 16)], [(8 + x, y) for x, y in beside] + [(16, 3.7), (16, 4.1)])):
            with self.subTest(moved):
                self.start(moved, (30, 14) if moved == "M2" else (70, 14), fixed, wells, D(-22, -18, 24, 20))
                unit = self.find(moved)
                cell, rows = unit.cell, []
                self.grab()
                for p in points:
                    got, _ = self.agree(p)
                    held = hooks.move.devices.held
                    rows.append((got, held and (set(held.rules), set(held.lines)), self.dimensions()))
                self.view.cancel()
                unit.delete()
                self.attach()
                self.view.zoom_box(self.box)
                for key, value in (("lib-name", ""), ("cell-name", cell.name), ("pcell-parameters", ""), ("array", "false"),
                                   ("place-origin", "true"), ("angle", "0"), ("mirror", "false"), ("scale", "1")):
                    self.view.set_config("edit-inst-" + key, value)
                self.view.switch_mode("instance")
                rate.gui.settle()
                seen = set()
                for p, (place, kept, values) in zip(points, rows):
                    self.send(pya.QEvent.MouseMove, *p)
                    held = hooks.placement.placer.held
                    now = held and (set(held.rules), set(held.lines))
                    self.assertEqual((now, self.dimensions()), (kept, values), (p, panel.status.text))
                    self.assertEqual(bool(self.marks()), bool(held))
                    at = spy.array.cplx_trans.disp
                    for axis, (a, b) in enumerate(zip((at.x / 1000, at.y / 1000), place)):
                        holds = held and (axis in held.rules or axis in held.lines)
                        self.assertAlmostEqual(a, b, delta=1e-6 if holds else .11, msg=(p, panel.status.text))
                        seen.add((axis, "rule" if held and axis in held.rules else "line" if holds else ""))
                self.assertGreater(len(seen), 4, seen)
                self.view.cancel()
                self.assertFalse(self.marks())
            self.doCleanups()

    def test_copies(self):
        """A copy of a device, alone or with a wire, rests beside its original as another device would. It lands where it is shown."""
        points = [(8 + x, y) for x in (-.6, -.3, 0, .3, .9) for y in (-.78, -.26, .26, .9)]
        points += [(.3, 6.6), (.3, 6.65), (.3, 7), (.3, 7.3)]

        # Native Move rounds the displacement from the press. Copy starts at a different
        # pixel in a different view. Ask for, and check, exactly the same grid point.
        def grid(p):
            return pya.DPoint(*(round(v / STEP) * STEP for v in p))

        def aim(p, offset):
            target = grid(p) + offset
            return target.x, target.y

        def check_input(p, start, wire=False):
            origin = pya.DPoint(*start).to_itype(self.layout.dbu)
            actual = origin + hooks.move.placed[0][0]
            self.assertEqual(actual, grid(p).to_itype(self.layout.dbu), p)
            if p in ((.3, 6.6), (.3, 6.65)):
                snap = p == (.3, 6.65)
                self.assertEqual(bool(hooks.move.devices.held), snap)
                self.assertEqual(self.dimensions(), ["1.4" if wire else "1.2"] if snap else [])
                shown = origin + pya.ICplxTrans.from_s(next(iter(hooks.move.applied))).disp
                self.assertEqual(shown, grid((0, 7) if snap else p).to_itype(self.layout.dbu))

        fixed = dict(M3=(0, 0), TP=(-14, 2))
        self.start("M2", (30, 14), fixed, (), D(-22, -18, 24, 20))
        offset = self.grab()
        rows = []
        for p in points:
            got, _ = self.agree(aim(p, offset))
            check_input(p, self.home)
            held = hooks.move.devices.held
            rows.append((got, held and (set(held.rules), set(held.lines)), self.dimensions()))
        self.view.cancel()
        self.doCleanups()
        for name in ("cm_duplicate_interactive", "cm_paste_interactive"):
            for wire in (False, True):
                with self.subTest(name, wire=wire):
                    self.start("M2", (30, 14), fixed, (), D(-22, -18, 24, 20))
                    metal = rate.layer(self.top, "M1")
                    if wire:
                        port = self.find("M3").bbox(self.layout.find_layer(*editor.LAYERS["M1"]))
                        metal.insert(pya.Box(port.left, port.top - 500, port.left + 1800, port.top + 3000))
                        self.attach()
                        self.view.zoom_box(self.box)
                    before = self.devices(), metal.size()
                    self.view.clear_selection()
                    self.view.switch_mode("select")
                    self.view.select_from(pya.DBox(-6, -8, 6, 12), pya.LayoutView.Replace) if wire else self.click(0, 0)
                    self.assertEqual(len(self.view.object_selection), 1 + wire)
                    if name == "cm_paste_interactive":
                        window.call_menu("cm_copy")
                    offset = self.pointer_offset((0, 0))
                    self.send(pya.QEvent.MouseMove, 0, 0)
                    window.call_menu(name)
                    rate.gui.settle()
                    for p, (place, kept, values) in zip(points, rows):
                        self.send(pya.QEvent.MouseMove, *aim(p, offset))
                        check_input(p, (0, 0), wire)
                        held = hooks.move.devices.held
                        now = held and (set(held.rules), set(held.lines))
                        if not wire:
                            self.assertEqual((now, self.dimensions()), (kept, values), (p, panel.status.text))
                        self.assertEqual(bool(self.marks()), bool(held))
                        at = pya.ICplxTrans.from_s(next(iter(hooks.move.applied))).disp
                        for axis, (a, b) in enumerate(zip((at.x / 1000, at.y / 1000), place)):
                            holds = held and (axis in held.rules or axis in held.lines)
                            if holds and wire and axis in held.lines:
                                continue  # The wire has lines of its own.
                            self.assertAlmostEqual(a, b, delta=1e-6, msg=(p, panel.status.text))
                    land = aim((8.3, .3), offset)
                    self.send(pya.QEvent.MouseMove, *land)
                    check_input((8.3, .3), (0, 0), wire)
                    self.assertEqual(self.dimensions(), ["1.4"], panel.status.text)
                    self.click(*land)
                    rate.gui.settle()
                    after = self.devices()
                    self.assertEqual(sorted((after - before[0]).elements()), [(8., 0.)], panel.status.text)
                    self.assertFalse(before[0] - after)
                    self.assertEqual(metal.size(), before[1] + wire)
                    window.cm_undo()
                    self.assertEqual((self.devices(), metal.size()), before)
                self.doCleanups()

    def devices(self):
        return Counter((round(i.dtrans.disp.x, 3), round(i.dtrans.disp.y, 3)) for i in self.top.each_inst())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DevicePlace)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device place failed")
