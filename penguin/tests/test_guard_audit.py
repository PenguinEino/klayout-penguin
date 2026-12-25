# SPDX-License-Identifier: GPL-3.0-or-later
"""Native transaction controls for retained metal, transistor films and hierarchy."""
import os
from pathlib import Path
import platform
from time import perf_counter_ns
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic
from penguin.physical import LAYERS

B, P, T = pya.Box, pya.Point, pya.Trans


class GuardAudit(unittest.TestCase):
    def setUp(self):
        self.window = pya.MainWindow.instance()
        self.cv = self.window.create_layout("TR-1um", 1)
        self.addCleanup(self.window.close_current_view)
        self.layout = self.cv.layout()
        self.top = self.layout.create_cell("TOP")
        self.cv.cell = self.top
        self.view = self.window.current_view()

    def protect(self, spec=None):
        self.ed = editor.Editor(self.view, self.top, spec)
        self.addCleanup(self.ed.close)

    def layer(self, name, cell=None):
        return (cell or self.top).shapes(self.layout.layer(*LAYERS[name]))

    def label(self, net, layer, x, y, cell=None):
        items = (cell or self.top).shapes(self.layout.layer(*editor.LABELS[layer]))
        return items.insert(pya.Text(net, T(x, y)))

    def native(self, operation, reject=None):
        self.ed.rejected = ""
        before = editor.snapshot(self.top, self.ed.project)
        self.view.transaction("Guard control")
        operation()
        self.view.commit()
        self.assertFalse(self.view.is_transacting())
        if reject:
            self.assertIn(reject.lower(), self.ed.rejected.lower())
            now = editor.snapshot(self.top, self.ed.project)
            self.assertEqual(set(before.anchors), set(now.anchors))
            for k in before.layers:
                self.assertTrue((before.layers[k] ^ now.layers[k]).is_empty(), k)
        else:
            self.assertEqual(self.ed.rejected, "")

    def test_paste_metal_cannot_adopt_previous_unknown(self):
        # A terminal without a label. Plain metal would take the net, see test_unconnected.
        self.layer("M1").insert(B(0, 0, 6000, 6000))
        self.layer("AN").insert(B(1500, 1500, 4500, 4500))
        self.layer("CO").insert(B(2500, 2500, 3500, 3500))
        self.protect()
        for mode in editor.MODES:
            self.ed.mode = mode
            for box in (B(1000, 1000, 4000, 4000), B(1000, 1000, 10000, 4000)):
                self.native(lambda: editor.put(self.top, "A", {"M1": pya.Region(box)}), "unassigned")
                self.assertEqual(self.layer("M1").size(), 1)
        self.native(lambda: self.label("A", "M1", 2000, 2000))
        self.native(lambda: editor.put(self.top, "A", {"M1": pya.Region(B(1000, 1000, 10000, 4000))}))

    def test_cut_via_dangling_manual_extension_vs_bound_open(self):
        for layer, region in self._via().items():
            self.layer(layer).insert(region)
        self.layer("M2").insert(B(0, -1500, 14000, 1500))
        self.label("A", "M1", 0, 0)
        self.protect()
        self.native(lambda: self.layer("V1").clear(), "assignment")
        self.native(lambda: self.label("A", "M2", 10000, 0))
        self.native(lambda: self.layer("V1").clear())
        self.assertEqual(len(self.ed.base.flightlines("A")), 1)
        self.window.cm_undo()
        self.assertFalse(editor.snapshot(self.top, None).flightlines())
        self.window.cm_redo()
        self.assertEqual(len(editor.snapshot(self.top, None).flightlines("A")), 1)

    def _via(self):
        return editor.snapshot(self.top, None).via(P())

    def test_move_via_cannot_silently_reassign_retained_strap(self):
        self.layer("M2").insert(B(-2000, -2000, 22000, 2000))
        self.layer("V1").insert(B(-700, -700, 700, 700))
        for x, net in ((0, "A"), (10000, "A"), (20000, "B")):
            self.layer("M1").insert(B(x-2000, -2000, x+2000, 2000))
            self.label(net, "M1", x, 0)
        self.protect()

        def advance():
            next(self.layer("V1").each()).transform(T(10000, 0))

        self.native(advance)
        self.assertEqual(self.ed.base.probe("M2", P()), {"A"})
        self.native(advance, "assignment")
        self.assertEqual(editor.snapshot(self.top, None).probe("M2", P()), {"A"})

    def test_unlabeled_metal_split_and_removal(self):
        self.layer("M1").insert(B(0, 0, 10000, 2000))
        self.label("Y", "M1", 1000, 1000)
        self.protect()

        def split():
            m1 = self.layer("M1")
            m1.clear()
            m1.insert(B(0, 0, 3000, 2000))
            m1.insert(B(6000, 0, 10000, 2000))

        self.native(split, "assignment")
        self.native(lambda: setattr(next(self.layer("M1").each()), "box", B(0, 0, 3000, 2000)))
        self.assertEqual(self.ed.base.probe("M1", P(1000, 1000)), {"Y"})

    def test_unknown_reached_through_via_in_middle_of_manual_route(self):
        for layer, region in self._via().items():
            self.layer(layer).insert(region)
        self.layer("M1").insert(B(-13000, -1000, -8000, 1000))
        self.label("A", "M1", -10000, 0)
        self.protect()

        def bridge():
            self.layer("M1").insert(pya.Path([P(-9000, 0), P(9000, 0)], 2000))

        self.native(lambda: self.label("B", "M2", 0, 0))
        self.native(bridge, "short")
        self.window.cm_undo()
        # Without another net, the plain metal behind the via follows the wire.
        self.native(bridge)
        self.assertEqual(self.ed.base.probe("M2", P(0, 0)), {"A"})
        self.assertFalse(self.ed.base.flightlines())

    def test_remove_shortened_gate_even_with_same_net_on_both_terminals(self):
        self.layer("AN").insert(B(-6000, -3000, 6000, 3000))
        self.layer("GC").insert(B(-500, -5000, 500, 5000))
        for x in (-4000, 4000):
            self._contact(x, 0, "Y")
        self.protect()
        for mode in editor.MODES:
            # The remaining diffusion is a diode with its own contact rules.
            # No schematic here, so only the rules can refuse the change.
            self.ed.mode = mode
            self.native(lambda: self.layer("GC").clear(), "CO.WD" if mode == "Enforce" else None)
            if mode != "Enforce":
                self.window.cm_undo()
                self.ed.refresh()

        def shorten():
            next(self.layer("GC").each()).box = B(-500, -4500, 500, 5000)

        # This bare gate has no contact, so Enforce would report GA.CO.
        self.ed.mode = "Notify"
        self.native(shorten)
        self.window.cm_undo()
        self.assertEqual(next(self.layer("GC").each()).box, B(-500, -5000, 500, 5000))
        self.window.cm_redo()
        self.assertEqual(next(self.layer("GC").each()).box, B(-500, -4500, 500, 5000))

    def test_fault_order_does_not_depend_on_the_process(self):
        # Names have another hash in each process. Follow the layer table
        # and the anchors instead of the order of a set.
        masks = [k for k in LAYERS if k in ("GR", "AN", "AP", "WN", "AR", "AC")]
        before = editor.snapshot(self.top, None)
        for i, k in enumerate(masks):
            self.layer(k).insert(B(i*200000, 0, i*200000+1000, 40000))
        for i in range(8):
            self.layer("M1").insert(B(i*50000, 0, i*50000+5000, 5000))
            self.label(f"N{i}", "M1", i*50000+2500, 2500)
        named = editor.snapshot(self.top, None)
        faults = named.violations_since(before)
        again = editor.snapshot(self.top, None).violations_since(before)
        self.assertEqual(faults, again)
        self.assertLessEqual({"AN.W1", "AP.W1", "WN.W1", "AC.W1"}, {v.rule for v in faults})
        self.layout.clear_layer(self.layout.layer(*editor.LABELS["M1"]))
        faults = editor.snapshot(self.top, None).violations_since(named)
        self.assertEqual([v.nets for v in faults if v.rule == "UNKNOWN"],
                         [(a.net,) for a in named.anchors])

    def _contact(self, x, y, net):
        self.layer("CO").insert(B(x-500, y-500, x+500, y+500))
        self.layer("M1").insert(B(x-1300, y-1300, x+1300, y+1300))
        self.label(net, "M1", x, y)

    def test_hand_bound_array_uses_one_scope_per_occurrence(self):
        child = self.layout.create_cell("Hand")
        self.layer("M1", child).insert(B(0, 0, 4000, 4000))
        self.label("RAIL", "M1", 1000, 1000, child)
        editor.put(child, "RAIL", {"M2": pya.Region(B(0, 0, 4000, 4000))})
        array = pya.CellInstArray(child.cell_index(), T(), pya.Vector(16000, 0), pya.Vector(0, 0), 2, 1)
        self.top.insert(array)
        self.protect()
        names = []
        for x in (2000, 18000):
            lo = self.ed.base.probe("M1", P(x, 2000))
            self.assertEqual(len(lo), 1)
            self.assertEqual(lo, self.ed.base.probe("M2", P(x, 2000)))
            names.append(next(iter(lo)))
        self.assertNotEqual(*names)
        self.native(lambda: self.layer("M1").insert(B(2000, 0, 18000, 4000)), "Short")
        self.native(lambda: self.layer("V1", child).insert(B(1300, 1300, 2700, 2700)))
        self.assertFalse(self.ed.base.flightlines())

    def load_project(self, key):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
        import examples
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        spec = schematic.read(examples.make(temp.name)[key])
        self.top.name = spec["cell"]
        schematic.apply(self.top, spec)
        self.protect(spec)

    def test_bound_device_move_undo_and_rejected_replacement(self):
        self.load_project("inv")
        instance = next(self.top.each_inst())
        old = instance.trans
        uid = instance.property(schematic._ID)
        self.native(lambda: instance.transform(T(1, True, 0, 100000)))
        self.assertNotEqual(old, instance.trans)
        self.window.cm_undo()
        self.assertEqual(old, schematic._instances(self.top, self.ed.project)[uid].trans)
        self.native(lambda: next(self.top.each_inst()).delete(), "missing")

    def test_matches_unlinked_shapes_properties_and_deletion(self):
        editor.put(self.top, "A", {"M1": pya.Region(B(0, 0, 3000, 3000))})
        snap = editor.snapshot(self.top, None)

        def matches():
            return snap.matches(self.top, editor.anchors(self.top, None))

        self.assertTrue(matches())
        shape = next(self.layer("M1").each())
        shape.set_property(editor.NET, editor.PREFIX + "B")
        self.assertFalse(matches())
        shape.set_property(editor.NET, editor.PREFIX + "A")
        self.assertTrue(matches())
        self.layer("M2").insert(B(10000, 10000, 15000, 15000))
        self.assertFalse(matches())
        self.layer("M2").clear()
        self.assertTrue(matches())
        self.layer("M1").clear()
        self.assertFalse(matches())

    def test_matches_linked_child_geometry_transform_undo_redo(self):
        self.load_project("hierarchy")
        block = next(self.top.each_inst()).cell
        extra = self.layout.create_cell("UNASSIGNED")
        self.layer("M2", extra).insert(B(0, 0, 4000, 4000))
        inst = block.insert(pya.CellInstArray(extra.cell_index(), T(0, 800000)))
        snap = editor.snapshot(self.top, self.ed.project)

        def matches():
            return snap.matches(self.top, editor.anchors(self.top, self.ed.project), schematic.instance_name)

        self.assertTrue(matches())
        inst.transform(T(10000, 0))
        self.assertFalse(matches())
        inst.transform(T(-10000, 0))
        self.assertTrue(matches())
        self.layer("M2", extra).clear()
        self.assertFalse(matches())
        self.layer("M2", extra).insert(B(0, 0, 4000, 4000))
        self.assertTrue(matches())
        device = next(i for i in block.each_inst() if schematic.instance_name(i))
        self.native(lambda: device.transform(T(0, 300000)))
        self.assertFalse(matches())
        self.window.cm_undo()
        self.assertTrue(matches())
        self.window.cm_redo()
        self.assertFalse(matches())

    def test_magnification_is_not_an_orientation_change(self):
        self.load_project("inv")
        self.ed.mode = "Notify"
        trans = pya.ICplxTrans(2, 0, False, 0, 300000)
        self.native(lambda: setattr(next(self.top.each_inst()), "cplx_trans", trans), "protected")

    def test_device_move_with_shapes_beside_it(self):
        """The shapes follow the rules. The devices themselves stay intact."""
        self.load_project("inv")
        for mode in editor.MODES:
            self.ed.mode = mode
            for layer in ("AN", "WN", "GC"):
                def mixed():
                    next(self.top.each_inst()).transform(T(0, 100000))
                    self.layer(layer).insert(B(-200000, 0, -180000, 20000))
                # Loose poly has no contact yet. Only Enforce checks that rule.
                reject = "GA.CO" if layer == "GC" and mode == "Enforce" else None
                self.native(mixed, reject)
                if not reject:
                    self.window.cm_undo()
                    self.ed.refresh()

                def damaged():
                    next(self.top.each_inst()).transform(T(0, 100000))
                    bounds = next(self.top.each_inst()).bbox_per_layer(self.layout.layer(*LAYERS["AN"]))
                    self.layer(layer).insert(bounds)
                self.native(damaged, " ")
                # Some of these also join nets. A short comes first.
                self.assertRegex(self.ed.rejected, "^Short: |changed during placement$")

    def test_device_move_in_repeated_child(self):
        self.load_project("hierarchy")
        child = next(self.top.each_inst()).cell
        instance = next(child.each_inst())
        self.native(lambda: instance.transform(T(0, 300000)))
        self.assertFalse([v for v in self.ed.base.report(True) if v.rule != "OPEN"])

    def test_shared_diffusion_gate_and_bulk(self):
        self.layer("AN").insert(B(-10000, -2000, 10000, 2000))
        # One contact between the gates. Two of them 5 µm apart break ERMN09.
        for x in (-2000, 2000):
            self.layer("GC").insert(B(x-500, -6000, x+500, 4400))
            self.layer("GC").insert(B(x-1300, -7300, x+1300, -4700))
            self._contact(x, -6000, "GL" if x < 0 else "GR")
        for x, net in ((-4000, "A"), (0, "MID"), (4000, "B")):
            self._contact(x, 0, net)
        for x in (-8000, 8000):
            self.layer("AP").insert(B(x-2000, 8000, x+2000, 12000))
            self._contact(x, 10000, "VSS")
        self.protect()
        self.assertEqual(self.ed.base.report(True), [])
        self.assertEqual(self.ed.base.probe("AN", P(0, 0)), {"MID"})
        self.assertFalse(self.ed.base.flightlines())
        self.native(lambda: self.layer("GC").clear(), "Short")
        self.native(lambda: self.layer("M1").insert(B(4000, 0, 9000, 10000)), "Short")
        self.native(lambda: self.layer("M1").insert(B(-9000, 9000, 9000, 11000)))

    def test_well_taps_distinct_or_shared(self):
        for x, net in ((-30000, "BODY1"), (30000, "BODY2")):
            self.layer("WN").insert(B(x-12000, -12000, x+12000, 12000))
            for dx in (-5000, 5000):
                self.layer("AN").insert(B(x+dx-2000, -2000, x+dx+2000, 2000))
                self._contact(x+dx, 0, net)
        self.protect()
        self.assertFalse(self.ed.base.flightlines())
        self.assertFalse(self.ed.base.report(True))
        self.native(lambda: self.layer("M1").insert(B(-25000, -1000, 25000, 1000)), "Short")
        self.native(lambda: self.layer("M1").insert(B(25000, -1000, 35000, 1000)))


def measure_guard():
    """Optional CPU measurements. Native transaction includes commit but excludes paint."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
    import examples

    print(platform.platform(), platform.machine(), flush=True)
    window = pya.MainWindow.instance()
    for count in (2, 32, 128):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(examples.make(folder)["array"])
            path.write_text(path.read_text().replace("1:0", f"{count-1}:0"))
            spec = schematic.read(path)
            cv = window.create_layout(spec["pdk"], 1)
            top = cv.layout().create_cell(spec["cell"])
            cv.cell = top
            schematic.apply(top, spec)
            ed = editor.Editor(window.current_view(), top, spec)
            print(f"placements={count} anchors={len(ed.base.anchors)} definitions={len(top.called_cells())}")
            try:
                uid = next(top.each_inst()).property(schematic._ID)
                for label in ("capture", "matches", "snapshot_and_report", "native_move"):
                    values = []
                    for i in range(20):
                        start = perf_counter_ns()
                        if label == "capture":
                            ed.base.capture_placements(top, schematic.instance_name)
                        elif label == "matches":
                            if not ed.base.matches(top, editor.anchors(top, spec), schematic.instance_name):
                                raise AssertionError("Unchanged hierarchy")
                        elif label == "snapshot_and_report":
                            editor.snapshot(top, spec).report(True)
                        else:
                            ed.view.transaction("Move one block")
                            inst = schematic._instances(top, spec)[uid]
                            inst.transform(T(0, 500000 * (-1 if i % 2 else 1)))
                            ed.view.commit()
                            if ed.rejected:
                                raise AssertionError(ed.rejected)
                        values.append(round((perf_counter_ns() - start) / 1e6, 3))
                    print(f"{label} p95_ms={sorted(values)[18]} values_ms={values}", flush=True)
            finally:
                ed.close()
                window.close_current_view()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GuardAudit)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Guard audit failed")
    if os.environ.get("PENGUIN_GUARD_TIMINGS"):
        measure_guard()
