# SPDX-License-Identifier: GPL-3.0-or-later
"""TR-1um contact / gate discharge, with actual top labels and native transactions."""
from collections import Counter
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, stock_candidate, ui, verify
from penguin.physical import Anchor, Physical

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import examples
import shards
from test_gate_trim import official

B, P, R = pya.Box, pya.Point, pya.Region
dock = ui.panel
window = dock.window
rules = {"GA.CO", "GC.ANT"}


def shapes(top, k):
    table = editor.LABELS if k.startswith("text") else editor.LAYERS
    return top.shapes(top.layout().layer(*table[k.removeprefix("text")]))


def codes(items):
    return Counter(v.rule for v in items if v.rule in rules)


def bridge(top, *, via=True, label=True):
    # The M2 text is over 200 µm outside the local DRC window of the gate.
    editor.put(top, "Y", {"GC": R(B(-2300, -1300, 2300, 1300)),
                          "M1": R(B(-2300, -1700, 101700, 1700)),
                          "M2": R(B(98300, -1700, 222000, 1700))})
    for x in (-1000, 1000):
        shapes(top, "CO").insert(B(x-500, -500, x+500, 500))
    if via:
        shapes(top, "V1").insert(B(99300, -700, 100700, 700))
    if label:
        shapes(top, "textM2").insert(pya.Text("Y", 220000, 0))


class GateCompletion(unittest.TestCase):
    def top(self, name="GATE"):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        top = cv.layout().create_cell(name)
        cv.cell = top
        return top

    def attach(self, top, project=None):
        return dock.add_editor(window.current_view(), top, project)

    def pair(self, fingers=1):
        """Two bare MOS on the same input. Only one gate island is still missing a contact."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        sheet = examples._Sheet({"A": "ipin", "GND": "iopin"})
        sheet.nmos(0, 0, "M1", "Y1", "A", "GND", width=f"{3.4 * fingers:g}u", fingers=fingers)
        sheet.nmos(260, 0, "M2", "Y2", "A", "GND")
        project = schematic.read(sheet.write(Path(temp.name) / "GatePair.sch"))
        top = self.top(project["cell"])
        schematic.apply(top, project, plain=True)
        self.top_cell, self.project = top, project
        self.home = pya.Trans(48000, 120000), pya.Trans(72000, 120000)
        for inst, pose in zip(self.units(), self.home):
            inst.trans = pose
        lib = schematic._library()
        self.contact = top.layout().add_pcell_variant(lib, lib.layout().pcell_id("cont_g"), {})
        self.lead(72000)
        self.cut(72000)
        if fingers > 1:
            x = 48000 + (fingers - 1) * 2000
            self.lead(x)
            self.cut(x)
        if fingers == 3:
            # Fingers 0 and 1 share an island. After a mirror these would be 2 and 1.
            gc = shapes(top, "GC")
            for x in (44000, 48000):
                gc.insert(B(x - 500, 122000, x + 500, 126000))
            gc.insert(B(43500, 125000, 48500, 126000))
        self.ed = self.attach(top, project)
        self.ed.mode = "Enforce"
        self.ed.view.clear_transactions()
        self.assertEqual(codes(self.ed.base.report(True)), {"GA.CO": 1})

    def units(self):
        units = schematic._instances(self.top_cell, self.project)
        return [units[schematic._uid(name, 0)] for name in ("M1", "M2")]

    def lead(self, x):
        gc = shapes(self.top_cell, "GC")
        gc.insert(B(x - 500, 122000, x + 500, 130300))
        gc.insert(B(x - 1700, 127700, x + 500, 130300))

    def cut(self, x):
        return self.top_cell.insert(pya.CellInstArray(self.contact, pya.Trans(x - 1700, 129000)))

    def check_state(self, poses, undo, redo, missing=1):
        self.assertEqual(tuple(i.trans for i in self.units()), poses)
        self.assertEqual((window.manager().has_undo(), window.manager().has_redo()), (undo, redo))
        dock.refresh()
        self.assertEqual(codes(dock.listed), {"GA.CO": missing} if missing else {})

    def placement(self, poses, reason=None):
        """Preview, pre-mutation check and real transaction must agree."""
        moves = {}
        for inst, target in zip(self.units(), poses):
            uid = inst.property(schematic._ID)
            moves[uid] = stock_candidate.InstanceMove(
                schematic.instance_name(inst), inst.cell_index, inst.prop_id, inst.cplx_trans,
                pya.ICplxTrans(target) * inst.cplx_trans.inverted())
        for final in (False, True):
            faults, _ = stock_candidate.assess(self.ed, moves, {}, {}, None, final=final)
            self.assertEqual(faults[0].rule if faults else None, reason, faults)
        self.move(poses)
        if reason:
            self.assertIn(reason if reason != "SHORT" else "Short", self.ed.rejected)

    def move(self, poses):
        self.ed.view.transaction("Move")
        for inst, pose in zip(self.units(), poses):
            inst.trans = pose
        self.ed.view.commit()

    def test_move_unfinished_gate(self):
        self.pair()
        a, b = self.home
        for pose in (pya.Trans(42000, 120000), pya.Trans(1, True, 44000, 125000)):
            moved = pose, b
            self.placement(moved)
            self.check_state(moved, True, False)
            window.cm_undo()
            self.check_state(self.home, False, True)
            window.cm_redo()
            self.check_state(moved, True, False)
            window.cm_undo()
            self.check_state(self.home, False, True)

        # A new break must not be paid for by wiring up the other device.
        # The first swap even leaves the same marker at the same coordinates.
        far = pya.Trans(96000, 120000)
        for poses, reason in (((b, a), "GA.CO"), ((b, far), "GA.CO"), ((a, far), "GA.CO"),
                              ((b, b), "SHORT"), ((pya.Trans(65350, 122850), b), "M1.S1")):
            self.placement(poses, reason)
            self.check_state(self.home, False, True)

        # The masks still have no removal. An unrelated addition does not turn this into wiring.
        view = self.ed.view
        view.transaction("Exchange gates and draw elsewhere")
        first, second = self.units()
        first.trans, second.trans = b, a
        shapes(self.top_cell, "GC").insert(B(110000, 140000, 113000, 145000))
        view.commit()
        self.assertIn("GA.CO", self.ed.rejected)
        self.check_state(self.home, False, True)

    def test_gate_history_rechecks(self):
        """An older, permitted operation can be illegal under the current protection."""
        for left, reason in ((pya.Trans(72000, 120000), "GA.CO"), (pya.Trans(65350, 122850), "M1.S1")):
            with self.subTest(reason=reason):
                self.pair()
                self.ed.mode = "Notify"
                bad = left, self.home[0 if reason == "GA.CO" else 1]
                self.move(bad)
                self.assertEqual(tuple(i.trans for i in self.units()), bad)
                self.move(self.home)
                self.ed.mode = "Enforce"
                window.cm_undo()
                self.assertIn("Undo · " + reason, self.ed.rejected)
                self.check_state(self.home, True, False)
                self.ed.mode = "Notify"
                window.cm_undo()
                window.cm_undo()
                self.ed.mode = "Enforce"
                window.cm_redo()
                self.assertIn("Redo · " + reason, self.ed.rejected)
                self.check_state(self.home, False, True)
                self.doCleanups()

    def test_each_gate_marker_counts(self):
        self.pair()
        before = self.ed.base
        self.move((pya.Trans(42000, 120000), self.home[1]))
        current = editor.snapshot(self.top_cell, self.project)
        report = current.report(True)
        gate, = (v for v in report if v.rule == "GA.CO")
        with patch.object(current, "report", return_value=report + [gate]):
            for undo in (False, True):
                new = current.new_issues(before, True, undo=undo)
                self.assertEqual(current.lasting(new, before, undo=undo), [gate])

    def test_other_finger(self):
        for fingers in (2, 3):
            with self.subTest(fingers=fingers):
                self.pair(fingers)
                self.placement((pya.Trans(2, True, 48000, 120000), self.home[1]), "GA.CO")
                self.check_state(self.home, False, False)
                self.doCleanups()

    def test_move_shared_gate_with_holes(self):
        for holes in (2, 3):
            self.pair()
            view = self.ed.view
            self.ed.mode = "Notify"
            view.transaction("Join both gates without a contact")
            contact, = (i for i in self.top_cell.each_inst() if i.cell_index == self.contact)
            contact.delete()
            gc = shapes(self.top_cell, "GC")
            gc.clear()
            for x in (48000, 72000):
                gc.insert(B(x - 500, 122000, x + 500, 132000))
            for y in (125000, 131000):
                gc.insert(B(47500, y, 72500, y + 1000))
            pitch = 24000 // holes
            for x in range(48000 + pitch, 72000, pitch):
                gc.insert(B(x - 500, 126000, x + 500, 131000))
            view.commit()
            self.ed.mode = "Enforce"
            self.ed.refresh()
            view.clear_transactions()
            original = verify.revision(self.top_cell)
            original_gc = self.ed.base.layers["GC"]
            island, = original_gc.each_merged()
            self.assertEqual(island.holes(), holes)
            for angle in range(4):
                for mirror in (False, True):
                    with self.subTest(holes=holes, angle=angle, mirror=mirror):
                        delta = pya.Trans(angle, mirror, 110000, 160000) * pya.Trans(-60000, -120000)
                        view.transaction("Move both devices with their common gate")
                        for inst in self.units():
                            inst.trans = delta * inst.trans
                        for shape in list(gc.each()):
                            shape.transform(delta)
                        view.commit()
                        moved = tuple(delta * t for t in self.home)
                        self.check_state(moved, True, False)
                        self.assertTrue((self.ed.base.layers["GC"] ^ original_gc.transformed(delta)).is_empty())
                        window.cm_undo()
                        self.check_state(self.home, False, True)
                        self.assertEqual(verify.revision(self.top_cell), original)
                        window.cm_redo()
                        self.check_state(moved, True, False)
                        window.cm_undo()
                        self.check_state(self.home, False, True)

            # Same outline, area and owners. A change to the holes still counts.
            view.transaction("Move one divider by one grid step")
            divider, = (s for s in gc.each() if s.bbox() == B(47500 + pitch, 126000, 48500 + pitch, 131000))
            divider.transform(pya.Trans(50, 0))
            view.commit()
            self.assertIn("GA.CO", self.ed.rejected)
            self.assertEqual(verify.revision(self.top_cell), original)
            self.check_state(self.home, False, True)
            self.doCleanups()

    def test_undo_gate_contact(self):
        self.pair()
        view = self.ed.view
        view.transaction("Extend the gate")
        self.lead(48000)
        view.commit()
        self.check_state(self.home, True, False)
        view.transaction("Finish the gate")
        contact = self.cut(48000)
        view.commit()
        self.check_state(self.home, True, False, 0)
        wired = verify.revision(self.top_cell)
        view.transaction("Delete the last contact")
        contact.delete()
        view.commit()
        self.assertIn("GA.CO", self.ed.rejected)
        self.assertEqual(verify.revision(self.top_cell), wired)
        self.check_state(self.home, True, False, 0)
        window.cm_undo()
        self.check_state(self.home, True, True)
        window.cm_undo()
        self.check_state(self.home, False, True)
        window.cm_redo()
        window.cm_redo()
        self.check_state(self.home, True, False, 0)
        self.assertEqual(verify.revision(self.top_cell), wired)

    def test_undo_unfinished_wire(self):
        """A named GC landing is still waiting for the same contact after an extension."""
        for active in ("AN", "AP"):
            top = self.top()
            editor.put(top, "A", {"GC": R(B(-20000, -3000, -14000, 3000))})
            shapes(top, active).insert(B(0, -4000, 6000, 4000))
            if active == "AP":
                shapes(top, "WN").insert(B(-8000, -12000, 16000, 12000))
            ed = self.attach(top)
            ed.mode = "Enforce"
            view, manager = ed.view, window.manager()
            view.clear_transactions()
            original = verify.revision(top)
            pending = ed.base.report(True)
            self.assertEqual(codes(pending), {"GA.CO": 1, "GC.ANT": 1})

            def check(revision, issues, undo, redo):
                self.assertEqual(verify.revision(top), revision)
                self.assertEqual((manager.has_undo(), manager.has_redo()), (undo, redo))
                ed.refresh()
                self.assertEqual(ed.issues, issues)

            for end in (-350, -400, -450):
                with self.subTest(active=active, end=end):
                    view.transaction("Extend the landing")
                    wire = shapes(top, "GC").insert(B(-17000, -500, end, 500))
                    view.commit()
                    if end == -350:
                        self.assertIn("GA." + active, ed.rejected)
                        check(original, pending, False, False)
                        continue
                    extended = verify.revision(top)
                    self.assertNotEqual(extended, original)
                    ed.refresh()
                    after = ed.issues.copy()
                    self.assertEqual(codes(after), codes(pending))
                    self.assertNotEqual(after, pending)
                    view.transaction("Delete the extension")
                    wire.delete()
                    view.commit()
                    self.assertIn("GA.CO", ed.rejected)
                    check(extended, after, True, False)
                    window.cm_undo()
                    check(original, pending, False, True)
                    window.cm_redo()
                    check(extended, after, True, False)
                    window.cm_undo()
                    check(original, pending, False, True)
            self.doCleanups()

    def test_extension_does_not_hide_another_marker(self):
        top = self.top()
        editor.put(top, "A", {"GC": R(B(-20000, -3000, -14000, 3000))})
        small = editor.snapshot(top, None)
        pending = small.report(True)
        shapes(top, "GC").insert(B(-17000, -500, 17000, 500))
        extended = editor.snapshot(top, None)
        self.assertFalse(self.undo_faults(small, extended))
        with patch.object(small, "report", return_value=pending + pending):
            self.assertEqual(self.undo_faults(small, extended), pending)
        with patch.object(extended, "report", return_value=[]):
            self.assertEqual(self.undo_faults(small, extended), pending)
        for net, label in (("B", "wire"), ("A", "M1.G")):
            other = Physical(top, [Anchor(net, "GC", P(-17000, 0), label)])
            self.assertEqual(self.undo_faults(small, other), pending)

        # Splitting a bridge on the same net leaves two unfinished islands.
        editor.put(top, "A", {"GC": R(B(14000, -3000, 20000, 3000))})
        joined = editor.snapshot(top, None)
        wire, = (s for s in shapes(top, "GC").each() if s.bbox().height() == 1000)
        wire.delete()
        split = editor.snapshot(top, None)
        self.assertEqual(codes(self.undo_faults(split, joined)), {"GA.CO": 2, "GC.ANT": 2})

    @staticmethod
    def undo_faults(state, previous):
        return state.lasting(state.new_issues(previous, True, undo=True), previous, undo=True)

    def test_undo_complex_gate(self):
        for case in ("point", "hole", "GR", "CO", "discharge"):
            with self.subTest(case=case):
                top = self.top()
                pad = R(B(-20000, -3000, -14000, 3000))
                if case == "hole":
                    pad -= R(B(-19000, -2000, -15000, -800))
                editor.put(top, "Y", {"GC": pad})
                if case == "GR":
                    shapes(top, "GR").insert(B(-24000, -1500, -20000, 1500))
                elif case == "CO":
                    shapes(top, "CO").insert(B(-17500, -500, -16500, 500))
                    shapes(top, "M1").insert(B(-19000, -2000, -15000, 2000))
                elif case == "discharge":
                    bridge(top)  # The other island has a discharge path to a distant pin.
                before = editor.snapshot(top, None)
                wire = B(-14000, 3000, 0, 4000) if case == "point" else B(-17000, -500, 0, 500)
                shapes(top, "GC").insert(wire)
                after = editor.snapshot(top, None)
                expected = {"GC.ANT": 1} if case == "CO" else {"GA.CO": 1, "GC.ANT": 1}
                self.assertEqual(codes(before.report(True)), expected)
                self.assertEqual(codes(after.report(True)), {} if case == "discharge" else expected)
                self.assertEqual(codes(self.undo_faults(before, after)), expected)
                self.doCleanups()

    def test_undo_gate_repair(self):
        top = self.top()
        editor.put(top, "A", {"GC": R(B(-20000, -3000, -14000, 3000))})
        shapes(top, "GC").insert(B(-17000, -450, 0, 450))
        ed = self.attach(top)
        ed.mode = "Enforce"
        ed.view.clear_transactions()
        ed.view.transaction("Repair the width")
        shapes(top, "GC").insert(B(-17000, -500, 0, 500))
        ed.view.commit()
        wide = verify.revision(top)
        self.assertTrue(window.manager().has_undo())
        window.cm_undo()
        self.assertIn("Undo · GC.W1", ed.rejected)
        self.assertEqual(verify.revision(top), wide)
        self.assertTrue(window.manager().has_undo())
        self.assertFalse(window.manager().has_redo())

    @shards.split
    def test_official_and_incremental(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.environ.get("PENGUIN_RESULTS", tmp)
            for mode in shards.part(("top", "broken", "tag", "child", "chip", "solid", "no_cut", "bare")):
                with self.subTest(mode=mode):
                    top = self.top()
                    if mode != "bare":
                        bridge(top, via=mode != "broken", label=mode not in ("tag", "child"))
                        if mode == "child":
                            child = top.layout().create_cell("PIN")
                            shapes(child, "textM2").insert(pya.Text("Y", 0, 0))
                            top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(220000, 0)))
                        if mode == "no_cut":
                            shapes(top, "CO").clear()
                        if mode in ("chip", "solid"):
                            box = B(-30000, -35000, 260000, 90000)
                            shapes(top, "SCRB").insert(R(box) - R(box.enlarged(-4000)) if mode == "chip"
                                                       else R(B(-30000, -35000, -24000, -29000)))
                    # Draw the entire candidate, including its COs, at once.
                    add = {"GC": R(B(-20000, -500, 0, 500))}
                    for k in ("GC", "CO"):
                        layer = shapes(top, k)
                        if not layer.is_empty():
                            add[k] = (add.get(k, R()) + R(layer)).merged()
                            layer.clear()
                    base = editor.snapshot(top, None)
                    preview = base.check("Y", add)
                    editor.put(top, "Y", add)
                    after = editor.snapshot(top, None)
                    delta = after.violations_since(base)
                    expected = Counter() if mode in ("top", "solid") else Counter({"GC.ANT": 1})
                    if mode in ("no_cut", "bare"):
                        expected["GA.CO"] = 1
                    path = Path(tempfile.mkdtemp(prefix="gate-" + mode + "-", dir=root))
                    found = official(top, path)
                    print(mode, "local", dict(codes(preview)), "all official", dict(found), path, flush=True)
                    # The source landing and leg have different properties,
                    # so merged() keeps two records. put() stamps Y on both
                    # without fusing them. SCRB clipping normalizes the pair.
                    self.assertEqual(shapes(top, "GC").size(), 1 if mode == "bare" else 2)
                    pieces = 1 if mode in ("bare", "chip") else 2
                    self.assertEqual(found, Counter({k: pieces for k in expected}))
                    # Poly drawn before its contact is only unfinished. The
                    # report keeps it, the edit itself is not refused.
                    allowed = Counter() if mode in ("no_cut", "bare") else expected
                    for issues, wanted in ((preview, expected), (after.report(True), expected), (delta, allowed)):
                        self.assertEqual(codes(issues), wanted, issues)
                        for v in issues:
                            if v.rule in rules:
                                self.assertIn(v.rule, v.message)
                                self.assertTrue(after.has_conductor("GC", v.box.center()))

    def test_resistor_connects_only_for_antenna(self):
        for resistor in ("GR", "AR"):
            top = self.top()
            bridge(top, label=False)
            # A resistor to a different net is NOT an editor short.
            shapes(top, resistor).insert(B(20000, -1300, 22600, 11300))
            for y in (0, 10000):
                shapes(top, "CO").insert(B(20800, y-500, 21800, y+500))
            editor.put(top, "D", {"M1": R(B(20000, 8700, 22600, 11300))})
            shapes(top, "textM1").insert(pya.Text("D", 21300, 10000))
            base = editor.snapshot(top, None)
            self.assertFalse(codes(base.report(True)))
            self.assertEqual(base.probe("GC", P()), {"Y"})
            shapes(top, resistor).clear()
            current = editor.snapshot(top, None)
            self.assertEqual(codes(current.new_issues(base, True)), {"GC.ANT": 1})

    def test_detached_resistor_is_not_floating_gc(self):
        top = self.top()
        bridge(top)
        # GA.CO sees the joined outline, whereas GC.ANT follows only the gate.
        shapes(top, "GC").insert(B(10000, 20000, 13000, 23000))
        shapes(top, "GR").insert(B(13000, 20000, 16000, 23000))
        shapes(top, "GR").insert(B(30000, 20000, 33000, 23000))
        state = editor.snapshot(top, None)
        process = state.process
        self.assertEqual(codes(state.report(True)), {"GA.CO": 2, "GC.ANT": 1})
        for box, floating in ((B(11000, 22000, 12000, 25000), 1), (B(14000, 21000, 18000, 22000), 1),
                              (B(31000, 22000, 32000, 25000), 1), (B(1800, 800, 12000, 21000), 0)):
            with self.subTest(box=box):
                additions = {"GC": R(box)}
                self.assertIsNotNone(process._joined_gates(state, additions))
                preview = list(process.completion(state, additions))
                self.assertEqual(codes(preview)["GC.ANT"], floating)
                with patch.object(process, "_joined_gates", return_value=None):
                    self.assertEqual(preview, list(process.completion(state, additions)))
                self.assertTrue((process._afloat ^ process._floating(state.layers, False)).is_empty())

    def test_whole_component_cache_and_stale_text(self):
        top = self.top()
        bridge(top)
        state = editor.snapshot(top, None)
        self.assertFalse(state.report(True))

        def check(expected, hit=False):
            nonlocal state
            new = editor.snapshot(top, None)
            with patch.object(new.process, "_floating", wraps=new.process._floating) as fn:
                new.new_issues(state, True)
                self.assertEqual(fn.call_count, 0 if hit else 1)
            self.assertEqual(new.report(True), editor.snapshot(top, None).report(True))
            self.assertEqual(codes(new.report(True)), expected)
            state = new

        editor.put(top, "A", {"M1": R(B(10000, 10000, 15000, 15000))})
        check({}, hit=True)
        broken = {"GC.ANT": 1}
        shapes(top, "M1").clear()
        editor.put(top, "Y", {"M1": R(B(-2300, -1700, 30000, 1700)) + R(B(35000, -1700, 101700, 1700))})
        check(broken)
        editor.put(top, "Y", {"M1": R(B(30000, -1700, 35000, 1700))})
        check({})
        shapes(top, "V1").clear()
        check(broken)
        shapes(top, "V1").insert(B(99300, -700, 100700, 700))
        check({})
        # A generated port text is still an electrical input even though
        # _local_anchors ignores 122. Same geometry and identical anchor list.
        text = next(shapes(top, "textM2").each())
        text.set_property(122, "pg1:port")
        check({}, hit=True)
        shapes(top, "textM2").clear()
        self.assertFalse(state.matches(top, editor.anchors(top, None)))
        check(broken)

    def test_modes_cut_repair_undo(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                top = self.top()
                bridge(top)
                ed = self.attach(top)
                ed.mode = mode
                before = verify.revision(top)
                ed.view.transaction("Remove only via to the pin")
                shapes(top, "V1").clear()
                ed.view.commit()
                self.assertFalse(ed.view.is_transacting())
                if mode == "Enforce":
                    self.assertIn("GC.ANT", ed.rejected)
                    self.assertEqual(verify.revision(top), before)
                    continue
                opened = verify.revision(top)
                self.assertNotEqual(before, opened)
                ed.refresh()
                self.assertEqual(codes(ed.issues), {"GC.ANT": 1})
                window.cm_undo()
                self.assertEqual(verify.revision(top), before)
                window.cm_redo()
                self.assertEqual(verify.revision(top), opened)
                ed.mode = "Enforce"
                ed.view.transaction("Repair via")
                shapes(top, "V1").insert(B(99300, -700, 100700, 700))
                ed.view.commit()
                self.assertFalse(ed.rejected)
                ed.refresh()
                self.assertFalse(ed.issues)

    def test_child_via(self):
        top = self.top()
        bridge(top, via=False)
        child = top.layout().create_cell("CUT")
        shapes(child, "V1").insert(B(-700, -700, 700, 700))
        top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(1, True, 100000, 0)))
        ed = self.attach(top)
        ed.mode = "Enforce"
        self.assertFalse(ed.issues)
        before = verify.revision(top)
        ed.view.transaction("Break discharge in rotated child")
        shapes(child, "V1").clear()
        ed.view.commit()
        self.assertIn("GC.ANT", ed.rejected)
        self.assertEqual(verify.revision(top), before)
        self.assertFalse(editor.snapshot(top, None).report(True))

    def test_moved_contact_and_coincident_label(self):
        top = self.top()
        bridge(top)
        # A coincident label in a child cannot replace the top-level text.
        child = top.layout().create_cell("PIN")
        shapes(child, "textM2").insert(pya.Text("Y", 0, 0))
        top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(220000, 0)))
        base = Physical(top, [])
        self.assertFalse(base.report(True))
        shapes(top, "textM2").clear()
        current = Physical(top, [])
        self.assertFalse(base.matches(top, []))
        self.assertEqual(codes(current.new_issues(base, True)), {"GC.ANT": 1})
        # Moving the CO pair outside the gate must invalidate cached GA.CO
        # even though the number of contacts and their dimensions are stable.
        cuts = shapes(top, "CO")
        for item in list(cuts.each()):
            item.transform(pya.Trans(10000, 0))
        changed = Physical(top, [])
        self.assertEqual(codes(changed.new_issues(current, True)), {"GA.CO": 1})
        self.assertEqual(changed.report(True), Physical(top, []).report(True))

    def test_bound_mos_is_pending_until_routed(self):
        src = Path(os.environ["PDK_ROOT"]) / "TR-1um" / editor.PROCESS.demo_schematic
        project = schematic.read(src)
        top = self.top(project["cell"])
        schematic.apply(top, project)
        channels.prepare(top, project)
        base = editor.snapshot(top, project)
        opens = [v for v in base.report(True) if v.rule == "OPEN" and v.nets == ("A",)]
        self.assertEqual(len(opens), 1)
        self.assertIn("GC.ANT pending", opens[0].message)
        channels.apply(top, project, channels.plan(base))
        ed = self.attach(top, project)
        self.assertFalse(ed.issues)
        before = verify.revision(top)
        # Break a gate-to-input via without losing either logical owner.
        x = next(a.point.x for a in ed.base.anchors if a.label == "port.A")
        ed.view.transaction("Sever previously discharged gate")
        next(s for s in shapes(top, "V1").each() if s.bbox().center().x == x).delete()
        ed.view.commit()
        self.assertIn("GC.ANT", ed.rejected)
        self.assertEqual(verify.revision(top), before)

    def test_label_cannot_forge_pending(self):
        top = self.top()
        bridge(top, label=False)
        pins = [Anchor("N", "M1", P(), "label.X/f.G"), Anchor("N", "M2", P(220000, 0), "port.N")]
        pins += [Anchor("N", "M1", P(), "label.X/f." + t) for t in ("D", "S", "BG")]
        shapes(top, "V1").clear()
        self.assertEqual(codes(Physical(top, pins).report(True)), {"GC.ANT": 1})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GateCompletion)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("GC completion checks failed")
