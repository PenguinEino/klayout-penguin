# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise imported fixed masters and retained top metal through the real dock."""
from collections import Counter
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import eco, editor, schematic as sch, static_bind, stock_draw, stock_preview, streams, ui
from penguin.verify import revision

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import draw
import examples
import static_link

assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
dock = ui.panel
app, qt, event = pya.QApplication, pya.Qt, pya.QEvent
P, B, T = pya.Point, pya.Box, pya.Trans


def settle():
    for _ in range(4):
        app.processEvents()


def state(ed):
    """Keep duplicate shapes, labels and IDs, independent of GDS record order."""
    layout = ed.top.layout()

    def props(obj):
        return sorted(obj.properties().items())
    return (json.dumps(ed.project, sort_keys=True), sorted(
        (cell.name, props(cell), sorted((str(i.cell_inst), props(i)) for i in cell.each_inst()),
         sorted((li, str(s), props(s)) for li in layout.layer_indices() for s in cell.shapes(li).each()))
        for cell in layout.each_cell()))


def imported(original, path, *, routed=False, mixed=False, drain_stubs=True):
    layout = pya.Layout()
    layout.assign(original.top.layout())
    top = layout.cell(original.top.name)
    poses = {uid: str(inst.cplx_trans) for uid, inst in sch._instances(top, original.project).items()}
    master = next(top.each_inst()).cell
    master.flatten(False)
    master.name = "SharedStatic"
    for cell in (top, master):
        cell.clear_properties()
        for inst in list(cell.each_inst()):
            inst.clear_properties()
        for li in layout.layer_indices():
            for s in list(cell.shapes(li).each()):
                if not routed and cell == top and not s.is_text() and not s.property(sch._ID):
                    s.delete()
                else:
                    s.clear_properties()
    # Two equal untagged wires. Each has exactly one owner supplied by
    # the touching port in the open case. The third island has no owner.
    metal = top.shapes(layout.find_layer(*sch._M1))
    for x in (0, 12800):
        metal.insert(B(x - 1000, -14000, x + 1000, 0))
    metal.insert(B(-39000, -4000, -21000, 4000))
    if not routed and drain_stubs:
        # Device identities supply the only owners of these disjoint stubs.
        for x in (48500, 83100):
            metal.insert(B(x - 900, -10000, x + 900, 2900))
    if mixed:
        # A single source extension affects both uses of SharedStatic.
        master.shapes(layout.find_layer(*sch._M1)).insert(B(3100, -4800, 4900, 0))
        next(s for s in metal.each() if s.bbox() == B(-1500, -1500, 1500, 1500)).delete()
        # Label lies over a seam. Only the union contains its neighbourhood.
        metal.insert(B(-2000, -1500, 0, 1800))
        metal.insert(B(0, -1500, 2100, 1800))
    top.write(str(path))
    return poses


def bind(path, source, poses, mixed):
    cv = dock.window.load_layout(str(path), 1)
    dock.buttons["Attach"].click()
    ed = dock.require()
    assert ed.top == cv.cell and not ed.project, dock.status.text
    review = static_link.Review(ed, source)
    review.pair(poses)
    before = state(ed)

    def refused(*reasons, **approved):
        reason = review.bind(**approved)
        assert all(r in reason for r in reasons), reason
        assert not ed.project and state(ed) == before and not ed.view.is_transacting()

    if mixed:
        refused("Review modified", "M1 (SharedStatic)", "M2 (SharedStatic)")
        refused("port", metal=True)
        refused("Review modified", ports=True)
    reason = review.bind(metal=mixed, ports=mixed)
    if mixed:
        assert ed.project and set(ed.project["fixed_metal"]) == set(poses), reason
        assert len(set(ed.project["fixed_metal"].values())) == 1
        assert set(ed.project["fixed_ports"]) == {"REF"}
    assert ed.project and ed.project["fixed_masters"] == {uid: "SharedStatic" for uid in poses}, reason
    assert not [v for v in ed.issues if v.rule != "OPEN"], ed.issues
    settle()
    return ed


class Witness(pya.EditorCheck):
    """Prevent a missed Qt event from passing on a stale rejection flag."""
    started = changed = checked = 0

    def geometry_changed(self, *_):
        self.changed += 1

    def before_edit(self):
        self.started += 1

    def validate(self, description):
        self.checked += 1
        return True


class ImportedGuard(unittest.TestCase):
    observed = Counter()

    @classmethod
    def setUpClass(cls):
        dock.window.resize(1400, 960)
        dock.window.show()
        settle()
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.source = Path(examples.make(tmp.name)["mirror"])
        original = dock.generate(cls.source)
        channels.place_and_route(dock)
        cls.open = cls.folder / "open.gds"
        cls.routed = cls.folder / "routed.gds"
        cls.mixed = cls.folder / "mixed.gds"
        cls.loose = cls.folder / "loose.gds"
        cls.poses = imported(original, cls.open)
        assert cls.poses == imported(original, cls.mixed, mixed=True)
        assert cls.poses == imported(original, cls.loose, drain_stubs=False)
        assert cls.poses == imported(original, cls.routed, routed=True)
        dock.window.close_current_view()
        settle()

    def attach(self, path):
        self.ed = bind(path, self.source, self.poses, path == self.mixed)
        self.view = self.ed.view
        self.addCleanup(dock.window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.view.zoom_box(pya.DBox(-4, -8, 17, 8))
        self.view.set_config("default-text-size", "0.25")
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        settle()
        self.canvas, = (w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        settle()
        self.assertOwners()

    def assertOwners(self):
        work = editor.snapshot(self.ed.top, self.ed.project)
        for x, net in ((0, "REF"), (12800, "OUT")):
            for scan in (work, self.ed.base):
                self.assertEqual(scan.probe("M1", P(x, -10000)), {net})
        self.assertFalse(work.probe("M1", P(-30000, 0)))
        self.assertTrue(work.has_conductor("M1", P(-30000, 0)))

    def modes(self):
        for mode in editor.MODES:
            dock.mode.currentText = mode
            self.assertTrue(self.ed.protect and self.ed.mode == mode)
            yield mode

    def live_state(self):
        manager = dock.window.manager()
        return (revision(self.ed.top), self.view.is_dirty(), self.view.active_cellview().is_dirty(),
                self.ed.dirty, manager.has_undo(), manager.has_redo())

    def check(self, title, operation, reject=True, verify=None, *, preflight=False):
        dock.tick()
        before = state(self.ed)
        if preflight:
            live = self.live_state()
        self.ed.guard.vetoed = False
        witness = Witness()
        witness.watch(self.ed.top.layout())
        self.view.on_geometry_changed += witness.geometry_changed
        try:
            operation()
        finally:
            self.view.on_geometry_changed -= witness.geometry_changed
            witness.detach()
        if preflight:
            self.assertEqual((witness.started, witness.changed, witness.checked), (0, 0, 0), title)
            self.assertEqual(self.live_state(), live)
        else:
            self.assertEqual(witness.started, 1, title)
        self.assertFalse(self.view.is_transacting())
        vetoed = self.ed.guard.vetoed
        result = self.ed.rejected, dock.status.text
        self.view.clear_object_selection()
        if not vetoed:
            self.assertNotEqual(state(self.ed), before, title)
            try:
                if verify:
                    verify()
            finally:
                dock.window.cm_undo()
        settle()
        dock.tick()
        self.assertEqual(state(self.ed), before, title)
        self.assertOwners()
        self.assertEqual(vetoed, reject, (title, result))
        self.observed["preflight" if preflight else "veto" if vetoed else "undo"] += 1
        return result

    def transaction(self, title, edit, reject=True, verify=None):
        def commit():
            self.view.transaction(title)
            try:
                edit()
            except BaseException:
                self.view.cancel_transaction()
                raise
            self.view.commit()
        self.check(title, commit, reject, verify)

    def ports(self):
        return {label.text_string: (label, pad) for label, pad in
                static_bind.ports(self.ed.top, self.ed.project).values()}

    def select(self, shapes):
        self.view.switch_mode("select")
        items = []
        for layer, shape in shapes:
            path = pya.ObjectInstPath()
            path.cv_index = self.view.active_cellview_index
            path.top = self.ed.top.cell_index()
            path.layer = self.ed.top.layout().find_layer(*layer)
            path.shape = shape
            items.append(path)
        self.view.object_selection = items
        settle()
        self.assertEqual(self.view.selection_size(), len(items))

    def flip_ports(self, move_wires=False):
        ports = self.ports()
        items = [(layer, shape) for net in ("REF", "OUT")
                 for layer, shape in zip((sch._PIN, sch._M1), ports[net])]
        if move_wires:
            metal = self.ed.top.shapes(self.ed.top.layout().find_layer(*sch._M1))
            items.extend((sch._M1, s) for s in metal.each() if s.bbox().bottom == -14000)
            self.assertEqual(len(items), 6)
        self.select(items)
        # Text fits within the pad extents. The same native mirror command
        # either leaves two unselected tracks in place or swaps them too.
        self.assertAlmostEqual(self.view.selection_bbox().center().x, 6.4)
        dock.window.call_menu("cm_sel_flip_x")

    def test_port_flip_keeps_retained_owners(self):
        self.attach(self.open)
        for mode in self.modes():
            with self.subTest(mode=mode):
                self.check("Exchange pads on retained metal", self.flip_ports)

    def test_flip_including_hand_wires(self):
        self.attach(self.open)

        def flip():
            self.flip_ports(True)
            for x, net in ((0, "OUT"), (12800, "REF")):
                self.assertEqual(self.ed.base.probe("M1", P(x, -10000)), {net})
        for mode in self.modes():
            with self.subTest(mode=mode):
                self.check("Flip both terminal pairs with their tracks", flip, False)

    def exchange(self, edit):
        ports = self.ports()
        for name, dx in (("REF", 12800), ("OUT", -12800)):
            for shape in ports[name]:
                shape.transform(T(dx, 0))
        self.reshape(edit)

    def reshape(self, edit):
        if not edit:
            return
        # Both tracks retain their entire original footprint. Neither
        # shape identity nor polygon equality alone proves reassignment.
        metal = self.ed.top.shapes(self.ed.top.layout().find_layer(*sch._M1))
        boxes = [s.box for s in metal.each() if s.bbox().bottom == -14000]
        self.assertEqual(len(boxes), 2)
        for box in boxes:
            wire = next(s for s in metal.each() if s.bbox() == box)
            if edit == "extend":
                wire.box = B(box.left, -16000, box.right, box.top)
            else:
                wire.delete()
                metal.insert(B(box.left, box.bottom, box.right, -7000))
                metal.insert(B(box.left, -7000, box.right, box.top))

    def test_retained_transfer_without_selection(self):
        self.attach(self.open)
        for mode in self.modes():
            for edit in ("", "extend", "split"):
                with self.subTest(mode=mode, edit=edit):
                    if edit:
                        self.transaction("Reshape both without reassigning " + edit,
                                         lambda: self.reshape(edit), False)
                    self.transaction("Swap both port pairs " + edit, lambda: self.exchange(edit))
                    if edit == "split":
                        # Undo and rollback may recreate equivalent boxes in
                        # reversed DB slots. A cached owner must still identify
                        # the actual stationary shape at the following edit.
                        self.transaction("Swap only pads after split, undo and rollback",
                                         lambda: self.exchange(""))

    def test_empty_and_unowned_destinations(self):
        self.attach(self.open)

        def slide(net, dx, dy, wire=False, extend=False):
            shapes = list(self.ports()[net])
            if wire:
                metal = self.ed.top.shapes(self.ed.top.layout().find_layer(*sch._M1))
                shapes.append(next(s for s in metal.each() if s.bbox() == B(-1000, -14000, 1000, 0)))
            for shape in shapes:
                shape.transform(T(dx, dy))
            if extend:
                shapes[-1].box = B(dx - 1000, -16000, dx + 1000, 0)

        def owner(x, y, name):
            return lambda: self.assertEqual(self.ed.base.probe("M1", P(x, y)), {name})

        for mode in self.modes():
            with self.subTest(mode=mode):
                self.transaction("Move unconnected GND to empty metal-free site",
                                 lambda: slide("GND", 0, 12000), False, owner(6400, 12000, "GND"))
                self.transaction("Move REF and its hand wire together",
                                 lambda: slide("REF", -10000, 0, True), False, owner(-10000, -12000, "REF"))
                self.transaction("Move REF and lengthen its hand wire at a new site",
                                 lambda: slide("REF", -10000, 0, wire=True, extend=True), False,
                                 owner(-10000, -15500, "REF"))
                self.transaction("Move GND onto unconnected island", lambda: slide("GND", -36400, 0),
                                 False, owner(-30000, 0, "GND"))
                self.transaction("Move GND onto retained REF", lambda: slide("GND", -6400, -10000))
                self.transaction("Abandon retained hand wire", lambda: slide("REF", -10000, 0))

    def swap_identities(self):
        a, b = list(self.ed.top.each_inst())
        left, right = a.property(sch._ID), b.property(sch._ID)
        static_bind.assign(a, right)
        static_bind.assign(b, left)

    def test_swap_drains_with_retained_fanout(self):
        self.attach(self.open)
        for mode in self.modes():
            with self.subTest(mode=mode):
                for x, net in ((48500, "REF"), (83100, "OUT")):
                    self.assertEqual(self.ed.base.probe("M1", P(x, -9000)), {net})
                self.transaction("Exchange fixed IDs on two existing drain stubs", self.swap_identities)

    def test_swap_instances_without_stubs(self):
        self.attach(self.loose)

        def swap():
            a, b = list(self.ed.top.each_inst())
            a.trans, b.trans = b.trans, a.trans

        def swapped():
            for x, net in ((48500, "OUT"), (83100, "REF")):
                self.assertEqual(self.ed.base.probe("M1", P(x, 2900)), {net})

        for mode in self.modes():
            with self.subTest(mode=mode):
                for x, net in ((48500, "REF"), (83100, "OUT")):
                    self.assertEqual(self.ed.base.probe("M1", P(x, 2900)), {net})
                    self.assertFalse(self.ed.base.has_conductor("M1", P(x, -9000)))
                self.transaction("Trade two identical placements with no drain routes", swap, False, swapped)

    def test_master_and_hierarchy(self):
        self.attach(self.routed)
        top = self.ed.top

        def repeat():
            a, b = list(top.each_inst())
            b.trans = a.trans

        def nested():
            child = top.layout().create_cell("ExtraHierarchy")
            next(top.each_inst()).cell.insert(pya.CellInstArray(child.cell_index(), T()))

        def new_parent():
            parent = top.layout().create_cell("Outer")
            parent.insert(pya.CellInstArray(top.cell_index(), T()))
        for mode in self.modes():
            with self.subTest(mode=mode):
                self.transaction("Swap identities on equal masters", self.swap_identities)
                self.transaction("Coincident transform", repeat)
                self.transaction("Nest empty geometry inside the fixed master", nested)
                self.transaction("Make attached top a child", new_parent)

    def test_crossed_eco(self):
        self.attach(self.routed)
        text = self.source.read_text()
        self.addCleanup(self.source.write_text, text)
        self.source.write_text(text.replace("name=M1 ", "name=M7 ").replace("name=M2 ", "name=M8 "))
        incoming = sch.read(self.source)
        before = state(self.ed)
        alias = {(self.ed.top.name, "M1"): "M8", (self.ed.top.name, "M2"): "M7"}
        ids = [c.id for c in eco.diff(self.ed.project, incoming, alias)]
        self.assertTrue(ids)
        with self.assertRaisesRegex(ValueError, "Short"):
            self.ed.update(incoming, ids, alias)
        self.assertEqual(state(self.ed), before)
        self.assertFalse(self.view.is_transacting())

    def mouse(self, x, y, click=True):
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        self.assertTrue(0 <= pos.x < self.canvas.width and 0 <= pos.y < self.canvas.height)
        kinds = [event.MouseMove, event.MouseButtonPress, event.MouseButtonRelease]
        for kind in kinds if click else kinds[:1]:
            button = qt.NoButton if kind == event.MouseMove else qt.LeftButton
            held = qt.LeftButton if kind == event.MouseButtonPress else qt.NoButton
            app.sendEvent(self.canvas, pya.QMouseEvent(kind, pos, button, held, qt.NoModifier))
            settle()

    def test_mixed_master_port_and_manual_label(self):
        from penguin import manual, static_ports

        self.attach(self.mixed)
        top = self.ed.top
        label, pad = self.ports()["REF"]
        self.assertIsNone(pad)
        stamp = label.property(static_ports.LANDING)
        self.assertTrue(stamp)

        def downgrade():
            text = self.ports()["REF"][0]
            text.delete_property(static_ports.LANDING)
            new = top.shapes(top.layout().find_layer(*sch._M1)).insert(B(-1500, -1500, 1500, 1500))
            new.set_property(sch._ID, text.property(sch._ID))

        def trim_shared():
            metal = next(top.each_inst()).cell.shapes(top.layout().find_layer(*sch._M1))
            next(s for s in metal.each() if s.bbox() == B(3100, -4800, 4900, 0)).delete()
        for mode in self.modes():
            with self.subTest(mode=mode):
                self.transaction("Bypass reviewed footprint with an overlapping canonical pad", downgrade)
                self.transaction("Revert the shared landing without approval", trim_shared)
                self.transaction("Reuse a port as a manual label",
                                 lambda: self.ports()["REF"][0].set_property(manual.MANUAL, manual.PREFIX + "REF"))
        dock.mode.currentText = "Enforce"
        self.view.zoom_box(pya.DBox(-42, -12, 5, 12))
        before = state(self.ed)
        draw.bind(self.ed, "M1", P(-30000, 0), "REF")
        settle()
        dock.tick()
        self.assertEqual(self.ed.base.probe("M1", P(-30000, 0)), {"REF"})
        self.assertEqual(self.ports()["REF"][0].property(static_ports.LANDING), stamp)
        assigned = state(self.ed)
        for ext in ("gds", "oas"):
            path = self.folder / ("mixed-bound." + ext)
            dock.save(path)
            layout = pya.Layout()
            layout.read(str(path))
            cell = layout.top_cell()
            project = sch.load(streams.sidecar(path), cell)
            self.assertEqual(self.ed.project, project)
            work = editor.snapshot(cell, project)
            hand = [a for a in work.anchors if a.label == "label.REF"]
            self.assertEqual(len(hand), 1)
            self.assertEqual(work.probe("M1", P(-30000, 0)), {"REF"})
            self.assertEqual(work.probe("M1", P(0, -10000)), {"REF"})
            self.assertNotEqual(work._cluster("M1", P(0, -10000)), work._cluster("M1", P(-30000, 0)))
        # The same text now denotes a reviewed fixed port and a completely
        # separate hand-assigned island. Editing one cannot relabel the other.
        draw.bind(self.ed, "M1", P(-30000, 0), "OUT")
        settle()
        dock.tick()
        self.assertEqual(self.ed.base.probe("M1", P(-30000, 0)), {"OUT"})
        self.assertEqual(self.ed.base.probe("M1", P(0, -10000)), {"REF"})
        self.assertEqual(self.ports()["REF"][0].property(static_ports.LANDING), stamp)
        for expected in (assigned, before):
            dock.window.cm_undo()
            settle()
            dock.tick()
            self.assertEqual(state(self.ed), expected)

    def test_hand_wire_bridge(self):
        self.attach(self.open)
        self.view.zoom_box(pya.DBox(-5, -18, 18, 0))
        layer = self.view.begin_layers()
        while not layer.at_end():
            item = layer.current()
            if (item.source_layer, item.source_datatype) == sch._M1:
                self.view.current_layer = layer
                break
            layer.next()
        self.assertFalse(layer.at_end())
        self.addCleanup(setattr, dock.snap, "checked", dock.snap.checked)
        settle()

        def draw(short):
            self.view.cancel()  # a rejected drawing stays on the canvas
            dock.snap.checked = not short  # Smart snap keeps the corner out of OUT (#294).
            self.view.switch_mode("box")
            settle()
            self.mouse(0, -13)
            x = 12.8 if short else 4
            before = state(self.ed)
            self.mouse(x, -11, False)
            self.assertEqual(state(self.ed), before)
            hook = stock_preview.hooks
            self.assertIs(hook.ed, self.ed)
            if short:
                self.assertEqual(hook.faults[0].nets, ("OUT", "REF"))
                self.assertEqual(hook.faults[0].rule, "SHORT")
            else:
                self.assertFalse(hook.faults)
            self.mouse(x, -11)
            if not short:
                self.assertEqual(self.ed.base.probe("M1", P(3000, -12000)), {"REF"})
        for mode in self.modes():
            with self.subTest(mode=mode):
                result = self.check("Bridge two hand wires", lambda: draw(True), preflight=True)
                self.assertIn("Rejected · Short: OUT, REF", result[1])
                # An unavailable exact trial must still reach the normal transaction guard.
                dock.say("Retry through guard")
                with patch.object(stock_draw, "assess", side_effect=ValueError("No exact replay")) as trial:
                    result = self.check("Bridge with fallback", lambda: draw(True))
                    trial.assert_called_once()
                self.assertIn("Short: OUT, REF", " ".join(result))
                self.check("Extend only REF", lambda: draw(False), False)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ImportedGuard)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Imported guard failures")
    print("Imported edit outcomes", dict(ImportedGuard.observed))
