# SPDX-License-Identifier: GPL-3.0-or-later
"""Move routed devices with canvas events. Their wires follow and sign off."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

import pya
from penguin import editor, keep_connected, landmarks, placement, schematic, ui, verify, wire_follow

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "xschem"), str(package / "tests")]
import channels
import examples
import test_move_guides as guides
import test_stock_gui
from test_stock_gui import StockGui, settle, window, qt, app, B, P, R

T, IC = pya.Trans, pya.ICplxTrans
dock = ui.panel


def groups(ed):
    names = schematic.terminal_map(ed.project)
    found = {}
    for a in ed.base.anchors:
        if a.label in names:
            found.setdefault(ed.base._cluster(a.layer, a.point), set()).add(a.label)
    return {frozenset(g) for g in found.values()}


class KeepConnected(unittest.TestCase):
    mouse, mode, key, command = StockGui.mouse, StockGui.mode, StockGui.key, StockGui.command

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = temp.name
        if os.environ.get("PENGUIN_RESULTS"):
            test_stock_gui.results = Path(tempfile.mkdtemp(prefix="keep-", dir=os.environ["PENGUIN_RESULTS"]))
        cls.files = examples.make(temp.name)
        StockGui.setUpClass()

    def fixture(self, case="nand", route=True):
        dock.keep_devices = True  # No control in the dock any more.
        self.addCleanup(setattr, dock, "keep_devices", False)
        self.ed = dock.generate(self.files[case])
        self.view = self.ed.view
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        for key, value in (("edit-grid", "0.5"), ("edit-snap-to-objects", "false"),
                           ("edit-move-angle-mode", "any")):
            self.view.set_config(key, value)
        dock.mode.currentText = "Enforce"
        dock.protected.checked = dock.keep.checked = True
        if route:
            dock.call(channels.place_and_route, dock)
            self.assertFalse(self.ed.issues, dock.status.text)
        self.show_all()

    def show_all(self):
        box = self.ed.top.bbox().to_dtype(self.ed.dbu).enlarged(15, 15)
        self.view.zoom_box(box)
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        dock.tick()

    def unit(self, name):
        return next(inst for _, label, inst in placement.entries(self.ed.top, self.ed.project) if label == name)

    def region(self, layer="M1"):
        return R(self.ed.top.shapes(self.ed.top.layout().find_layer(*editor.LAYERS[layer]))).merged()

    def grab(self, *names, shapes=()):
        self.mode("move")
        paths = []
        for name in names:
            path = pya.ObjectInstPath()
            path.cv_index = self.view.active_cellview_index
            path.top = self.ed.top.cell_index()
            path.append_path(pya.InstElement(self.unit(name)))
            paths.append(path)
        for shape in shapes:
            path = pya.ObjectInstPath()
            path.cv_index = self.view.active_cellview_index
            path.top = self.ed.top.cell_index()
            path.layer = shape.shapes().layer if hasattr(shape.shapes(), "layer") else self.m1
            path.shape = shape
            paths.append(path)
        self.view.object_selection = paths
        self.start = self.unit(names[0]).bbox().center().to_dtype(self.ed.dbu)
        self.mouse(self.start.x, self.start.y, click=False)
        self.command("cm_sel_move_interactive")

    def drag(self, dx, dy, click=True):
        self.mouse(self.start.x + dx, self.start.y + dy, click=click)
        settle()

    def landed(self, name, old, dx, dy):
        """The origin snaps to the edit grid, so allow for one step, or to a border up to 10 pixels away."""
        d = self.unit(name).trans.disp - old.disp - pya.Vector(round(dx * 1000), round(dy * 1000))
        self.assertLessEqual(max(abs(d.x), abs(d.y)), max(500, 12000 * landmarks.pixel_size(self.ed)),
                             f"{old} to {self.unit(name).trans} · {dock.status.text}")

    def signoff(self):
        report = verify.run(self.ed.top, self.ed.project, self.folder)
        self.assertEqual(report["drc_count"], 0, report["directory"])
        self.assertTrue(report["lvs_match"], report["directory"])

    def test_nand_moves_in_every_direction(self):
        self.fixture()
        before = groups(self.ed)
        for name, dx, dy in (("M1", 1, 0), ("M2", 0, -5), ("M3", 2, -4), ("M7", -3, 0)):
            with self.subTest(name=name):
                state, old = verify.revision(self.ed.top), self.unit(name).trans
                self.grab(name)
                self.drag(dx, dy, click=False)
                self.assertTrue(dock.stock_preview.follow_marks, dock.status.text)
                self.drag(dx, dy)
                dock.tick()
                self.landed(name, old, dx, dy)
                self.assertEqual(groups(self.ed), before)
                self.assertFalse(self.ed.issues)
                self.assertFalse(self.ed.base.flightlines())
                moved = verify.revision(self.ed.top)
                self.command("cm_undo")
                self.assertEqual(verify.revision(self.ed.top), state)
                self.command("cm_redo")
                self.assertEqual(verify.revision(self.ed.top), moved)
                dock.tick()
        self.signoff()


    def test_pair_carries_its_own_wire(self):
        self.fixture()
        # A wire that only joins the two devices, drawn by hand without a tag.
        points = {a.label: a.point for a in self.ed.base.anchors}
        with self.ed.change("inner wire"):
            index = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])
            m1 = self.ed.top.shapes(index)
            net = [s for s in m1.each() if editor.tag(s, editor.NET) == "#net1"]
            for layer in ("M1", "V1", "M2"):
                shapes = self.ed.top.shapes(self.ed.top.layout().find_layer(*editor.LAYERS[layer]))
                region = self.ed.base.region("#net1", "M1") + self.ed.base.region("#net1", "M2")
                for s in list(shapes.each()):
                    if (editor.tag(s, editor.NET) == "#net1" or layer == "V1"
                            and not (R(s.polygon) & self.ed.base.region("#net1", "M2")).is_empty()):
                        s.delete()
            a, b = points["M2.S"], points["M3.D"]
            y = -4000
            m1.insert(pya.Path([a, P(a.x, y), P(b.x, y), b], 1800))
        dock.tick()
        self.assertFalse(self.ed.issues, [i.message for i in self.ed.issues])
        before = groups(self.ed)
        path, = [s.path.dup() for s in m1.each() if s.is_path()]
        old = self.unit("M2").trans, self.unit("M3").trans
        self.grab("M2", "M3")
        self.drag(0, -5)
        dock.tick()
        self.landed("M2", old[0], 0, -5)
        shift = self.unit("M2").trans.disp - old[0].disp
        self.assertEqual(self.unit("M3").trans.disp - old[1].disp, shift)
        after, = [s.path.dup() for s in m1.each() if s.is_path()]
        self.assertEqual(after, path.moved(shift))
        self.assertEqual(groups(self.ed), before)
        self.signoff()

    def test_refusal_names_the_wire_and_the_move_goes_on(self):
        self.fixture()
        state, old, before = verify.revision(self.ed.top), self.unit("M3").trans, groups(self.ed)
        self.grab("M3")
        # Onto M2 and across the wires of other nets.
        self.drag(-28, 8)
        self.assertEqual(verify.revision(self.ed.top), state)
        self.assertIn("M1", dock.status.text)
        self.assertRegex(dock.status.text, "Rejected|配線|Short")
        self.drag(2, -4, click=False)
        self.drag(2, -4)
        dock.tick()
        self.landed("M3", old, 2, -4)
        self.assertEqual(groups(self.ed), before)

    def test_neighbour_spacing_blocks_only_the_wire(self):
        self.fixture("inv", route=False)
        with self.ed.change("wires"):
            points = {a.label: a.point for a in self.ed.base.anchors}
            net = next(a.net for a in self.ed.base.anchors if a.label == "M2.D")
            end = points["M2.D"]
            self.wire = B(end.x - 900, end.y - 900, end.x + 25900, end.y + 900)
            editor.put(self.ed.top, net, {"M1": R(self.wire)})
            # Another net runs above the wire. The device itself stays clear.
            other = next(a.net for a in self.ed.base.anchors if a.label == "M2.S")
            editor.put(self.ed.top, other, {"M1": R(B(end.x + 12000, end.y + 4900, end.x + 40000, end.y + 6700))})
        dock.tick()
        self.show_all()
        state, old = verify.revision(self.ed.top), self.unit("M2").trans
        self.grab("M2")
        self.drag(0, 3.5, click=False)
        self.drag(0, 3.5)
        dock.tick()
        # One more bend in front of the other wire is legal, so it may pass.
        self.landed("M2", old, 0, 3.5)
        self.assertEqual(self.ed.base.probe("M1", P(self.wire.right - 500, self.wire.center().y)), {net})
        cluster = self.ed.base._cluster("M1", P(self.wire.right - 500, self.wire.center().y))
        pin = next(a for a in self.ed.base.anchors if a.label == "M2.D")
        self.assertEqual(self.ed.base._cluster("M1", pin.point), cluster)
        self.assertFalse([i for i in self.ed.issues if i.rule != "OPEN"])

    def test_unrelated_shape_moves_along(self):
        """Issue #288: a selected well far away has corners elsewhere on the edit grid. The device still moves with it."""
        self.fixture()
        before = groups(self.ed)
        self.m1 = self.ed.top.layout().find_layer(*editor.LAYERS["WN"])
        shapes = self.ed.top.shapes(self.m1)
        m1 = self.unit("M1").bbox()
        box = B(m1.left, m1.top + 17000, m1.left + 15000, m1.top + 29000)
        with self.ed.change("well"):
            shapes.insert(box)
        dock.tick()
        self.show_all()

        def well():
            return next(s for s in shapes.each() if s.bbox().width() == 15000 and s.bbox().height() == 12000)

        def shifts():
            return self.unit("M1").trans.disp - old.disp, well().bbox().p1 - box.p1

        state, old = verify.revision(self.ed.top), self.unit("M1").trans
        for both in (False, True):
            with self.subTest(both=both):
                self.grab("M1", shapes=[well()] if both else [])
                # Too far to the left, the wires of B and VDD would meet.
                self.drag(-1.5, 0)
                self.assertIn("M1.S1 space", dock.status.text)
                self.assertEqual(verify.revision(self.ed.top), state)
                self.drag(1.05, 0, click=False)
                self.assertTrue(dock.stock_preview.follow_marks, dock.status.text)
                self.drag(1.05, 0)
                dock.tick()
                self.landed("M1", old, 1.05, 0)
                device, other = shifts()
                self.assertEqual(other, device if both else pya.Vector())
                self.assertEqual(groups(self.ed), before)
                self.assertFalse(self.ed.issues)
                self.signoff()
                moved = verify.revision(self.ed.top)
                self.command("cm_undo")
                self.assertEqual(verify.revision(self.ed.top), state)
                self.command("cm_redo")
                self.assertEqual(verify.revision(self.ed.top), moved)
                self.command("cm_undo")
                dock.tick()

    def test_selection_turns_as_one(self):
        """A box and a path, each off the edit grid by another amount, also right after a turn."""
        self.fixture(route=False)
        self.m1 = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])
        shapes, corner = self.ed.top.shapes(self.m1), self.ed.top.bbox().p2
        x, y = corner.x + 20000, corner.y + 20000
        with self.ed.change("metal"):
            shapes.insert(B(x + 150, y + 100, x + 4150, y + 3100))
            shapes.insert(pya.Path([P(x + 10200, y + 1450), P(x + 18200, y + 1450)], 2000))
        dock.tick()
        self.show_all()

        def metal():
            return [s for s in shapes.each() if s.bbox().left > corner.x and s.bbox().bottom > corner.y]

        def drawn():
            return R([s.polygon for s in metal()])

        before = drawn()
        for mode, turn in (("While drawing", False), ("While drawing", True), ("Enforce", False), ("Enforce", True)):
            with self.subTest(mode=mode, turn=turn):
                dock.mode.currentText = mode
                self.mode("move")
                paths = []
                for shape in metal():
                    path = pya.ObjectInstPath()
                    path.cv_index, path.top = self.view.active_cellview_index, self.ed.top.cell_index()
                    path.layer, path.shape = self.m1, shape
                    paths.append(path)
                self.view.object_selection = paths
                self.start = pya.DPoint((x + 2000) / 1000, (y + 2000) / 1000)
                self.mouse(self.start.x, self.start.y, click=False)
                self.command("cm_sel_move_interactive")
                self.drag(3, 4, click=False)
                if turn:
                    # Both clicks come without another motion.
                    pixel = self.view.viewport_trans() * pya.DPoint(self.start.x + 3, self.start.y + 4)
                    scale = self.view.viewport_width() / self.canvas.width
                    pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
                    for button in (qt.RightButton, qt.LeftButton):
                        for event, held in ((pya.QEvent.MouseButtonPress, button), (pya.QEvent.MouseButtonRelease, qt.NoButton)):
                            app.sendEvent(self.canvas, pya.QMouseEvent(event, pos, button, held, qt.NoModifier))
                            settle()
                else:
                    self.drag(3, 4)
                dock.tick()
                after = drawn()
                turned = before.transformed(T(1, False, 0, 0)) if turn else before
                self.assertNotEqual(str(after.bbox()), str(before.bbox()), dock.status.text)
                self.assertTrue((turned.moved(after.bbox().p1 - turned.bbox().p1) ^ after).is_empty())
                self.command("cm_undo")
                self.assertTrue((drawn() ^ before).is_empty())

    def test_off_leaves_the_wires(self):
        self.fixture()
        dock.mode.currentText = "Post Edit"  # An open gate is a DRC error.
        m1, old = self.region(), self.unit("M3").trans
        self.grab("M3")
        self.drag(0, -20, click=False)
        self.assertTrue(dock.stock_preview.follow_marks)
        self.key(ord("K"))
        self.assertFalse(dock.keep.checked)
        self.assertFalse(dock.stock_preview.follow_marks)
        self.drag(0, -20)
        dock.tick()
        self.landed("M3", old, 0, -20)
        self.assertTrue((self.region() ^ m1).is_empty())
        self.assertTrue(self.ed.base.flightlines())
        self.assertTrue(dock.keep.checked)  # K counts for one gesture.
        self.key(ord("K"))  # Only during a Move
        self.assertTrue(dock.keep.checked)
        dock.mode.currentText = "Enforce"

    def turned(self, *flips):
        self.fixture()
        before, state = groups(self.ed), verify.revision(self.ed.top)
        self.grab("M3")
        self.drag(0, -40, click=False)
        for mods in flips:
            pos = pya.QPointF(self.canvas.width / 2, self.canvas.height / 2)
            for event, held in ((pya.QEvent.MouseButtonPress, qt.RightButton),
                                (pya.QEvent.MouseButtonRelease, qt.NoButton)):
                app.sendEvent(self.canvas, pya.QMouseEvent(event, pos, qt.RightButton, held, mods))
                settle()
        self.drag(0, -40)
        dock.tick()
        if verify.revision(self.ed.top) != state:
            self.assertEqual(groups(self.ed), before)
            self.assertFalse([i for i in self.ed.issues if i.rule == "OPEN"])
            return True
        self.assertTrue(dock.status.text)
        return False

    def test_mirror(self):
        self.turned(qt.ShiftModifier)

    def test_rotate(self):
        self.turned(qt.NoModifier)

    def test_every_position_is_connected_or_refused(self):
        """Replay many positions. No accepted one may lose a terminal."""
        self.fixture()
        ed, accepted = self.ed, 0
        for name in ("M1", "M3"):
            uid = str(self.unit(name).property(schematic._ID))
            rig = wire_follow.Rig(ed, {uid}, set())
            for turn in (0, 2, 4, 6):
                for dx, dy in ((0, 0), (500, -8000), (-1500, -3000), (6000, -12000), (-4000, 1500)):
                    unit = self.unit(name)
                    center = unit.bbox().center() - P()
                    trans = IC(T(center + pya.Vector(dx, dy)) * T(turn % 4, turn >= 4, 0, 0) * T(-center))
                    if trans == IC():
                        continue
                    proposal = keep_connected.Proposal(ed, rig, trans, {uid})
                    layout = editor._trial_layout(ed.top)
                    top = layout.cell(ed.top.cell_index())
                    schematic._instances(top, ed.project)[uid].transform(trans)
                    proposal.install(top)
                    current = proposal.mark(editor.snapshot(top, ed.project))
                    faults = current.violations_since(ed.base, allow_device_moves=True)
                    cut = proposal.fault(ed.base, current, ed.project)
                    if faults or cut:
                        continue
                    accepted += 1
                    names = schematic.terminal_map(ed.project)
                    self.assertFalse(current.flightlines())
                    self.assertFalse(current.report(True))
        self.assertGreater(accepted, 5)

    def test_parent_wire_is_never_cut(self):
        self.fixture("hierarchy")
        root = self.ed
        block = next(iter(schematic._instances(root.top, root.project).values()))
        dock.scope.currentText = block.cell.name
        dock.buttons["Edit cell"].click()
        child = dock.ed
        self.assertIs(child.parent, root)
        self.ed, self.view = child, child.view
        self.show_all()
        names = [label for _, label, _ in placement.entries(child.top, child.project)]
        before = groups(root)
        accepted = 0
        for name in names:
            for dx, dy in ((0, -3), (2, 0), (0, 4)):
                state = verify.revision(root.top)
                self.grab(name)
                self.drag(dx, dy)
                dock.tick()
                child.refresh()
                root.refresh()
                self.assertEqual(groups(root), before)
                accepted += verify.revision(root.top) != state
                self.view.cancel()
        print("Shared cell moves accepted", accepted, flush=True)

    def test_other_net_between_wire_and_device(self):
        self.fixture("inv", route=False)
        ed = self.ed
        points = {a.label: a.point for a in ed.base.anchors}
        nets = {a.label: a.net for a in ed.base.anchors}
        end, body = points["M2.D"], self.unit("M2").bbox()
        with ed.change("wires"):
            editor.put(ed.top, nets["M2.D"], {"M1": R(B(end.x - 900, end.y - 900, end.x + 40900, end.y + 900))})
            y = body.bottom - 12000
            editor.put(ed.top, nets["M2.S"], {"M1": R(B(body.left - 30000, y, body.right + 60000, y + 1800))})
        dock.tick()
        self.show_all()
        state = verify.revision(ed.top)
        self.grab("M2")
        self.drag(0, -40)
        self.assertEqual(verify.revision(ed.top), state)
        self.assertRegex(dock.status.text, nets["M2.D"] + " の M1 配線が通れません|M1 wire of " + nets["M2.D"] + " cannot follow")
        self.key(qt.Key_Escape)
        self.assertEqual(verify.revision(ed.top), state)

    def partly_routed(self):
        """Take the M2 trunks out. The M1 stubs then need flight lines."""
        self.fixture()
        dock.mode.currentText = "Post Edit"
        layout = self.ed.top.layout()
        with self.ed.change("open the trunks"):
            for layer in ("M2", "V1"):
                shapes = self.ed.top.shapes(layout.find_layer(*editor.LAYERS[layer]))
                for s in list(shapes.each()):
                    if s.property(schematic._ID) is None and not s.is_text():
                        s.delete()
        dock.tick()
        self.ed.refresh()
        self.assertTrue(self.ed.base.flightlines())

    def test_flight_lines_match_the_moved_wires(self):
        """The lines during the Move use the stretched wires, as after the drop."""
        self.partly_routed()
        ed, compared = self.ed, 0
        for names in (["M1"], ["M3"], ["M2", "M3"]):
            uids = {str(self.unit(n).property(schematic._ID)) for n in names}
            rig = wire_follow.Rig(ed, uids, set())
            self.assertTrue(rig.attached())
            carried = guides.carry(ed, uids, rig=rig)
            for pose in (T(0, 0), T(1000, 0), T(-2000, -4000), T(3000, -9000), T(0, 1500)):
                with self.subTest(names=names, pose=str(pose)):
                    plan = rig.plan(IC(pose))
                    layout = editor._trial_layout(ed.top)
                    top = layout.cell(ed.top.cell_index())
                    units = schematic._instances(top, ed.project)
                    for uid in uids:
                        units[uid].transform(IC(pose))
                    wire_follow.install(top, plan)
                    after = editor.Physical(top, editor.anchors(top, ed.project), ed.base.tech)
                    lines = guides.total((n, a, b) for n, a, b, _ in carried.lines(IC(pose), plan))
                    self.assertEqual(lines, guides.extracted(after, carried.nets))
                    compared += bool(lines)
        self.assertGreater(compared, 10)

    def test_flight_lines_on_the_canvas(self):
        self.partly_routed()
        flight = dock.stock_preview.flight
        self.grab("M3")
        for dx, dy in ((1, -2), (3, -5)):
            self.drag(dx, dy, click=False)
            self.assertTrue(flight.markers, dock.status.text)
            self.assertIn(flight.text, dock.status.text)
        nets = flight.carried.nets
        shown = guides.total((n, a, b) for n, a, b, _ in flight.lines)
        self.drag(3, -5)
        dock.tick()
        self.ed.refresh()
        self.assertEqual(guides.extracted(self.ed.base, nets), shown)

    def test_response(self):
        self.fixture()
        for keep in (False, True):
            dock.keep.checked = keep
            spans = []
            self.grab("M1")
            for i in range(60):
                start = time.perf_counter()
                self.drag(0.5 * (i % 7) - 1, -0.5 * (i % 11), click=False)
                spans.append(time.perf_counter() - start)
            start = time.perf_counter()
            self.drag(0, -4)
            done = time.perf_counter() - start
            dock.tick()
            spans.sort()
            print(f"RESPONSE keep {keep}: hover event p50 {spans[30] * 1000:.0f} p95 {spans[56] * 1000:.0f} ms, "
                  f"commit {done * 1000:.0f} ms", flush=True)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(KeepConnected))
    if not result.wasSuccessful():
        raise RuntimeError("Keep connected failed")
