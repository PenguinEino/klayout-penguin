# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#403 The Path goes straight on to the exact minimum spacing. Its corner goes back as soon as the wire turns.

Only a corner that nobody has clicked goes back. Real mouse events (synthetic Qt events, offscreen), from all
four sides. The unmodified official deck judges what was drawn, and the same metal one grid step closer.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree

import pya
from penguin import snap_pick

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shards
import test_drawing_boundaries as deck
import test_typed_values as typed
import together
from real_keys import CONTROL, SHIFT, press
from test_path_keepout import B, P, R, SPACE, WIDTH, PathKeepout, editor, gui, hooks, panel, qt
from test_snap_scenes import marks

STEP, START, BACK, ENTER = 50, P(-12250, 0), int(qt.Key_Backspace), int(qt.Key_Return)
SIZES = {"M1": (1800, 1400), "M2": (3000, 2000), "GC": (1000, 1200)}  # Width and spacing.
TURNS = [pya.Trans(n) for n in range(4)]


def peers(half, space):
    """The metal in front of a wire that comes from the left."""
    return {"wall": [B(0, -14000, 6000, 14000)],
            "corner in front": [B(0, 300, 5000, 14000)],
            "corner beside": [B(0, half + 600, 5000, 14000)],
            "gap": [B(0, space // 2, 5000, 14000), B(0, -14000, 5000, -space // 2)]}


class Turn(PathKeepout):
    type = typed.Typed.type

    def begin(self, layer, shapes, turn=pya.Trans(), angle="any"):
        """A pad of net A at the left, turned together with the other metal."""
        WIDTH.setdefault(layer, SIZES[layer][0])
        self.start(layer, [], view=pya.DBox(-19, -17, 19, 17), angle=angle)
        self.view.set_config("edit-path-width", str(SIZES[layer][0] / 1000))
        self.turn, self.half = turn, SIZES[layer][0] // 2
        self.top.clear()
        editor.put(self.top, "A", {layer: R(B(-14000, -1500, -10500, 1500).transformed(turn))})
        for i, shape in enumerate(shapes):
            editor.put(self.top, f"B{i}", {layer: R(shape.transformed(turn))})
        self.ed.refresh()
        gui.settle()
        self.old = self.shapes()
        self.mode("path")
        self.at(START.x / 1000, 0, True)

    def at(self, x, y, click=False):
        p = self.turn * pya.Point(round(x * 1000), round(y * 1000))
        self.mouse(p.x / 1000, p.y / 1000, click=click)

    def points(self):
        self.assertIsNotNone(hooks.steer.result, panel.status.text)
        back, found = self.turn.inverted(), []
        for p in hooks.steer.result.path.each_point():
            if not found or back * p != found[-1]:
                found.append(back * p)
        return found

    def wall(self, layer, angle="any", turn=pya.Trans()):
        self.begin(layer, [B(0, -14000, 6000, 14000)], turn, angle)
        return -SIZES[layer][1]

    def finish(self):
        """Click and Enter. The metal that is then in the layout, as if the wire had come from the left."""
        shown = R(hooks.steer.result.polygon)
        press(ENTER)
        gui.settle()
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        drawn = (self.shapes() - self.old).merged()
        self.assertTrue((drawn - shown).is_empty())
        self.assertFalse(drawn.is_empty(), panel.status.text)
        return shown.merged()

    @shards.split
    def test_official(self):
        """Straight on, and to both sides: nothing is wrong, and one grid step closer the spacing is."""
        fine, close, count = [], [], 0
        for layer, (width, space), n in shards.part([(k, v, n) for k, v in SIZES.items() for n in range(4)]):
            for name, shapes in list(peers(width // 2, space).items())[n:n + 1]:
                for turn in TURNS:
                    for side, click in ((0, False), (1, False), (-1, False), (1, True), (-1, True)):
                        if side < 0 and name.startswith("corner"):
                            continue  # Nothing is there.
                        with self.subTest(layer=layer, name=name, turn=str(turn), side=side, click=click):
                            self.begin(layer, shapes, turn)
                            for x in range(-9000, -500, 250):
                                self.at(x / 1000, .1)
                                straight = self.points()
                                if straight[1].x < x - 250:
                                    break  # The last place for a bend. The exact spacing is up to half a width further.
                            self.at((straight[1].x + width // 2) / 1000, .1)
                            straight = self.points()
                            self.assertEqual((straight[0], len(straight), straight[1].y), (START, 2, 0))
                            if click:
                                self.at((straight[1].x + width // 2) / 1000, .1, True)  # #445
                            if side:
                                self.at(.5, side * 8)
                                points = self.points()
                                if click and name == "corner beside":
                                    self.assertEqual(points, straight)  # Half a width is not enough there. It stays.
                                    self.key(qt.Key_Escape)
                                    self.doCleanups()
                                    continue
                                self.assertEqual(points, [START, points[1], P(points[1].x, side * 8000)])
                                if name != "corner beside":
                                    self.assertEqual(points[1].x, straight[1].x - width // 2)
                            self.assertFalse(self.red())
                            metal = self.finish()
                            others = R([s.transformed(turn) for s in shapes])
                            place = pya.Trans(60000 * (count % 10), 60000 * (count // 10))
                            count += 1
                            for out, by in ((fine, 0), (close, STEP)):
                                moved = metal.moved(turn * pya.Vector(by, 0))
                                out += [(layer, p.transformed(place)) for r in (moved, others) for p in r.each()]
                        self.doCleanups()
        tables = [(layer, shapes, wrong) for layer in SIZES for shapes, wrong in ((fine, 0), (close, 1))
                  if any(k == layer for k, _ in shapes)]
        results = self.officials([[s for s in shapes if s[0] == layer] for layer, shapes, _ in tables])
        for (layer, shapes, wrong), found in zip(tables, results):
            with self.subTest(layer=layer, closer=wrong):
                places = {(round(p.bbox().center().x / 60000), round(p.bbox().center().y / 60000))
                          for k, p in shapes if k == layer}
                if wrong:
                    self.assertEqual({at for rule, at in found if rule == layer + ".S1"}, places)
                else:  # A gate alone has no contact.
                    self.assertEqual([f for f in found if layer != "GC" or f[0].startswith(("GC.S", "GC.W", "ERR"))], [])
        print(f"RATE official: {count} wires, all exact")

    def official(self, shapes):
        """(rule, place in the table) of what the official deck finds."""
        return self.officials([shapes])[0]

    def officials(self, tables):
        """official() for each table. The decks run side by side."""
        folders, results = [], []
        for shapes in tables:
            folders.append((Path(tempfile.mkdtemp(prefix="deck-", dir=os.environ.get("PENGUIN_RESULTS"))),))
            deck.write(*folders[-1], shapes)
        together.in_order(deck.judge, folders, lambda _, out: results.append(self.marked(out)))
        return results

    def marked(self, out):
        found = []
        for item in ElementTree.parse(out / "drc.lyrdb").getroot().iter("item"):
            rule = item.findtext("category").strip("'").split(":")[0]
            text = item.findtext("values/value")
            x, y = (float(v) for v in text[text.index("(") + 1:].split(";")[0].split(","))
            found.append((rule, (round(x / 60), round(y / 60))))
        return found

    def test_goes_back_before_the_click(self):
        """The corner is behind the border while the pointer is beside the wire, and at the border when it returns."""
        for layer in SIZES:
            for angle in ("any", "ortho", "diagonal"):
                with self.subTest(layer=layer, angle=angle):
                    border = self.wall(layer, angle)
                    half = self.half
                    for _ in range(2):
                        self.at(1, 0)
                        self.assertEqual(self.points(), [START, P(border, 0)], panel.status.text)
                        self.assertEqual(marks(), str(SIZES[layer][1] / 1000).removesuffix(".0"))
                        for y in (4, 9, -7):
                            self.at(1, y)
                            self.assertEqual(self.points(), [START, P(border - half, 0), P(border - half, y * 1000)],
                                             panel.status.text)
                            self.assertEqual(marks(), str(SIZES[layer][1] / 1000).removesuffix(".0"))
                            self.assertFalse(self.red())
                    # The wire turns once the pointer is outside of its width, and never flies away.
                    for y in range(0, 2 * half, 100):
                        self.at(1, y / 1000)
                        points = self.points()
                        self.assertLessEqual(abs(points[-1].y - y), half, (y, points))
                        self.assertIn(len(points), (2, 3))
                        self.assertFalse(self.red())
                self.doCleanups()

    def test_free_again(self):
        """Back on the line in front of the wall, the wire has forgotten it."""
        for start in ((1, 0), (-4, 0)):
            self.wall("M1")
            self.at(*start)
            self.at(-6, 5)
            beside = self.points()
            self.at(-6, 0)
            self.at(-6, 5)
            self.assertEqual(self.points(), [START, P(-11000, 0), P(-6000, 5000)] if start[0] < 0
                             else [START, P(-11000, 0), P(-6000, 5000)])
            self.assertEqual(len(beside), 3)
            self.assertEqual(beside[1], P(-6000, 0) if start[0] > 0 else P(-11000, 0))
            self.doCleanups()

    def test_click_goes_back(self):
        """#445 A corner that the border has placed goes back by half a width for a bend, as without the click."""
        for layer in SIZES:
            for turn in TURNS:
                for angle in ("any", "ortho"):
                    with self.subTest(layer=layer, turn=str(turn), angle=angle):
                        border = self.wall(layer, angle, turn)
                        self.at(1, 0)
                        self.at(1, 0, True)
                        room = P(border - self.half, 0)
                        for _ in range(2):
                            for x, y in ((1, 0), (1, .3), (1, .8 * self.half / 1000)):
                                self.at(x, y)
                                self.assertEqual(self.points(), [START, P(border, 0)], (x, y))
                            for x, y in ((1, 2), (1, 6), (1, -6), (border / 1000, 9)):
                                self.at(x, y)
                                self.assertEqual(self.points(), [START, room, P(room.x, y * 1000)], (x, y))
                                self.assertFalse(self.red(), panel.status.text)
                        for x, y in ((-4, 6), (-6, -7)):
                            self.at(x, y)
                            self.assertEqual(self.points()[:2], [START, room])
                            self.assertEqual(self.points()[-1].y, y * 1000)
                            self.assertFalse(self.red())
                        for x, y in ((1, 6), (-2.5, 6), (-3, 6), (-3.2, 6), (-3.4, 6)):
                            self.at(x, y)  # Where there is no room for one more corner, it runs beside the pointer.
                            self.assertEqual(self.points()[:2], [START, room], (x, y))
                            self.assertFalse(self.red())
                        for x, y in ((-4, 0), *(((-8, -1.5), (-8, 3)) if angle == "any" else ())):
                            self.at(x, y)  # Back over the wire is no bend.
                            self.assertEqual(self.points(), [START, P(border, 0)], (x, y))
                        # One click is one step, also the one that has moved the corner.
                        self.at(1, 6)
                        self.at(1, 6, True)
                        self.at(-3, 11)
                        self.assertEqual(self.points()[:3], [START, room, P(room.x, 6000)])
                        press(BACK)
                        self.at(1, 0)
                        self.assertEqual(self.points(), [START, P(border, 0)])
                        self.at(1, 6)
                        self.assertEqual(self.points(), [START, room, P(room.x, 6000)])
                        press(BACK)
                        self.at(-6, 0)
                        self.assertEqual(self.points(), [START, P(-6000, 0)])
                        self.at(1, 6)
                        press("Z", CONTROL | SHIFT)
                        self.assertEqual(self.points(), [START, room, P(room.x, 6000)])
                        press("Z", CONTROL | SHIFT)
                        self.at(-3, 11)
                        self.assertEqual(self.points()[:3], [START, room, P(room.x, 6000)])
                        self.assertFalse(self.red())
                        self.finish()
                    self.doCleanups()

    def test_length_after_going_back(self):
        """#445 A length that is entered then starts at the corner on display, not where it was clicked."""
        for layer in SIZES:
            for angle in ("any", "ortho"):
                with self.subTest(layer=layer, angle=angle):
                    border = self.wall(layer, angle)
                    self.at(1, 0)
                    self.at(1, 0, True)
                    self.at(1, 6)
                    room = P(border - self.half, 0)
                    self.type("edt::PathConnectionToolboxWidget", 0, 5)
                    self.canvas.setFocus()
                    self.assertNotIn("Rejected", panel.status.text)
                    self.at(-7, 12)
                    self.assertEqual(self.points()[:3], [START, room, P(room.x, 5000)])
                    self.assertFalse(self.red())
                    press(BACK)
                    self.at(1, 0)
                    self.assertEqual(self.points(), [START, P(border, 0)])
                    # Straight ahead the corner on display is the one that was clicked.
                    self.type("edt::PathConnectionToolboxWidget", 0, 5)
                    self.canvas.setFocus()
                    self.assertIn("Rejected", panel.status.text)
                self.doCleanups()

    def test_only_the_last_corner(self):
        """The corner before the last one stays, and so does what has not been placed by a border."""
        for angle in ("any", "ortho"):
            # With Ctrl the user has placed it, although it is at the same place.
            self.wall("M1", angle)
            self.at(-5, 0)
            self.mouse(-1.4, 0, click=True, mods=qt.ControlModifier)
            self.at(1, 6)
            self.assertEqual(self.points(), [START, P(-1400, 0)])
            self.doCleanups()
            # Two walls. The first corner is no longer the last one.
            self.begin("M1", [B(0, -14000, 6000, 14000), B(-8000, 8000, -100, 14000)], angle=angle)
            for x, y in ((1, 0), (1, 7)):
                self.at(x, y)
                self.at(x, y, True)
            self.assertEqual(self.points()[:3], [START, P(-2300, 0), P(-2300, 6600)])
            self.at(-7, 7)
            self.assertEqual(self.points(), [START, P(-2300, 0), P(-2300, 5700), P(-7000, 5700)])
            self.assertFalse(self.red())
            self.at(-2.3, 7)
            self.assertEqual(self.points(), [START, P(-2300, 0), P(-2300, 6600)])
            self.doCleanups()

    def test_click_with_room(self):
        """The place up to which a bend has room pulls as well. A corner that was clicked there stays and turns."""
        for layer in SIZES:
            for angle in ("any", "ortho"):
                with self.subTest(layer=layer, angle=angle):
                    border = self.wall(layer, angle)
                    room = P(border - self.half, 0)
                    self.at(room.x / 1000 - .1, .05)
                    self.assertEqual(self.points(), [START, room])
                    self.at(room.x / 1000, 0, True)
                    self.at(1, 6)
                    self.assertEqual(self.points(), [START, room, P(room.x, 6000)])
                    self.at(1, -6)
                    self.assertEqual(self.points(), [START, room, P(room.x, -6000)])
                    # Straight on it still goes to the border.
                    self.at(1, .1)
                    self.assertEqual(self.points(), [START, room, P(border, 0)])
                self.doCleanups()

    def test_typed_stays(self):
        """A length that was entered stays, also where it leaves no room for a bend, or is what the border would give."""
        for angle in ("any", "ortho"):
            for length, turns, x in ((9.95, True, -5), (10, False, -5), (10.4, False, -5), (10.85, False, -5),
                                     (10.85, False, 1)):
                with self.subTest(angle=angle, length=length, x=x):
                    self.wall("M1", angle)
                    self.at(x, 0)
                    self.type("edt::PathConnectionToolboxWidget", length, 0)
                    self.canvas.setFocus()
                    end = P(START.x + round(length * 1000), 0)
                    self.at(1, 6)
                    self.assertEqual(self.points(), [START, end] + [P(end.x, 6000)] * turns, panel.status.text)
                    self.assertFalse(self.red(), panel.status.text)
                self.doCleanups()

    def test_undo(self):
        """One click is one step, also with the corner that went back."""
        self.wall("M1")
        self.at(1, 0)
        self.at(1, 6)
        shown = self.points()
        self.at(1, 6, True)
        self.at(-3, 11)
        after = self.points()
        self.assertEqual(after[:2], shown[:2])
        press(BACK)
        self.at(1, 6)
        self.assertEqual(self.points(), shown)
        self.at(1, 0)
        self.assertEqual(self.points(), [START, P(-1400, 0)])

    def test_past_a_corner(self):
        """The closer way wins. Far beyond a corner that is only a little in the way, the wire passes beside it."""
        self.begin("M1", [B(0, 300, 9000, 14000)])
        seen = []
        for x in (*range(-4000, 6000, 100), *range(6000, -4000, -100)):
            self.at(x / 1000, .1)
            points = self.points()
            self.assertFalse(self.red())
            if points[-1].y:
                self.assertEqual(points[-1].y, 300 - 1400 - 900)
                self.assertLess(abs(points[-1].x - x), 600)  # Or in line with the middle of the metal.
            else:
                self.assertEqual(len(points), 2)
                self.assertLessEqual(points[-1].x, -1400)
            where = "beside" if points[-1].y else "border" if points[-1].x == -1400 else "before"
            if seen[-1:] != [where]:
                seen.append(where)
        self.assertEqual(seen, ["before", "border", "beside", "border", "before"])

    def ended(self, layer, turn, side, corner, angle, bare=False):
        """A wall that ends 6 µm to one side of the wire. It comes from its start, or from a corner that was clicked."""
        first = 5.5 * side if corner else 0
        wall = B(0, -14000, 5000, 6000 + round(abs(first) * 1000))
        self.begin(layer, [] if bare else [wall if side > 0 else wall.transformed(pya.Trans.M0)], turn, angle)
        if corner:
            self.at(START.x / 1000, first)
            self.at(START.x / 1000, first, True)
        return first

    @shards.split
    def test_keeps_the_order(self):
        """#403 Past the end of the metal the wire still runs along it. Small steps of the pointer never turn it over."""
        cases = [(layer, turn, side, corner, angle) for layer in SIZES for turn in TURNS for side in (1, -1)
                 for corner in (False, True) for angle in ("ortho", "any")]
        for n, (layer, turn, side, corner, angle) in shards.part(list(enumerate(cases))):
            with self.subTest(layer=layer, turn=str(turn), side=side, corner=corner, angle=angle):
                first = self.ended(layer, turn, side, corner, angle)
                before = [START] + [P(START.x, round(first * 1000))] * corner
                border, px = -SIZES[layer][1], snap_pick.pixel(self.ed)
                back = P(border - self.half, first * 1000)
                x = border / 1000 + (.1, .3, 1.2, 3)[(n // 2 + n // 16) % 4]
                for i in range(12, -1, -1):
                    self.at(x - .4 * i, first)
                self.assertEqual(self.points(), [*before, P(border, first * 1000)])
                y, bent = first, False
                while abs(y) < abs(first) + 11:
                    y += .4 * side
                    self.at(x, y)
                    points = self.points()
                    self.assertFalse(self.red(), y)
                    self.assertEqual(points[:-1], [*before, back] if bent or len(points) > len(before) + 1 else before, y)
                    bent = len(points) > len(before) + 1
                    if bent:
                        self.assertEqual(points[-1].x, back.x)
                        self.assertLessEqual(abs(points[-1].y - y * 1000), max(self.half, 400), y)
                self.assertTrue(bent)
                # Further ahead it turns over once, not at the first pixel, and not back at the same place.
                start, turned = x, None
                while x < start + 3:
                    x += .1
                    self.at(x, y)
                    points = self.points()
                    self.assertFalse(self.red(), x)
                    if points[:-1] != [*before, back] and turned is None:
                        turned = x
                        self.assertGreater((x - start) * 1000, (snap_pick.LEAVE - 1) * px)
                    if angle == "ortho":
                        self.assertEqual(points[:-1], [*before, back if turned is None else P(START.x, points[-1].y)], x)
                        if turned is not None:
                            self.assertLessEqual(abs(points[-1].x - x * 1000), snap_pick.LEAVE * px + 100)
                self.assertIsNotNone(turned)
                self.assertLess((turned - start) * 1000, snap_pick.LEAVE * px + self.half + 200)
                while angle == "ortho" and x > back.x / 1000 + .5:
                    x -= .1
                    self.at(x, y)
                    self.assertEqual(self.points()[-2].x, START.x, x)
                self.at(back.x / 1000 - 1, y)
                self.assertEqual(self.points()[:len(before)], before)
                if angle == "ortho":
                    self.assertEqual(self.points()[-2], P(self.points()[-1].x, first * 1000))
            press(int(qt.Key_Escape))
            self.doCleanups()

    def test_free_order(self):
        """Without metal the same motion always goes to the side last, right below the pointer."""
        for corner in (False, True):
            first = self.ended("M1", TURNS[0], 1, corner, "ortho", bare=True)
            for i in range(60):
                self.at(-1.2, first + .2 * i)
                *_, turn, end = self.points()
                if i > 5:
                    self.assertEqual((turn.y, turn.x), (first * 1000, end.x))
                    here = P(-1200, round(1000 * first + 200 * i))
                    self.assertLessEqual(end.distance(here), snap_pick.LEAVE * snap_pick.pixel(self.ed))
            self.doCleanups()

    def test_click_past_the_end(self):
        """The click takes what is on display, and the wire goes on from there. A slash turns the wire over at once."""
        for angle in ("ortho", "any"):
            self.ended("M1", TURNS[0], 1, False, angle)
            for x, y in ((-1.2, 0), (-1.2, 4), (-1.2, 9)):
                self.at(x, y)
            corner = [START, P(-2300, 0)]
            self.assertEqual(self.points(), [*corner, P(-2300, 9000)])
            press(int(qt.Key_Slash))
            self.at(-1.2, 9)
            self.assertNotEqual(self.points()[1], corner[1])
            press(int(qt.Key_Slash))
            for y in (4, 9):
                self.at(-1.2, y)
            self.assertEqual(self.points(), [*corner, P(-2300, 9000)])
            self.at(-1.2, 9, True)
            self.at(6, 9)
            self.assertEqual(self.points(), [*corner, P(-2300, 9000), P(6000, 9000)])
            self.assertFalse(self.red())
            self.finish()
            self.doCleanups()

    def test_past_the_far_side(self):
        """Behind the metal the wire stays beside it, on the side where it was."""
        for angle in ("ortho", "any"):
            for y in (-4, 1):
                self.ended("M1", TURNS[0], 1, False, angle)
                for at in ((-1.2, 0), (-1.2, y)):
                    self.at(*at)
                for i in range(100):
                    self.at(-1.2 + .1 * i, y)
                    self.assertEqual(self.points(), [START, P(-2300, 0), P(-2300, y * 1000)], i)
                self.doCleanups()
            # The same for a wire that passes below a corner.
            self.begin("M1", [B(0, 300, 5000, 14000)], angle=angle)
            seen = []
            for i in range(140):
                self.at(-4 + .1 * i, .1)
                end = self.points()[-1]
                self.assertFalse(self.red())
                if end.y:
                    self.assertEqual(end.y, 300 - 1400 - 900)
                    self.assertLess(abs(end.x + 4000 - 100 * i), 600)
                seen += [bool(end.y)] if seen[-1:] != [bool(end.y)] else []
            self.assertEqual(seen, [False, True])
            self.doCleanups()

    def test_only_a_way_that_is_possible(self):
        """Below this corner a wire would come too close to its own pad. The border is better than no wire."""
        self.begin("M1", [B(0, -300, 5000, 6000)], angle="ortho")
        for y in (0, .1, -.1):
            for x in range(-1400, 9000, 200):
                self.at(x / 1000, y)
                self.assertEqual(self.points(), [START, P(-1400, 0)], (x, y))
                self.assertFalse(self.red())

    def test_two_walls(self):
        """The second part goes to the next wall in the same way. The corner between them follows the first one."""
        self.begin("M1", [B(0, -14000, 6000, 14000), B(-6000, 8000, -100, 14000)])
        self.at(1, 0)
        self.at(1, 7)
        self.assertEqual(self.points(), [START, P(-2300, 0), P(-2300, 6600)], panel.status.text)
        self.assertEqual(marks(), "1.4 1.4")
        self.assertFalse(self.red())

    def test_redo_via_from_elsewhere(self):
        """Redo places the via where the click did, although the wire was planned from another pointer by then."""
        self.wall("M1", "diagonal")
        vias = lambda: [str(i.trans) for i in self.top.each_inst()]

        def rest(x=-6.05, y=4.1):
            self.at(-17, -15)
            self.at(x, y)

        for via, x, y in ((True, 1, 6.056964152362868), (False, 1, 2.5185450665920825),
                          (False, -4.6426336638388666, -8.225636649974), (True, 1, 0)):
            rest()
            if via:
                press("V")
            rest(x, y)
            self.at(x, y, True)
            self.assertFalse(self.ed.guard.vetoed, panel.status.text)
        placed, layer = vias(), hooks.layer
        self.assertEqual((len(placed), layer), (2, "M1"))
        for _ in range(2):
            rest()
            press(BACK)
            self.assertEqual(len(vias()), 1)
            rest()
            press("Z", CONTROL | SHIFT)
            self.assertEqual((vias(), hooks.layer), (placed, layer), panel.status.text)

    def test_via(self):
        """The pad of a via needs more room than the end of the wire. It stays on the wire."""
        border = self.wall("M1")
        self.at(1, 0)
        press("V")
        self.at(1, 0)
        self.at(1, 0, True)
        self.assertEqual(hooks.layer, "M2", panel.status.text)
        inst, = self.top.each_inst()
        self.assertEqual((inst.trans.disp.y, inst.bbox(self.top.layout().find_layer(*editor.LAYERS["M1"])).right), (0, border))


if __name__ == "__main__":
    names = [n for n in vars(Turn) if n.startswith("test_")]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, Turn)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Path turn failed")
