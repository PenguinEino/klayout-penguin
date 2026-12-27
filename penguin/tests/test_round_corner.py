# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#406 Past a corner of metal at 45°, as close as the rule and the grid allow, without aiming.

The gray around a corner is round. The place where the way turns to 45° in front of it and the one where it
turns back behind it pull the pointer. Real mouse events (synthetic Qt events, offscreen), all 8 ways around a
corner. The unmodified official deck judges what was drawn, and the same metal one grid step closer.
"""
import os
from pathlib import Path
import random
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
from real_keys import press
import shards
from test_path_turn import B, BACK, ENTER, P, PathKeepout, R, SIZES, STEP, Turn, WIDTH, editor, gui, hooks, marks, panel, qt
from penguin import path_grid, snap_marks, snap_pick

WAYS = [pya.Trans(n, mirror) for mirror in (False, True) for n in range(4)]
SHARES = [(layer, WAYS[i::2]) for layer in SIZES for i in (0, 1)]
# The line in front of the corner that the wire keeps, in x + y. The spacing itself is 1.98, 2.83 and 1.70.
CLOSEST = {"M1": 2000, "M2": 2850, "GC": 1700}
# From the center line to the sides of the wire at 45°, whose outline is on the grid.
HALF = {"M1": 1300, "M2": 2200, "GC": 800}
SHOWN = {"M1": "1.41", "M2": "2.02", "GC": "1.2"}
METAL = B(-7000, -9000, 0, 0)


def far(layer, tool="path"):
    """Beside the metal, from its side to the center line of the wire or to the side of the polygon."""
    return SIZES[layer][1] + SIZES[layer][0] // 2 * (tool == "path")


def corner(layer, tool="path"):
    """Where the way from the left turns to 45°, and where it turns down behind the corner at (0, 0)."""
    n = CLOSEST[layer] + HALF[layer] * (tool == "path") - far(layer, tool)
    return P(n, far(layer, tool)), P(far(layer, tool), n)


def text(value):
    return str(value / 1000).removesuffix(".0")


class Spot(pya.Point):
    def __repr__(self):
        return f"({self.x}, {self.y})"


class Round(Turn):
    def begin(self, layer, shapes=(METAL,), turn=pya.Trans(), angle="any", tool="path", net="B", at=None, view=pya.DBox(-16, -13, 14, 13)):
        """A pad of net A at the left of the start, turned together with the other metal."""
        WIDTH.setdefault(layer, SIZES[layer][0])
        self.start(layer, [], view=turn.to_dtype(1) * view, angle=angle)
        self.view.set_config("edit-path-width", str(SIZES[layer][0] / 1000))
        self.turn, self.half = turn, SIZES[layer][0] // 2
        self.top.clear()
        self.first = at or P(-12250, far(layer, tool))
        pad = B(-2500, -2500, 2500, 2500).moved(self.first.x, self.first.y)
        editor.put(self.top, "A", {layer: R(pad.transformed(turn))})
        for i, shape in enumerate(shapes):
            editor.put(self.top, net if net == "A" else f"B{i}", {layer: R(shape.transformed(turn))})
        self.ed.refresh()
        gui.settle()
        self.old = self.shapes()
        self.mode(tool)
        self.go(self.first, click=True)

    def points(self):
        return [Spot(p.x, p.y) for p in super().points()]

    def go(self, p, dx=0, dy=0, click=False):
        self.at((p.x + dx) / 1000, (p.y + dy) / 1000, click)

    def zoom(self):
        """So close that the places in the next lines do not pull each other."""
        self.view.zoom_box(self.turn.to_dtype(1) * pya.DBox(-3, -3, 6, 6))
        gui.settle()

    def around(self, layer):
        """Two clicks that are some pixels off, and the wire is around the corner."""
        turn, back = corner(layer)
        self.go(turn, 70, 60)
        self.assertEqual(self.points(), [self.first, turn], panel.status.text)
        self.go(turn, 70, 60, True)
        self.go(back, 40, -60)
        self.assertEqual(self.points(), [self.first, turn, back], panel.status.text)
        return turn, back

    def table(self, items, code=".S1"):
        """[(layer, others, metal, metal that is too close)], each judged by the official deck."""
        fine, close, places = [], [], {layer: set() for layer in SIZES}
        for count, (layer, others, metal, closer) in enumerate(items):
            at = count % 10, count // 10
            place = pya.Trans(60000 * at[0], 60000 * at[1])
            places[layer].add(at)
            for out, shape in ((fine, metal), (close, closer)):
                out += [(layer, p.transformed(place)) for r in (shape, others) for p in r.each()]
        layers = [layer for layer in SIZES if places[layer]]
        results = iter(self.officials([[s for s in shapes if s[0] == layer] for layer in layers for shapes in (fine, close)]))
        for layer in layers:
            with self.subTest(layer=layer):
                found = next(results)  # A gate alone has no contact.
                self.assertEqual([f for f in found if layer != "GC" or f[0].startswith(("GC.S", "GC.W", "ERR"))], [])
            with self.subTest(layer=layer, closer=True):
                found = next(results)
                self.assertEqual({at for rule, at in found if rule == layer + code}, places[layer], {f[0] for f in found})

    def ways(self):
        """(the dashed lines, the directions in the circle), turned back to the way from the left."""
        back, found = self.turn.inverted(), [m for m in hooks.guides if not m._destroyed()]
        # Mirroring an Edge swaps its ends to keep its interior on the same side.
        # A guide instead runs from the turn to the next click, even in a mirror.
        lines = [m.edge.to_itype(.001) for m in found if type(m) is snap_marks.Way]
        ways = [back * pya.Vector(round(m.way.x), round(m.way.y)) for m in found if type(m) is snap_marks.Node and m.way]
        return [(back * e.p1, back * e.p2) for e in lines], ways

    def to_edge(self, layer, tool, way=pya.Trans(), shapes=(METAL,), angle="any"):
        """A drawing that runs along the metal from its last click. Returns the points up to there."""
        self.begin(layer, shapes, way, angle, tool, at=P(-12250, 6000) if tool == "polygon" else None)
        if tool == "path":
            return [self.first]
        self.go(P(-12250, far(layer, tool)), click=True)
        return [self.first, P(-12250, far(layer, tool))]

    def picture(self, name):
        self.view.set_config("background-color", "#000000")
        gui.settle()
        self.canvas.grab().save(os.path.join(os.environ.get("PENGUIN_RESULTS", "/tmp"), name + ".png"))

    def closer(self, metal, by):
        return metal.moved(self.turn * pya.Vector(*by))

    @shards.split
    def test_official(self):
        """The Path passes a corner, ends beside it, ends at a side of metal and goes between two corners."""
        items = []
        for layer, ways in shards.part(SHARES):
            turn, back = corner(layer)
            line = 2 * CLOSEST[layer] + 2 * HALF[layer]
            other = B(line // 2, line - line // 2, line // 2 + 7000, line // 2 + 6000)
            floor = B(-7000, -9000, 14000, 0)
            for way in ways:
                for name, shapes in (("beside", [METAL]), ("around", [METAL]), ("gap", [METAL, other]), ("side", [floor])):
                    with self.subTest(layer=layer, way=str(way), name=name):
                        if name == "side":
                            # From a free place down to the side. The lower corner of the flush end is what comes close.
                            start = P(-3000, 9000)
                            self.begin(layer, shapes, way, at=P(-12250, 9000))
                            self.go(start, click=True)
                            end = SIZES[layer][1] + HALF[layer] // 2
                            self.go(P(start.x + start.y - end, end), 300, -300)
                            points = self.points()
                            self.assertEqual(points[1:], [start, P(start.x + start.y - end, end)], panel.status.text)
                        else:
                            self.begin(layer, shapes, way)
                            self.around(layer)
                            self.assertEqual(marks(), SHOWN[layer] + " o")
                        if name == "around":
                            self.go(back, click=True)
                            self.go(P(back.x, -6000), 60)
                            self.assertEqual(self.points(), [self.first, turn, back, P(back.x, -6000)], panel.status.text)
                            self.assertEqual(marks(), text(SIZES[layer][1]))
                        self.assertFalse(self.red())
                        metal = self.finish()
                        # The part along an axis would be too close as well if the wire moved towards it.
                        items.append((layer, R([s.transformed(way) for s in shapes]), metal,
                                      self.closer(metal, (0, -STEP) if name in ("side", "around") else (-STEP, 0))))
                    self.doCleanups()
        self.table(items)
        print(f"RATE round corner: {len(items)} wires, all exact")

    @shards.split
    def test_official_polygon(self):
        """The same for the sides of a Polygon."""
        items = []
        for layer, ways in shards.part(SHARES):
            turn, back = corner(layer, "polygon")
            for way in ways:
                with self.subTest(layer=layer, way=str(way)):
                    self.begin(layer, turn=way, tool="polygon", at=P(-12250, 6000))
                    self.go(P(-12250, turn.y), click=True)
                    self.go(turn, 70, 60)
                    self.assertEqual(marks(), text(SIZES[layer][1]) + " o")
                    self.go(turn, 70, 60, True)
                    self.go(back, 40, -60)
                    self.assertIn(SHOWN[layer], marks())
                    self.go(back, 40, -60, True)
                    self.go(P(back.x, -6000), 60, click=True)
                    self.go(P(9000, -6000), click=True)
                    self.go(P(9000, 6000), click=True)
                    press(ENTER)
                    gui.settle()
                    self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
                    outline = [P(-12250, 6000), P(-12250, turn.y), turn, back, P(back.x, -6000), P(9000, -6000), P(9000, 6000)]
                    drawn = R(pya.Polygon(outline).transformed(way))
                    self.assertTrue((self.shapes() ^ (self.old + drawn).merged()).is_empty(), panel.status.text)
                    # Only the side at 45° one grid step closer.
                    outline[2:4] = [turn - pya.Vector(STEP, 0), back - pya.Vector(0, STEP)]
                    items.append((layer, R(METAL.transformed(way)), drawn, R(pya.Polygon(outline).transformed(way))))
                self.doCleanups()
        self.table(items)
        print(f"RATE round corner polygon: {len(items)} outlines, all exact")

    def test_official_wide(self):
        """M1 that is wider than 10 µm keeps 2.0: 2.85 in x + y, and a place of its own for the turn."""
        metal, items = B(-13000, -13000, 0, 0), []
        for tool in ("path", "polygon"):
            out = 2000 + 900 * (tool == "path")
            turn = P(2850 + HALF["M1"] * (tool == "path") - out, out)
            back = P(turn.y, turn.x)
            for way in WAYS:
                with self.subTest(tool=tool, way=str(way)):
                    self.begin("M1", [metal], way, tool=tool, view=pya.DBox(-22, -14, 14, 14),
                               at=P(-18000, out if tool == "path" else 7000))
                    points = [self.first]
                    if tool == "polygon":
                        points.append(P(-18000, out))
                        self.go(points[-1], click=True)
                    points += [turn, back]
                    self.go(turn, 70, 60)
                    self.go(turn, 70, 60, True)
                    self.go(back, 40, -60)
                    self.assertIn("2.02", marks())
                    if tool == "path":
                        self.assertEqual(self.points(), points, panel.status.text)
                        shape = self.finish()
                        closer = self.closer(shape, (-STEP, 0))
                    else:
                        self.go(back, 40, -60, True)
                        points += [P(back.x, -6000), P(9000, -6000), P(9000, 7000)]
                        for p in points[-3:]:
                            self.go(p, click=True)
                        press(ENTER)
                        gui.settle()
                        shape = R(pya.Polygon(points).transformed(way))
                        self.assertTrue((self.shapes() ^ (self.old + shape).merged()).is_empty(), panel.status.text)
                        points[2:4] = [turn - pya.Vector(STEP, 0), back - pya.Vector(0, STEP)]
                        closer = R(pya.Polygon(points).transformed(way))
                    items.append(("M1", R(metal.transformed(way)), shape, closer))
                self.doCleanups()
        self.table(items, ".SW")
        print(f"RATE round corner of wide metal: {len(items)} drawings, all exact")

    @shards.split
    def test_any_place(self):
        """Wherever the pointer is around the corner, the wire keeps the spacing, and what was clicked stays."""
        rng, count, waits = random.Random(406), 0, 0
        places = [(layer, [(rng.uniform(-1, 7), rng.uniform(-3, 5)) for _ in range(160)]) for layer in SIZES]
        for layer, places in shards.part(places):
            places = iter(places)
            turn, back = corner(layer)
            shapes, others, seen = [], [], {}
            for way in (pya.Trans(), pya.Trans.M45):
                for clicks in ([], [turn], [P(turn.x - 600, turn.y)], [P(turn.x + 900, turn.y)], [turn, back]):
                    self.begin(layer, turn=way)
                    for p in clicks:
                        self.go(p)
                        placed = self.points()  # Something else can pull it.
                        self.go(p, click=True)
                    placed = placed if clicks else [self.first]
                    for _ in range(16):
                        x, y = next(places)
                        self.at(x, y)
                        if hooks.steer.result is None:
                            # The width is no spacing. Right behind a bend it becomes legal further out.
                            self.assertLess(min(abs(1000 * x - placed[-1].x), abs(1000 * y - placed[-1].y)), self.half)
                            self.assertIn(".W1", panel.status.text)
                            waits += 1
                            continue
                        points = self.points()
                        self.assertEqual(points[:len(placed)], placed)
                        self.assertFalse(self.red())
                        try:
                            path_grid.polygon(hooks.steer.result.path, STEP, SIZES[layer][0])
                        except ValueError:
                            waits += 1  # Two bends that are too close together. The next motion changes the last one.
                            continue
                        at = count % 20, count // 20
                        place = pya.Trans(60000 * at[0], 60000 * at[1])
                        seen[at] = str(way), x, y, points
                        count += 1
                        shapes.append((layer, hooks.steer.result.polygon.transformed(place)))
                        others.append((layer, pya.Polygon(METAL.transformed(way)).transformed(place)))
                    self.doCleanups()
            found = self.official(shapes + others)
            self.assertEqual([(rule, seen[at]) for rule, at in found if ".S" in rule], [])  # An end right behind a bend can still be too short.
        print(f"RATE round corner anywhere: {count} places, all far enough, {waits} waited")

    def test_pulls(self):
        """Along the border the turning point pulls some pixels. It has a circle, and the wire goes on past it."""
        for layer in SIZES:
            with self.subTest(layer=layer):
                self.begin(layer)
                turn, back = corner(layer)
                px = snap_pick.pixel(self.ed) / 1000
                seen = []
                for x in range(turn.x - 1500, turn.x + 1500, 50):
                    self.at(x / 1000, turn.y / 1000)
                    points = self.points()
                    self.assertEqual((len(points), points[1].y), (2, turn.y))
                    self.assertEqual(points[1] == turn, marks() == "o", (points[1].x, marks()))
                    if points[1] == turn:
                        seen.append(abs(x - turn.x) / 1000 / px)
                    else:
                        self.assertLess(abs(points[1].x - x), 13000 * px)
                self.assertTrue(5 < max(seen) < 13, seen)
                # Behind the corner the same on the way at 45°.
                self.go(turn, click=True)
                seen = []
                for n in range(-200, 1500, 50):
                    self.go(back, n, -n)
                    points = self.points()
                    self.assertEqual(points[:2], [self.first, turn])
                    self.assertEqual(points[2].x + points[2].y, back.x + back.y)
                    self.assertEqual(marks().split()[0 if "-" not in marks() else 1], SHOWN[layer])
                    if points[2] == back:
                        seen.append(n)
                self.assertTrue(min(seen) <= 0 < max(seen), seen)
            self.doCleanups()

    def test_right_angles(self):
        """Without 45° there is no such place, and no wire at 45°."""
        for tool in ("path", "polygon"):
            self.begin("M1", angle="ortho", tool=tool, at=P(-12250, 6000) if tool == "polygon" else None)
            turn, _ = corner("M1", tool)
            if tool == "polygon":
                self.go(P(-12250, turn.y), click=True)
            for x in range(-1000, 3000, 100):
                self.at(x / 1000, turn.y / 1000)
                self.assertTrue("o" not in marks() or "|" in marks(), (x, marks()))  # In line with the side of the metal.
                if tool == "path":
                    self.assertEqual(self.points()[1].y, turn.y)
                    self.assertEqual(self.points()[1].x == turn.x, x == turn.x)
            self.doCleanups()

    def test_shift(self):
        """Shift means right angles only, as the setting does. Without it the same place is at 45° again."""
        for tool in ("path", "polygon"):
            seen = {}
            for angle in ("any", "ortho"):
                self.begin("M1", angle=angle, tool=tool, at=P(-12250, 6000) if tool == "polygon" else None)
                turn, back = corner("M1", tool)
                if tool == "polygon":
                    self.go(P(-12250, turn.y), click=True)
                self.mouse(1, (turn.y + 60) / 1000, mods=qt.ShiftModifier)
                shapes, distances = [], hooks._distances
                self.addCleanup(setattr, hooks, "_distances", distances)
                hooks._distances = lambda shape: (shapes.append(str(shape)), distances(shape))[1]
                place = pya.DPoint((back.x + 700) / 1000, (back.y - 700) / 1000)
                for mods in (qt.ShiftModifier, qt.NoModifier, qt.ShiftModifier):
                    self.mouse(place.x + .5, place.y, click=False, mods=mods)
                    self.mouse(place.x, place.y, click=False, mods=mods)
                    seen.setdefault(angle, []).append(shapes[-1])
                    self.assertFalse(self.red())
                self.doCleanups()
            free, square = seen["any"], seen["ortho"]
            self.assertEqual({free[0], free[2], *square}, {square[0]})
            self.assertNotEqual(free[1], free[0])

    def test_way(self):
        """The dashed line at the turning point is the way that the drawing takes after a click there."""
        count = 0
        for tool in ("path", "polygon"):
            for layer in SIZES:
                turn, back = corner(layer, tool)
                for way in WAYS:
                    with self.subTest(tool=tool, layer=layer, way=str(way)):
                        points = self.to_edge(layer, tool, way)
                        self.go(turn, -1500)
                        self.assertEqual(self.ways(), ([], []))
                        self.go(turn, 70, 60)
                        lines, ways = self.ways()
                        self.assertEqual((lines, ways), ([(turn, back)], [pya.Vector(1, -1)]))
                        if way == pya.Trans() or layer == "M1":
                            self.picture(f"way-{tool}-{layer}-{str(way).split()[0]}-1")
                        self.go(turn, 1500)
                        self.assertEqual(self.ways(), ([], []))  # Gone as soon as the pointer leaves.
                        self.go(turn, 70, 60)
                        self.assertEqual(self.ways(), (lines, ways))
                        self.go(turn, 70, 60, True)
                        _, end = lines[0]
                        self.go(end, 40, -60)
                        self.assertEqual(self.ways(), ([], []))
                        self.assertIn("o", marks())
                        if way == pya.Trans():
                            self.picture(f"way-{tool}-{layer}-{str(way).split()[0]}-2")
                        self.go(end, 40, -60, True)
                        if tool == "path":
                            self.assertEqual(self.points(), [*points, turn, end])
                            shape = R(pya.Path([way * p for p in (*points, turn, end)], SIZES[layer][0]).polygon())
                            self.assertLess((self.finish() ^ shape).sized(-STEP).area(), 1)  # But for the grid of its sides.
                        else:
                            points += [turn, end, P(end.x, -6000), P(9000, -6000), P(9000, 6000)]
                            for p, dx in zip(points[-3:], (60, 0, 0)):
                                self.go(p, dx, click=True)
                            press(ENTER)
                            gui.settle()
                            drawn = R(pya.Polygon(points).transformed(way))
                            self.assertTrue((self.shapes() ^ (self.old + drawn).merged()).is_empty(), panel.status.text)
                        count += 1
                    self.doCleanups()
        print(f"RATE way at 45°: {count} drawings, all along the dashed line")

    def test_no_way(self):
        """No line where the drawing cannot go: with right angles only, with Shift, with Ctrl and behind other metal."""
        for tool in ("path", "polygon"):
            for layer in SIZES:
                turn, back = corner(layer, tool)
                with self.subTest(tool=tool, layer=layer):
                    self.to_edge(layer, tool, angle="ortho")
                    self.go(turn)
                    self.assertEqual(self.ways(), ([], []))
                    self.doCleanups()
                    self.to_edge(layer, tool)
                    for mods, shown in ((qt.NoModifier, 1), (qt.ShiftModifier, 0), (qt.NoModifier, 1),
                                        (qt.ControlModifier, 0), (qt.NoModifier, 1)):
                        for x in (turn.x + 1500, turn.x):  # A key alone is no motion.
                            self.mouse(x / 1000, turn.y / 1000, click=False, mods=mods)
                        self.assertEqual([len(found) for found in self.ways()], [shown, shown], str(mods))
                    self.doCleanups()
                    # Metal below leaves no room to turn down behind the corner.
                    floor = B(1000, -9000, 9000, back.y - far(layer, tool) + STEP)
                    self.to_edge(layer, tool, shapes=[METAL, floor])
                    self.go(turn)
                    lines, _ = self.ways()
                    self.assertEqual(lines, [])
                self.doCleanups()

    def test_way_and_values(self):
        """At every zoom the dashes keep clear of the values, and at a usual one they are there."""
        for tool in ("path", "polygon"):
            for layer in SIZES:
                self.to_edge(layer, tool)
                turn, _ = corner(layer, tool)
                for zoom in (6, 13, 25, 50):
                    for start in (-8, -2):  # With a long and with a short side in view.
                        with self.subTest(tool=tool, layer=layer, zoom=zoom, start=start):
                            self.view.zoom_box(pya.DBox(start, -zoom, start + 2 * zoom, zoom))
                            gui.settle()
                            self.go(turn, 300)
                            self.go(turn)
                            self.assertEqual(len(self.ways()[0]), 1)
                            width, height = self.view.viewport_width(), self.view.viewport_height()
                            for ratio in (1, 2):
                                image = pya.QImage(width, height, pya.QImage.Format_RGB32)
                                painter = pya.QPainter(image)
                                pen, dashes, values = snap_marks._Pen(painter, self.view, ratio, height), [], []
                                pen.line = lambda a, b: dashes.append(pya.DBox(a, b)) if a.x != b.x and a.y != b.y else None
                                pen.draw([m for m in hooks.guides if not m._destroyed()])
                                values = pen.taken
                                painter.end()
                                self.assertFalse([d for d in dashes for v in values if d.touches(v)])
                                if zoom <= 13 and ratio == 1:
                                    self.assertGreater(len(dashes), 5)
                self.doCleanups()

    def test_further_out(self):
        """A place that was clicked does not move. The way from there keeps its own distance, without a dimension."""
        for layer in SIZES:
            with self.subTest(layer=layer):
                self.begin(layer)
                self.zoom()
                turn, back = corner(layer)
                self.go(turn, 200, click=True)
                self.assertEqual(self.points(), [self.first, turn + pya.Vector(200, 0)])
                # The place behind the corner is again on the border of its side.
                self.go(back, 40, 160)
                self.assertEqual(self.points(), [self.first, turn + pya.Vector(200, 0), back + pya.Vector(0, 200)])
                self.assertEqual(marks(), "o")
            self.doCleanups()

    def test_too_close(self):
        """From a click where 45° has no room yet, the wire goes on along the border first, and the click stays."""
        for layer in SIZES:
            with self.subTest(layer=layer):
                self.begin(layer)
                self.zoom()
                turn, back = corner(layer)
                self.go(turn, -600, click=True)
                self.go(back, -600)
                points = self.points()
                self.assertEqual(points[:2], [self.first, turn - pya.Vector(600, 0)])
                self.assertEqual(points[2].y, turn.y)
                self.assertGreaterEqual(points[2].x, turn.x)
                self.assertFalse(self.red())
                self.finish()
            self.doCleanups()

    def test_narrow(self):
        """Between two corners there is one line at 45°. With one grid step less there is none."""
        for layer in SIZES:
            for less in (0, STEP):
                with self.subTest(layer=layer, less=less):
                    turn, back = corner(layer)
                    line = 2 * CLOSEST[layer] + 2 * HALF[layer] - less
                    other = B(line // 2, line - line // 2, line // 2 + 7000, line // 2 + 6000)
                    if less:
                        other = B(line // 100 * 50, line - line // 100 * 50, line // 2 + 7000, line // 2 + 6000)
                    self.begin(layer, [METAL, other])
                    self.go(turn, click=True)
                    self.go(back)
                    # The other metal is already in front of the wire. It waits there at the last click.
                    self.assertEqual(self.points(), [self.first, turn - pya.Vector(STEP, 0)] if less
                                     else [self.first, turn, back])
                    self.assertFalse(self.red())
                self.doCleanups()

    def test_wait_between_corners(self):
        """No diagonal fits. A click must not add a one-grid bend away from the pointer."""
        turn, back = corner("M1")
        stop = turn - pya.Vector(STEP, 0)
        for way in WAYS:
            for resume in (False, True):
                with self.subTest(way=str(way), resume=resume):
                    self.begin("M1", [METAL, B(3250, 3300, 10250, 9300)], way)
                    self.go(turn, click=True)
                    self.go(back, 0, STEP)
                    points = [self.first, stop]
                    self.assertEqual(self.points(), points)
                    self.assertFalse(self.red())
                    self.go(back, 0, STEP, click=True)
                    if resume:
                        points.append(P(stop.x, 6300))
                        self.go(points[-1], click=True)
                    self.assertEqual(self.points(), points)
                    self.assertFalse(self.red())
                    self.finish()
                    wire = R(pya.Path([way * p for p in points], 1800).polygon())
                    self.assertTrue((self.shapes() ^ (self.old | wire)).is_empty())
                    self.assertFalse(editor.snapshot(self.top, None).report(True))
                    self.undo()
                self.doCleanups()

    def test_intended_step_and_return(self):
        """The hand can still add one grid step, double back over the same wire and turn."""
        turn, _ = corner("M1")
        self.begin("M1", [])
        self.go(turn, click=True)
        self.zoom()
        step = turn + pya.Vector(STEP, 0)
        self.go(step, click=True)
        self.assertEqual(self.points(), [self.first, turn, step])
        back, end = P(-1500, turn.y), P(-1500, 4800)
        self.go(back, click=True)
        self.go(end, click=True)
        self.assertEqual(self.points(), [self.first, turn, step, back, end])
        self.assertFalse(self.red())
        self.finish()
        self.assertFalse(editor.snapshot(self.top, None).report(True))
        self.undo()

    def test_intended_short_bend(self):
        """In open space a one-grid bend towards the pointer still fails the width check."""
        turn, _ = corner("M1")
        self.begin("M1", [])
        self.go(turn, click=True)
        self.zoom()
        self.go(turn, 0, STEP)
        self.assertIn("M1.W1", {f.rule for f in hooks.faults})
        self.go(turn, 0, STEP, click=True)
        self.key(qt.Key_Return)
        gui.settle()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertTrue((self.shapes() ^ self.old).is_empty())

    def test_own_net(self):
        """Around other metal of its own net the wire leaves the same gap, and it still joins it at the side."""
        for layer in SIZES:
            with self.subTest(layer=layer):
                self.begin(layer, net="A")
                self.go(P(-1000, 500))
                self.assertLess(self.points()[-1].y, 0)
                self.around(layer)
                self.assertEqual(marks(), SHOWN[layer] + " o")
                self.assertFalse(self.red())
            self.doCleanups()

    def test_back(self):
        """One click is one step, and the place behind the corner is found again."""
        self.begin("M1")
        turn, back = self.around("M1")
        self.go(back, click=True)
        self.go(P(back.x, -5000))
        press(BACK)
        self.go(back, 60, -40)
        self.assertEqual(self.points(), [self.first, turn, back])
        press(BACK)
        self.go(turn, 60)
        self.assertEqual(self.points(), [self.first, turn])

    def test_outline(self):
        """The widths above are the ones of the outline that the layout gets."""
        for layer, (width, _) in SIZES.items():
            path = pya.Path([P(0, 0), P(20000, 20000)], width)
            sides = [abs(p.x - p.y) for p in path_grid.polygon(path, STEP, width).each_point_hull()]
            self.assertEqual(max(sides), HALF[layer], layer)


if __name__ == "__main__":
    names = [n for n in vars(Round) if n.startswith("test_")]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, Round)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Round corner failed")
