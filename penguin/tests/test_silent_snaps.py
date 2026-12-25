# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""Nothing rests away from the pointer without a mark that says why (#445).

Every tool that draws or edits is led past a neighbor on every layer. Wherever the result is not at the grid point
under the pointer, a mark has to tell about that axis. Synthetic Qt events, offscreen.

Without a mark on purpose:

- The grid. A mark at every grid point would say nothing.
- An edge or a wire that is level, plumb or at 45° from the last click. docs/spec.md: 直前の点には出さない.
- A wire that waits for its bend. A step shorter than the wire is wide is no legal metal, so the wire ends on its
  line until the pointer is far enough beside it. Nothing holds it there. At a border it needs its dimension as well.

Move, Instance and copies of whole devices: agree() in test_device_place asks the same.
"""
from collections import defaultdict
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shards
import test_path_keepout as base
import test_paste_scenes as pastes
from test_path_keepout import B, P, editor, gui, hooks, panel, qt, window
from test_snap_scenes import shown, told
from penguin import landmarks, snap_marks, stock_via
from penguin.snap_pick import LEAVE

NETS = "M1", "M2", "GC"
LAYERS = (*NETS, "V1", "CO", "AN", "AP", "WN", "GR", "AR", "AC", "PO")
# The neighbor, the width of a wire, and what an edit holds.
PEER = {"CO": B(0, 0, 1000, 1000), "V1": B(0, 0, 1400, 1400), "WN": B(0, -8000, 12000, 10000), "PO": B(0, -8000, 12000, 10000)}
WIDTH = dict(base.WIDTH, GC=1000, V1=1400, CO=1000, AN=1400, AP=1400, WN=8000, GR=1000, AR=2800, AC=28500, PO=10000)
HELD = {"CO": (1000, 1000), "V1": (1400, 1400), "WN": (8000, 8000), "PO": (10000, 10000), "GC": (1000, 5000)}
STEP = float(os.environ.get("PENGUIN_SCAN_STEP", ".41"))  # Micron from one motion to the next, 6 pixels
RELATED = NETS + ("V1", "CO")
PAIRS = [(a, b) for a in LAYERS for b in LAYERS]
GRID = .05
STARTS = (-14, -3), (-14, 3), (-10, 14), (-9, -3)  # Of a drawing. Each way of the pointer has one, by turns.
EVERY = bool(os.environ.get("PENGUIN_SCAN_EVERY"))  # Each way from each start, for a look by hand. It takes ten times as long.


def names():
    return [type(m).__name__ + (":" + m.value if isinstance(m, snap_marks.Gap) else "") for m in shown()]


@mock.patch.dict(base.WIDTH, WIDTH)
class SilentSnaps(base.PathKeepout):
    command, carry = gui.StockGui.command, pastes.PasteScenes.carry

    def scene(self, layer, *shapes):
        """(layer, box, net) of the neighbor and of what an edit holds. New shapes go to ``layer``."""
        self.start(layer, [])
        self.view.set_config("edit-grid", str(GRID))
        self.top.clear()
        for name, box, net in shapes:
            shape = self.top.shapes(self.top.layout().layer(*editor.LAYERS[name])).insert(box)
            if name in NETS:
                shape.set_property(editor.NET, editor.PREFIX + net)
        self.ed.refresh()
        self.view.add_missing_layers()
        self.view.max_hier()
        node = self.view.begin_layers()
        while node.current().layer_index() != self.index:
            node.next()
        self.view.current_layer = node
        gui.settle()
        panel.tick()  # The dock takes over the new layout, and clears the marks. Later that happens at any motion.
        self.px = landmarks.pixel_size(self.ed)

    def pointer(self, x, y):
        """Where the mouse really is: on a pixel."""
        view = self.view.viewport_trans()
        pixel, scale = view * pya.DPoint(x, y), self.view.viewport_width() / self.canvas.width
        return view.inverted() * pya.DPoint(*(round(v / scale) * scale for v in (pixel.x, pixel.y)))

    @staticmethod
    def past(layer, other, peer, near):
        """Ways of the pointer into the neighbor: two from the left at different heights, from above, and to the corner.

        Where a layer has no rules with the other one or few, half of them by turns.
        """
        x, middle, top = peer.left / 1000, peer.center().y / 1000 + .33, peer.top / 1000
        close, turn = EVERY or layer in RELATED and other in RELATED, LAYERS.index(layer) + LAYERS.index(other)
        step = STEP if close else 2 * STEP
        way = [i * step for i in range(int((near + 1.5) / step))]
        ways = ([(x - near + d, middle) for d in way], [(x - near + d, top + .5) for d in way],
                [(x + 1.3, top + near - 1 - d) for d in way], [(x - .7 * near + .7 * d, top + .8 * near - .7 * d) for d in way])
        return [way for k, way in enumerate(ways) if close or (k + turn) % 2]

    def check(self, found, what, at, place, spots):
        """``at`` is the pointer and ``place`` what follows it, in micron."""
        for axis, off in enumerate((place.x - at.x, place.y - at.y)):
            if abs(off) > .51 * GRID + .001 and not told(axis, spots):
                found[what].append(("xy"[axis], str(at), str(place), names(), panel.status.text[-90:]))

    def verdict(self, found, count):
        self.assertGreater(count, 0)
        for what, rows in sorted(found.items()):
            with self.subTest(what):
                self.fail(f"{len(rows)} of {count} without a mark, such as {rows[0]}")

    @staticmethod
    def drawn(tool, path, polygon, start, at):
        """(the last corner, the point that follows the pointer) of the shape in work."""
        if tool == "box":
            box = polygon.bbox()
            return start, P(max((box.left, box.right), key=lambda x: abs(x - start.x)),
                            max((box.bottom, box.top), key=lambda y: abs(y - start.y)))
        if path:
            points = [*path.each_point()]
            return next((p for p in reversed(points) if p != points[-1]), start), points[-1]
        return start, min((p for p in polygon.each_point_hull() if p != start), key=lambda p: p.sq_distance(at))

    def free(self, layer, tool, start, end, at, polygon, peer):
        """How far the pointer is off the end, without what has no mark on purpose."""
        d, off = (end - start).to_dtype(.001), at - end.to_dtype(.001)
        if tool == "polygon" and any(not f.later and f.kind == "space" for f in hooks.faults):
            return pya.DVector()
        if end == start or d.x and d.y and abs(d.x) != abs(d.y):
            return off
        if d.x and d.y and (told(0, [end.to_dtype(.001)]) or told(1, [end.to_dtype(.001)])):
            return pya.DVector()  # What holds it on one axis decides on the other as well.
        if tool == "path" and layer in NETS:
            # It waits for its bend, unless it is at a border. The place for the bend can be one at a border too.
            process, width, steps = self.ed.base.process, WIDTH[layer], round(1000 * GRID)
            cover = next((c for c in process.covers(layer) if c.mask == peer[0]), None)
            gap = max(cover.space, (cover.by or 0) - width) if cover else dict(process.spacings(layer)).get(peer[0])
            held = gap is not None and pya.Region(polygon).separation_check(pya.Region(peer[1]), gap + steps).count()
            box = peer[1].to_dtype(.001)
            if cover and cover.apart and cover.space:  # A wire cannot lead around a corner of it, see path_keepout._shadow.
                near = pya.DPoint(self.first.x / 1000, self.first.y / 1000)
                box = pya.DBox(*(low if a <= low else -99 for a, low in ((near.x, box.left), (near.y, box.bottom))),
                               *(high if a >= high else 99 for a, high in ((near.x, box.right), (near.y, box.top))))
            deep = min(at.x - box.left, box.right - at.x, at.y - box.bottom, box.top - at.y) if box.contains(at) else 0
            if not held and max(abs(off.x), abs(off.y)) <= (width if gap is None else 2 * width + gap) / 1000 + GRID + deep:
                return pya.DVector()
            across, ahead = (off.x, off.y) if not d.x else (off.y, off.x)
            if not (d.x and d.y) and abs(across) < width / 1000 and abs(abs(across) - ahead * (1 if d.x + d.y > 0 else -1)) < 1.5 * GRID:
                return pya.DVector()  # The part at 45° to the pointer would begin here.
        along = d * (off.sprod(d) / d.sq_length())
        if d.x and d.y and along.length() <= 1.5 * GRID:
            along = pya.DVector()  # The grid, on both axes at once.
        beside = max(LEAVE * self.px, WIDTH[layer] / 1000 if tool == "path" else 0)  # No room for a bend
        return along if (off - along).length() <= beside else off

    def drawing(self, tool, pairs):
        """The first clicks are far away."""
        last = []

        def follow(shape, real=type(hooks)._follow_area):
            # Its parts at 45° may be drawn as a polygon.
            path = hooks.steer.result.path if hooks.steer.drawing() and hooks.steer.result else shape.path
            last[:] = [path and path.dup(), shape.polygon.dup()]
            real(hooks, shape)

        with mock.patch.object(hooks, "_follow_area", follow):
            for layer, other in shards.part(pairs):
                found, count, peer = defaultdict(list), 0, PEER.get(other, B(0, -6000, 6000, 8000))
                self.scene(layer, (other, peer, "B"))
                ways, turn = self.past(layer, other, peer, 7), LAYERS.index(layer) + LAYERS.index(other)
                for (x, y), way in [(start, way) for start in STARTS for way in ways] if EVERY else [
                        (STARTS[(k + turn) % len(STARTS)], way) for k, way in enumerate(ways)]:
                    clicks = [(x, y), (x + 5, y)] if tool == "polygon" else [(x, y)]
                    self.mode(tool)
                    last.clear()
                    for click in clicks:
                        self.mouse(*click)
                    for x, y in way:
                        self.mouse(x, y, click=False)
                        at, count = self.pointer(x, y), count + 1
                        if not last:
                            continue
                        start = self.first = P(*(round(1000 * v) for v in clicks[-1]))
                        start, end = self.drawn(tool, *last, start, at.to_itype(.001))
                        place = end.to_dtype(.001)
                        if tool != "box":
                            at = place + self.free(layer, tool, start, end, at, last[1], (other, peer))
                        self.check(found, (tool, layer, other), at, place, [place])
                    self.view.cancel()
                self.doCleanups()
                self.verdict(found, count)

    @shards.split
    def test_path(self):
        self.drawing("path", PAIRS)

    @shards.split
    def test_box(self):
        self.drawing("box", PAIRS)

    @shards.split
    def test_polygon(self):
        self.drawing("polygon", PAIRS)

    @shards.split
    def test_vias(self):
        """V at the end of a wire. The via stays on the wire, at the last place where all of it is legal."""
        placed = []

        def spy(hooks, kind, path, grid, real=stock_via.constrain):
            shift, points = real(hooks, kind, path, grid), [*path.each_point()]
            placed[:] = points[-2], points[-1] + shift, path.polygon(), points[-1]
            return shift

        with mock.patch.object(stock_via, "constrain", spy):
            for layer, other in shards.part([(a, b) for a in ("M1", "M2") for b in LAYERS]):
                found, count, peer = defaultdict(list), 0, PEER.get(other, B(0, -6000, 6000, 8000))
                self.scene(layer, (other, peer, "B"))
                beside, _, above, _ = self.past(layer, layer, peer, 5)
                for way, start in ((beside, (-14, beside[0][1])), (above, (above[0][0], peer.top / 1000 + 7))):
                    self.mode("path")
                    self.mouse(*start)
                    self.mouse(*way[0], click=False)
                    window.menu().action("@secrets.via").trigger()
                    gui.settle()
                    for x, y in way:
                        placed.clear()
                        self.mouse(x, y, click=False)
                        self.assertTrue(placed, panel.status.text)
                        at, count, place = self.pointer(x, y), count + 1, placed[1].to_dtype(.001)
                        at = place + self.free(layer, "via", *placed[:2], at, placed[2], (other, peer))
                        self.check(found, (layer, other), at, place, [place])
                    self.view.cancel()
                self.doCleanups()
                self.verdict(found, count)

    @shards.split
    def test_edits(self):
        """Move, Partial of the right side, and Paste. They hold their center or side by the pointer."""
        for layer, other in shards.part(PAIRS):
            found, count, peer = defaultdict(list), 0, PEER.get(other, B(0, -6000, 6000, 8000))
            width, height = HELD.get(layer, (3000, 3000))
            own = B(-19000, -5000, width - 19000, height - 5000)
            self.scene(layer, (layer, own, "A"), (other, peer, "B"))
            middle, side = own.center().to_dtype(.001), pya.DPoint(own.right / 1000, own.center().y / 1000)
            ways = self.past(layer, other, peer, 5.5)
            for tool, grip, ways in (("move", middle, ways), ("partial", side, ways[:1]), ("paste", middle, ways)):
                for way in ways:
                    if tool == "paste":
                        self.carry(True, (grip.x, grip.y))
                    else:
                        self.mode("select")
                        if tool == "move":
                            self.mouse(grip.x, grip.y)
                        self.mode(tool)
                        self.mouse(grip.x, grip.y)
                    first = self.pointer(grip.x, grip.y)
                    for x, y in way:
                        # The right side meets the neighbor first.
                        x, y = (x - width / 2000, y) if tool != "partial" else (x, grip.y)
                        self.mouse(x, y, click=False)
                        at, count = self.pointer(x, y), count + 1
                        box = pastes.ghosts[0] if tool == "paste" else next(iter(hooks.move.final[2].values())).bbox()
                        now = box.to_dtype(.001)
                        place = grip + pya.DVector(now.right - own.right / 1000, now.top - own.top / 1000)
                        spots = [now.center(), now.p1, now.p2, pya.DPoint(now.left, now.top), pya.DPoint(now.right, now.bottom)]
                        # The hand holds it at a pixel, so the grid can be one step away.
                        want = [w if abs(w - p) > 1.1 * GRID else p
                                for w, p in zip((grip.x + at.x - first.x, grip.y + at.y - first.y), (place.x, place.y))]
                        self.check(found, (tool, layer, other), pya.DPoint(*want), place, spots)
                    self.view.cancel()
                    self.key(qt.Key_Escape)
            self.doCleanups()
            self.verdict(found, count)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(("test_path", "test_box", "test_polygon", "test_vias", "test_edits"), SilentSnaps)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Silent snaps failed")
