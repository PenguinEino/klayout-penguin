# SPDX-License-Identifier: GPL-3.0-or-later
"""Flight lines carried by the native Move, compared with a full extraction after the drop."""
# penguin: timed
from collections import Counter
from math import hypot
from pathlib import Path
import statistics
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pya
from penguin import editor, move_guides, probe_targets, ratsnest, schematic, stock_candidate, stock_preview, ui
from penguin.physical import Physical

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
from test_stock_gui import ctrl, settle, window, qt, app, B, R
from test_stock_instance import StockInstance as Base

# These checks read the aids that are off by default.
ui.panel.details.checked = True

T, C = pya.Trans, pya.ICplxTrans
dock = ui.panel


def total(lines):
    """Length by net. Equal distances can give another tree of the same length."""
    result = Counter()
    for net, a, b in lines:
        result[net] += hypot(a[0] - b[0], a[1] - b[1])
    return {net: round(length, 3) for net, length in result.items() if length}


def extracted(state, nets):
    return total((net, (a.x, a.y), (b.x, b.y)) for net, a, b in state.flightlines() if net in nets)


def moves_at(ed, uids, pose):
    units = schematic._instances(ed.top, ed.project)
    return {uid: stock_candidate.InstanceMove(schematic.instance_name(units[uid]), units[uid].cell_index,
                                              units[uid].prop_id, units[uid].cplx_trans, pose) for uid in uids}


def carry(ed, uids, edits=None, rig=None):
    return move_guides.Carried(ed, moves_at(ed, uids, C()), edits or {}, rig)


def dropped(ed, uids, applied):
    """Extract an independent copy of the layout after the same motion."""
    layout = editor._trial_layout(ed.top)
    top = layout.cell(ed.top.cell_index())
    units = schematic._instances(top, ed.project)
    for uid in uids:
        units[uid].transform(applied)
    return Physical(top, editor.anchors(top, ed.project), ed.base.tech)


class MoveGuides(unittest.TestCase):
    setUpClass = classmethod(Base.setUpClass.__func__)
    mouse, mode, key, command = Base.mouse, Base.mode, Base.key, Base.command
    unit, begin, fixture = Base.unit, Base.begin, Base.fixture

    def turn(self, mirror=False):
        """KLayout turns a moving selection with the right button, and mirrors it with Shift."""
        pixel = self.view.viewport_trans() * dock.tracking.pointer
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        mods = qt.ShiftModifier if mirror else qt.NoModifier
        for event, held in ((pya.QEvent.MouseButtonPress, qt.RightButton),
                            (pya.QEvent.MouseButtonRelease, qt.NoButton)):
            app.sendEvent(self.canvas, pya.QMouseEvent(event, pos, qt.RightButton, held, mods))
            settle()

    @property
    def flight(self):
        return stock_preview.hooks.flight

    def metal(self, name, trans):
        """Routing metal of one device under the given placement."""
        inst = self.unit(name)
        cell = inst.cell
        return {k: R(cell.begin_shapes_rec(cell.layout().find_layer(*editor.LAYERS[k]))).transformed(trans)
                for k in self.ed.base.tech.routing}

    @staticmethod
    def on(regions, point):
        spot = R(B(pya.Point(*point), pya.Point(*point)).enlarged(1))
        return any(not region.interacting(spot).is_empty() for region in regions.values())

    def shown(self):
        self.assertEqual(len(self.flight.markers), len(self.flight.lines), dock.status.text)
        return [(net, a, b) for net, a, b, _ in self.flight.lines]

    def resting(self):
        return sorted(str(e) for _, e, m in dock.flights if m.level == ratsnest.REST)

    def gone(self, before):
        self.assertFalse(self.flight.markers)
        self.assertIsNone(self.flight.carried)
        self.assertEqual(self.resting(), before)
        self.assertEqual(sum(isinstance(m, ratsnest.Line) for m in dock.lines), len(before))

    def test_matches_extraction(self):
        poses = [T(0, 0), T(700, 1300), T(1, False, 12000, -9000), T(3, True, 41000, 25000), T(2, False, 80000, 0)]
        for case in ("inv", "nand", "mirror", "differential", "passive", "hierarchy"):
            ed = self.ed = dock.generate(self.files[case])
            self.addCleanup(window.close_current_view)
            uids = list(schematic._instances(ed.top, ed.project))
            for held in [[uid] for uid in uids] + [uids[:2], uids]:
                carried = carry(ed, held)
                for pose in map(C, poses):
                    with self.subTest(case=case, held=held, pose=str(pose)):
                        lines = carried.lines(pose)
                        self.assertEqual(total((n, a, b) for n, a, b, _ in lines),
                                         extracted(dropped(ed, held, pose), carried.nets))

    def test_contacts_and_wires(self):
        """Metal under the pins, including tagged wires, changes the tree like an extraction."""
        self.fixture()
        ed, uid = self.ed, schematic._uid("M2", 0)
        for net, box in (("Y", B(-1500, -1500, 60000, 1500)), ("A", B(-1500, -1500, 1500, 40000))):
            pin = next(a for a in ed.base.anchors if a.net == net and a.label.startswith("M2."))
            editor.put(ed.top, net, {"M1": R(box.moved(pin.point.x + 60000, pin.point.y + 60000))})
        ed.refresh()
        carried = carry(ed, [uid])
        joined = 0
        for pose in (T(0, 0), T(60000, 60000), T(61000, 60000), T(80000, 60000), T(2, False, 230000, 60000)):
            state = dropped(ed, [uid], C(pose))
            expected = extracted(state, carried.nets)
            self.assertEqual(total((n, a, b) for n, a, b, _ in carried.lines(C(pose))), expected, pose)
            joined += expected.get("Y") != extracted(dropped(ed, [uid], C(T(150000, 150000))), {"Y"}).get("Y")
        self.assertTrue(joined)

    def test_one_update_per_pointer_event(self):
        """The grab, active tool and background receive one event. A later event at the same point is new."""
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        self.addCleanup(setattr, dock.snap, "checked", dock.snap.checked)
        dock.snap.checked = False
        settle()
        self.begin(["M2"], (82, 0))
        move = stock_preview.hooks.move
        for x in (130, 130, 131):
            with patch.object(move, "begin_edits", wraps=move.begin_edits) as batches:
                self.mouse(x, 0, click=False)
                self.assertEqual(batches.call_count, 1)
            self.assertTrue(self.shown())
        self.view.cancel()
        self.assertIsNone(stock_preview.hooks.move)

    def test_single_device_snap_trial(self):
        """Assess only the displayed placement. A click must still make its own decision."""
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        self.addCleanup(setattr, dock.snap, "checked", dock.snap.checked)
        dock.snap.checked = True
        settle()
        self.begin(["M2"], (82, 0))
        hooks, uid = stock_preview.hooks, schematic._uid("M2", 0)
        with patch.object(stock_candidate, "assess", wraps=stock_candidate.assess) as trials:
            self.mouse(130, .5, click=False)
            self.assertEqual(trials.call_count, 1)
            applied = trials.call_args.args[1][uid].applied
            self.assertEqual(applied, C(T(48000, 0)))
            self.assertNotEqual(hooks.move.placed[0][0], applied.disp)
            self.assertTrue(self.shown() and hooks.guides)
            self.mouse(130, 1, click=False)  # Same snapped position.
            self.assertEqual(trials.call_count, 1)
            self.assertEqual(hooks.move.instances[uid].applied, applied)
            self.mouse(75, .5, click=False)
            self.assertEqual(trials.call_count, 2)
            self.assertEqual(hooks.faults[0].rule, "INVALID")
            starts = self.witness.starts
            self.mouse(75, .5)
            final, = [call for call in trials.call_args_list if call.kwargs.get("final")]
            self.assertEqual(final.args[1][uid].applied, C(T(-7000, 0)))
            self.assertEqual(self.witness.starts, starts)
            self.assertEqual(self.unit("M2").trans, T(80000, 0))
        self.key(qt.Key_Escape)
        self.begin(["M2"], (82, 0))
        Base.accept(self, (130, .5))  # Commit, Undo and Redo.
        self.assertEqual(self.unit("M2").trans, T(128000, 0))
        self.assertGreater(self.witness.starts, starts)

    def test_drop_checks_all_devices(self):
        """The placement-only shortcut belongs to the trial, never to the click or the live state."""
        self.fixture()
        base = self.ed.base.process
        moves = moves_at(self.ed, [schematic._uid("M2", 0)], C(T(48000, 0)))
        with patch.object(type(base), "preview_move", autospec=True) as preview:
            trial = stock_candidate.assess(self.ed, moves, {}, {}, None)
            preview.assert_called_once()
            self.assertIsNot(preview.call_args.args[0], base)
            preview.reset_mock()
            self.assertEqual(stock_candidate.assess(self.ed, moves, {}, {}, None, final=True), trial)
            preview.assert_not_called()
        self.assertEqual(self.unit("M2").trans, T(80000, 0))

    def test_single_device_release(self):
        """Ctrl releases a snapped device and releasing Ctrl restores it at the stationary pointer."""
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        self.addCleanup(setattr, dock.snap, "checked", dock.snap.checked)
        dock.snap.checked = True
        settle()
        self.begin(["M2"], (82, 0))
        hooks, uid = stock_preview.hooks, schematic._uid("M2", 0)
        self.mouse(130, .5, click=False)
        snapped = hooks.move.instances[uid].applied
        self.assertEqual(snapped, C(T(48000, 0)))
        try:
            ctrl(self.canvas, True)
            self.mouse(130, .5, click=False)
            self.assertNotEqual(hooks.move.instances[uid].applied.disp.y, 0)
            self.assertFalse(hooks.guides)
        finally:
            ctrl(self.canvas, False)
        self.assertEqual(hooks.move.instances[uid].applied, snapped)
        self.assertTrue(hooks.guides)
        self.key(qt.Key_Escape)
        self.assertEqual(self.unit("M2").trans, T(80000, 0))

    def test_move_turn_and_drop(self):
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        settle()
        dock.paint()  # The fixture moved its units after the first display.
        before = self.resting()
        self.assertTrue(before)
        self.begin(["M2"], (82, 0))
        lengths = set()
        for step in ("move", "turn", "mirror", "far"):
            if step == "turn":
                self.turn()
            elif step == "mirror":
                self.turn(mirror=True)
            self.mouse(*((130, 0) if step == "move" else (140, 10) if step == "far" else (131, 1)), click=False)
            hooks = stock_preview.hooks
            applied = hooks.move.instances[schematic._uid("M2", 0)].applied
            if step == "turn":
                self.assertEqual(applied.angle % 180, 90)
            pads = self.metal("M2", applied * self.unit("M2").cplx_trans)
            lines = self.shown()
            held = [line for line in self.flight.lines if line[3]]
            self.assertTrue(held)
            for _, a, b, _ in held:
                self.assertTrue(self.on(pads, a) or self.on(pads, b), (step, a, b))
            still = {k: self.ed.base.layers[k] - region for k, region in
                     self.metal("M2", self.unit("M2").cplx_trans).items()}
            for _, a, b in lines:
                for end in (a, b):
                    self.assertTrue(self.on(pads, end) or self.on(still, end), (step, end))
            for marker, (net, a, b, _) in zip(self.flight.markers, self.flight.lines):
                if isinstance(marker.shape, pya.DEdge):
                    shape = marker.shape.to_itype(self.ed.dbu)
                    for near, end in ((a, shape.p1), (b, shape.p2)):
                        spot = R(B(end, end).enlarged(1))
                        self.assertTrue(any((spot - r).is_empty() for m in (pads, still) for r in m.values()),
                                        (step, net, near, end))
            nets = self.flight.carried.nets
            self.assertEqual(total(lines), extracted(dropped(self.ed, [schematic._uid("M2", 0)], applied), nets))
            # What the canvas draws, not only what was computed.
            self.assertIn("µm", self.flight.text)
            self.assertIn(self.flight.text, dock.status.text)
            self.assertFalse([net for net, _, m in dock.flights if net in nets and not m._destroyed()])
            self.assertTrue(all(m.level == ratsnest.BACK
                                for net, _, m in dock.flights if net not in nets))
            self.assertEqual([m.level == ratsnest.ACTIVE for m in self.flight.markers],
                             [line[3] for line in self.flight.lines])
            lengths.add(self.flight.text)
        self.assertGreater(len(lengths), 1)
        self.assertFalse(stock_preview.hooks.faults, dock.status.text)
        expected = total(self.shown())
        self.mouse(140, 10)
        self.assertNotEqual(self.unit("M2").trans, T(80000, 0))
        self.assertFalse(self.flight.markers)
        dock.tick()
        self.assertEqual(extracted(self.ed.base, nets), expected)
        self.assertEqual(self.resting(), sorted(str(pya.Edge(a, b)) for _, a, b in self.ed.base.flightlines()))

    def test_stationary_device_changed(self):
        """Moving a neighbour leaves the schematic revision and the held pose unchanged."""
        self.fixture()
        uids, pose = [schematic._uid("M2", 0)], C(T(48000, 0))
        # Keep the detached batch even if a native edit would cancel Move.
        move = SimpleNamespace(final=(None, moves_at(self.ed, uids, pose), {}, {}), follows=lambda: False)
        guides = move_guides.Guides(dock)
        self.addCleanup(guides.clear)

        def check():
            guides.update(self.ed, move)
            found = total((n, a, b) for n, a, b, _ in guides.lines)
            expected = extracted(dropped(self.ed, uids, pose), guides.carried.nets)
            self.assertEqual(found, expected)
            return found

        original = check()
        revision = self.ed.revision
        self.unit("M7").trans = T(66000, 18000)
        self.ed.refresh()
        self.assertEqual(self.ed.revision, revision)
        self.assertNotEqual(check(), original)

    def test_details_at_same_pose(self):
        """A summary follows Details, even if the pointer has stayed on the same grid point."""
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        settle()
        self.addCleanup(setattr, dock.details, "checked", dock.details.checked)
        self.begin(["M2"], (82, 0))
        dock.details.checked = False
        with patch.object(move_guides, "crossings", wraps=move_guides.crossings) as count:
            self.mouse(130, 0, click=False)
            lines = self.shown()
            self.assertTrue(lines)
            self.assertFalse(self.flight.text)
            count.assert_not_called()
            dock.details.checked = True
            self.mouse(130, 0, click=False)
            self.assertIn("µm", self.flight.text)
            self.assertEqual(self.shown(), lines)
            self.mouse(130, 0, click=False)
            count.assert_called_once()
            dock.paint()
            self.mouse(130, 0, click=False)
            self.assertEqual(count.call_count, 2)  # The stationary lines were replaced.
            dock.details.checked = False
            self.mouse(130, 0, click=False)
            self.assertFalse(self.flight.text)
            self.assertEqual(self.shown(), lines)
        self.key(qt.Key_Escape)

    def test_details_without_motion(self):
        """Assist changes the live numbers before the next motion, without another placement trial."""
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        for option in (dock.details, dock.snap, dock.lines_on):
            self.addCleanup(setattr, option, "checked", option.checked)
            option.checked = option is not dock.details
        settle()
        self.begin(["M2"], (82, 0))
        hooks = stock_preview.hooks

        def toggle():
            dock.buttons["Details"].click()
            settle()

        with patch.object(move_guides, "crossings", wraps=move_guides.crossings) as count:
            self.mouse(130, .5, click=False)
            self.assertTrue(self.shown())
            self.assertFalse(self.flight.text)
            count.assert_not_called()
            move, original = hooks.move, dock.status.text
            markers, guides = list(self.flight.markers), list(hooks.guides)
            for again in (False, True):
                if again:
                    self.mouse(130, .5, click=False)
                    guides = list(hooks.guides)
                with patch.object(stock_candidate, "assess") as trials, patch.object(move.devices, "place") as snaps, \
                        patch.object(self.flight.carried, "links") as links:
                    toggle()
                    self.assertTrue(dock.details.checked)
                    note = self.flight.text
                    self.assertIn("µm", note)
                    self.assertEqual(dock.bottom.message.full, original + " · " + note)
                    self.assertEqual(self.flight.markers, markers)
                    self.assertEqual(hooks.guides, guides)
                    toggle()
                    self.assertFalse(dock.details.checked)
                    self.assertFalse(self.flight.text)
                    self.assertNotIn(note, dock.bottom.message.full)
                    self.assertEqual(dock.status.text, original)
                    trials.assert_not_called()
                    snaps.assert_not_called()
                    links.assert_not_called()
                count.assert_called_once()
            self.mouse(75, .5, click=False)
            self.assertEqual(hooks.faults[0].rule, "INVALID")
            warning = dock.status.text
            self.assertTrue(dock.status.styleSheet)
            count.assert_called_once()  # The new pose was reached with Details off.
            toggle()
            self.assertIn("µm", self.flight.text)
            self.assertEqual(dock.bottom.message.full, warning + " · " + self.flight.text)
            self.assertTrue(dock.status.styleSheet)
            toggle()
            self.assertEqual(dock.status.text, warning)
            # A message that took over the bottom line belongs to its own action.
            dock.say("Rejected elsewhere", True, short="Rejected")
            toggle()
            self.assertEqual(dock.bottom.message.full, "Rejected elsewhere")
            self.assertTrue(dock.status.styleSheet)
            toggle()
            self.assertEqual(dock.bottom.message.full, "Rejected")
            self.assertTrue(dock.notice.styleSheet)
        self.key(qt.Key_Escape)

    def test_cancel(self):
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        settle()
        dock.paint()  # The fixture moved its units after the first display.
        before = self.resting()
        original = editor.Physical(self.ed.top, self.ed.base.anchors).flightlines()
        # KLayout ignores the first click after a tool change in mid-move. Keep that case last.
        for end in (lambda: self.key(qt.Key_Escape), self.other_tab, lambda: self.mode("select")):
            self.begin(["M2"], (82, 0))
            self.mouse(130, 0, click=False)
            self.assertTrue(self.flight.markers, dock.status.text)
            end()
            self.gone(before)
        self.assertEqual(self.ed.base.flightlines(), original)
        self.assertFalse([i for i in self.ed.top.layout().each_cell() if i.name == "penguin-held"])

    def test_repaint_while_moving(self):
        """Only one set of lines, including after a redraw or a toggle without pointer motion."""
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        self.addCleanup(setattr, dock.lines_on, "checked", dock.lines_on.checked)
        dock.lines_on.checked = True
        settle()
        dock.paint()
        before = self.resting()
        self.assertTrue(before)
        self.begin(["M2"], (82, 0))
        self.mouse(130, .5, click=False)
        sheet = ratsnest._sheet(self.view)

        def image():
            return sorted((str(line.shape), line.level) for line in sheet.lines)

        expected, note = image(), self.flight.text
        self.assertTrue(expected and note)
        with patch.object(stock_candidate, "assess") as trials:
            for _ in range(2):
                dock.paint()
                settle()
                self.assertEqual(image(), expected)
                self.assertEqual(dock.bottom.message.full.count(note), 1)
                dock.buttons["Flight lines"].click()
                settle()
                self.assertFalse(dock.flights or self.flight.markers or sheet.lines)
                self.assertNotIn(note, dock.bottom.message.full)
                dock.tick()
                self.assertFalse(sheet.lines)
                dock.buttons["Flight lines"].click()
                settle()
                self.assertEqual(image(), expected)
                self.assertEqual(dock.bottom.message.full.count(note), 1)
            trials.assert_not_called()
        self.key(qt.Key_Escape)
        self.gone(before)
        dock.buttons["Flight lines"].click()
        settle()
        self.assertFalse(dock.flights or sheet.lines)
        dock.buttons["Flight lines"].click()
        settle()
        self.gone(before)

    def test_probed_lines(self):
        """Keep both the projection of a selected net and its separate metal highlights."""
        self.fixture()
        self.addCleanup(setattr, dock.lines_on, "checked", dock.lines_on.checked)
        dock.lines_on.checked = True
        linked = probe_targets.LinkedNet(self.ed, "Y")
        dock.paint("Y", linked=linked)
        lines = [str(line.shape) for _, _, line in dock.flights]
        marks = [m for m in dock.lines if not isinstance(m, ratsnest.Line)]
        self.assertTrue(lines and marks)
        dock.buttons["Flight lines"].click()
        settle()
        self.assertEqual(dock.lines, marks)
        self.assertFalse(dock.flights)
        self.assertFalse(any(m._destroyed() for m in marks))
        with patch.object(linked, "flights", wraps=linked.flights) as project:
            dock.buttons["Flight lines"].click()
            settle()
            project.assert_called_once_with("Y")
        self.assertEqual([str(line.shape) for _, _, line in dock.flights], lines)
        self.assertEqual([m for m in dock.lines if not isinstance(m, ratsnest.Line)], marks)

    def other_tab(self):
        own = window.current_view_index
        window.create_layout("TR-1um", 1)
        settle()
        self.assertFalse(self.flight.markers)
        window.close_current_view()
        window.select_view(own)
        settle()
        dock.tick()
        self.view.cancel()

    def test_hidden(self):
        """Without Flight lines nothing appears, and the report stays complete."""
        self.fixture()
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        settle()
        opened = self.ed.base.report()
        dock.lines_on.checked = False
        self.addCleanup(lambda: setattr(dock.lines_on, "checked", True))
        self.begin(["M2"], (82, 0))
        self.mouse(130, 0, click=False)
        self.assertTrue(stock_preview.hooks.move.instances, dock.status.text)
        self.assertFalse(self.flight.markers)
        self.assertNotIn("µm · 交差", dock.status.text)
        self.assertNotIn("crossings", dock.status.text)
        self.assertEqual(self.ed.base.report(), opened)
        self.mouse(140, 6, click=False)
        self.assertFalse(self.flight.markers)
        moves = stock_preview.hooks.move.final[1]
        pose = next(iter(moves.values())).applied
        with patch.object(stock_candidate, "assess") as trials:
            dock.buttons["Flight lines"].click()
            settle()
            trials.assert_not_called()
        self.assertTrue(self.shown())
        self.assertEqual(total(self.shown()), extracted(dropped(self.ed, moves, pose), self.flight.carried.nets))
        self.assertEqual(self.ed.base.report(), opened)
        self.key(qt.Key_Escape)

    def test_pick_up(self):
        self.fixture()
        placement = dock.placement
        self.addCleanup(placement.pickup.stop)
        placement.pickup.start(self.ed, [schematic._uid("M2", 0)])
        self.view.zoom_box(pya.DBox(20, -60, 180, 60))
        self.mouse(140, 20, click=False)
        self.assertTrue(self.flight.markers, dock.status.text)
        self.assertIn(self.flight.text, dock.status.text)
        self.key(qt.Key_Escape)
        self.assertFalse(self.flight.markers)

    def test_no_schematic(self):
        """An unlinked instance has labels of its own cell only. Never guess its partners."""
        window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        view = window.current_view()
        layout = view.active_cellview().layout()
        top, child = layout.create_cell("TOP"), layout.create_cell("CHILD")
        view.active_cellview().cell = top
        editor.put(child, "A", {"M1": R(B(-2000, -2000, 2000, 2000))})
        editor.put(top, "A", {"M1": R(B(30000, -2000, 34000, 2000))})
        inst = top.insert(pya.CellInstArray(child.cell_index(), T()))
        self.ed = editor.Editor(view, top)
        self.addCleanup(self.ed.close)
        self.addCleanup(view.cancel)
        self.view = view
        view.add_missing_layers()
        view.max_hier()
        view.zoom_box(pya.DBox(-20, -20, 50, 20))
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.mode("select")
        path = pya.ObjectInstPath()
        path.cv_index, path.top = view.active_cellview_index, top.cell_index()
        path.append_path(pya.InstElement.new_i(inst))
        view.object_selection = [path]
        self.mode("move")
        self.mouse(0, 0)
        self.mouse(10, 5, click=False)
        self.assertFalse(self.flight.markers)
        self.key(qt.Key_Escape)

    def test_crossings(self):
        lines = [("A", (0, 0), (10, 10), True), ("B", (0, 10), (10, 0), True), ("A", (0, 10), (10, 0), True),
                 ("C", (0, 5), (3, 5), False)]
        self.assertEqual(move_guides.crossings(lines[:2]), 1)
        self.assertEqual(move_guides.crossings(lines[::2]), 0)  # The same net.
        self.assertEqual(move_guides.crossings([lines[0], lines[3]]), 0)  # Ends short of it.
        self.assertEqual(move_guides.crossings(lines[:1], [("D", (0, 8), (10, 8))]), 1)
        self.assertEqual(move_guides.crossings(lines[:1], [("D", (10, 10), (20, 0))]), 0)  # Only touches.

    def test_hundred_devices(self):
        """CPU time of the added work only, not of the rule check of the same motion."""
        import examples
        from tempfile import TemporaryDirectory
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        sheet = examples._Sheet({"IN": "ipin", "GND": "iopin"})
        for i in range(100):
            sheet.nmos(260 * (i % 10), 200 * (i // 10), f"M{i + 1}", f"N{i + 1}", f"N{i}" if i else "IN", "GND")
        ed = self.ed = dock.generate(sheet.write(Path(temp.name) / "Hundred.sch"))
        self.addCleanup(window.close_current_view)
        uid = schematic._uid("M50", 0)
        start = time.process_time()
        carried = carry(ed, [uid])
        ready = time.process_time() - start
        others = [(n, (a.x, a.y), (b.x, b.y)) for n, a, b in ed.base.flightlines() if n not in carried.nets]
        spent = []
        for i in range(60):
            pose = C(T(i % 4, bool(i % 2), 1000 * i, 700 * i))
            start = time.process_time()
            lines = carried.lines(pose)
            move_guides.crossings(lines, others)
            spent.append(1000 * (time.process_time() - start))
        pose = C(T(1, False, 43000, 27000))
        self.assertEqual(total((n, a, b) for n, a, b, _ in carried.lines(pose)),
                         extracted(dropped(ed, [uid], pose), carried.nets))
        spent.sort()
        print(f"100 devices · {len(lines)} lines · first {1000 * ready:.0f} ms · "
              f"motion median {statistics.median(spent):.1f} ms · p95 {spent[56]:.1f} ms", flush=True)
        self.assertLess(statistics.median(spent), 50)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MoveGuides)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Move guides failed")
