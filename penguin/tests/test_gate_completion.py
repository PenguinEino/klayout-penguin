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
from penguin import editor, schematic, ui, verify
from penguin.physical import Anchor, Physical

sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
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
