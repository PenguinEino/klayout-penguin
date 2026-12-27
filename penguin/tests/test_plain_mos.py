# SPDX-License-Identifier: GPL-3.0-or-later
"""MOS devices of the schematic as bare PCells of the PDK, with a shared well and taps."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pya

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
import plain_circuits as plain
import plain_flow
from penguin import editor, explain, explain_layout, rebuild, schematic, verify, wording



def terminals(anchors):
    """Comparable, unlike the points themselves."""
    return sorted((a[0], a[1], a[2].x, a[2].y, a[3]) for a in anchors)


class PlainMos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="plain-", dir=os.environ.get("PENGUIN_RESULTS"),
                                             delete="PENGUIN_RESULTS" not in os.environ)
        cls.addClassCleanup(folder.cleanup if "PENGUIN_RESULTS" not in os.environ else lambda: None)
        cls.root = Path(folder.name)
        cls.sheets = examples.make(cls.root / "sch")

    def design(self, case, **finish):
        spec = schematic.read(self.sheets[case])
        layout = pya.Layout()
        self.addCleanup(layout._destroy)
        layout.technology_name = "TR-1um"
        top = layout.create_cell(spec["cell"])
        plain.place(top, spec)
        if finish.pop("wires", True):
            plain.finish(top, spec, **finish)
        return top, spec

    def official(self, top, spec, name):
        gds = self.root / (name + ".gds")
        top.write(str(gds))
        report = verify.run(top, spec, self.root / (name + "-penguin"))
        own = report["drc_count"], report["lvs_match"]
        stock = plain_flow.check(spec["source"], gds, spec["cell"], self.root / (name + "-stock"))
        self.assertEqual((stock.drc.total(), stock.lvs), own)
        return own

    def test_signoff_with_one_well(self):
        for case in ("inv", "nand"):
            with self.subTest(case=case):
                top, spec = self.design(case)
                state = editor.snapshot(top, spec)
                self.assertEqual(state.report(True), [])
                self.assertEqual(state.flightlines(), [])
                self.assertEqual(self.official(top, spec, case), (0, True))

    def sheet(self, folder, nets, ports=("A", "B", "Y", "GND", "VDD")):
        """NAND2 with a name on every pin and no wires. ``nets``: {device: "gate drain source"}."""
        sheet = examples._Sheet({p: "iopin" for p in ports})
        for i, name in enumerate(("M7", "M1", "M2", "M3")):
            pmos = name in ("M7", "M1")
            gate, drain, source = nets[name].split()
            x, turn = 200 * i, -30 if pmos else 30
            sheet.lines.append(f"C {{{'MP' if pmos else 'MN'}.sym}} {x} 0 0 0 {{name={name} "
                               f"model={'PMOS w=10.2u' if pmos else 'NMOS w=3.4u'} l=1u nf=1 m=1 spiceprefix=X}}\n")
            for px, py, net in ((x, 0, gate), (x + 40, -turn, drain), (x + 40, turn, source),
                                (x + 40, 0, "VDD" if pmos else "GND")):
                sheet._terminal(px, py, net)
        path = self.root / folder / "NAND2.sch"
        path.parent.mkdir()
        return sheet.write(path)

    def test_net_names_that_differ_only_in_case(self):
        # Xschem keeps B and b apart. In its SPICE netlist the deck reads one net.
        self.sheets["case"] = self.sheet("case", dict(M7="A Y VDD", M1="b Y VDD", M2="B Y N", M3="A n GND"))
        top, spec = self.design("case", wires=False)
        self.assertEqual({n for d in spec["devices"] for n in d["pins"].values()}, {"A", "B", "Y", "N", "VDD", "GND"})
        self.assertNotIn(" b ", spec["spice"])
        self.assertNotIn(" n ", spec["spice"])
        with patch.dict(plain.WIRES["NAND2"], N=plain.WIRES["NAND2"]["net1"]):
            plain.finish(top, spec)
        self.assertEqual(editor.snapshot(top, spec).report(True), [])
        self.assertEqual(self.official(top, spec, "case"), (0, True))
        # Two ports of one name cannot be told apart by LVS.
        twice = self.sheet("twice", dict(M7="A Y VDD", M1="b Y VDD", M2="B Y N", M3="A N GND"),
                           ("A", "B", "b", "Y", "GND", "VDD"))
        with self.assertRaisesRegex(ValueError, "B, b"):
            schematic.read(twice)

    def test_devices_are_the_pcells(self):
        top, spec = self.design("nand", wires=False)
        for inst in schematic._instances(top, spec).values():
            self.assertTrue(inst.is_pcell())
            self.assertEqual(inst.cell.library().name(), "TR-1um")
        self.assertTrue(top.layout().find_layer(*editor.LAYERS["WN"]) is None
                        or pya.Region(top.begin_shapes_rec(top.layout().find_layer(*editor.LAYERS["WN"]))).is_empty())
        self.assertFalse([c.name for c in top.layout().each_cell() if "_pg1_" in c.name])

    def test_shared_pcell_keeps_each_placement_and_net(self):
        self.sheets["swapped"] = self.sheet("swapped", dict(M7="B Y VDD", M1="A Y VDD", M2="A Y N", M3="B N GND"))
        points = schematic.process.plain_points
        for case in ("nand", "swapped"):
            top, spec = self.design(case, wires=False)
            bound = schematic._instances(top, spec)
            devices = list(schematic._devices(spec))
            cells = {bound[uid].cell_index for uid, _, _ in devices}
            self.assertLess(len(cells), len(devices))
            expected = []
            for i, (uid, device, label) in enumerate(devices):
                inst = bound[uid]
                if case == "swapped":
                    inst.trans = pya.Trans(i % 4, bool(i % 2), 30000 * i, 16000)
                for pin, (layer, point) in points(device, top.layout().dbu).items():
                    formal = pin.split("[")[0]
                    pins = device["pins"]
                    other = pins[{"D": "S", "S": "D"}[formal]] if formal in ("D", "S") else ""
                    expected.append((pins[formal], layer, inst.trans * point, label + "." + pin, other))
            with patch.object(schematic.process, "plain_points", wraps=points) as read:
                actual = [a for a in schematic.anchors(top, spec) if not a[3].startswith("port.")]
                self.assertEqual(actual, expected)
                self.assertEqual(read.call_count, len(cells))

    def test_shared_cell_after_undo(self):
        spec = schematic.read(self.sheets["hierarchy"])
        manager = pya.Manager()
        layout = pya.Layout(True, manager)
        layout.technology_name = "TR-1um"
        top = layout.create_cell(spec["cell"])
        schematic.apply(top, spec, plain=True)
        blocks = schematic._instances(top, spec)
        left, right = (blocks[schematic._uid(name, "block")] for name in ("x1", "x2"))
        self.assertEqual(left.cell_index, right.cell_index)
        local = schematic.anchors(left.cell, spec["blocks"][0]["project"])
        original = left.trans, right.trans
        moved = pya.Trans(1, True, 34000, 56000), pya.Trans(3, False, -26000, 130000)

        def check(poses):
            current = schematic.anchors(top, spec)
            for name, pose, connections in zip(("x1", "x2"), poses, ({"Y": "MID"}, {"A": "MID"})):
                expected = [(connections.get(net, net), layer, pose * point, name + "/" + label,
                             connections.get(other, other)) for net, layer, point, label, other in local]
                self.assertEqual([a for a in current if a[3].startswith(name + "/")], expected)

        check(original)
        manager.transaction("Reorient both inverters")
        left.trans, right.trans = moved
        manager.commit()
        check(moved)
        manager.undo()
        check(original)
        manager.redo()
        check(moved)

    def test_incomplete_or_wrong_body_fails(self):
        for case, options in (("no-well", dict(well=False)), ("no-taps", dict(taps=False)),
                              ("body-on-output", dict(body=(16, 34)))):
            with self.subTest(case=case):
                top, spec = self.design("inv", **options)
                if case == "body-on-output":
                    plain.layer(top, "M1").insert(pya.DPath([pya.DPoint(16, 34), pya.DPoint(16, 9), pya.DPoint(10, 9)],
                                                            1.8, .9, .9))
                drc, match = self.official(top, spec, case)
                # Only the missing well breaks a design rule. The rest is for LVS to find.
                self.assertEqual(bool(drc), case == "no-well")
                self.assertFalse(match, (drc, match))

    def test_save_and_reopen(self):
        """With and without the parameters of the PCells, and each finger gate."""
        for case in ("nand", "mirror"):
            spec = schematic.read(self.sheets[case])
            layout = pya.Layout()
            self.addCleanup(layout._destroy)
            top = layout.create_cell(spec["cell"])
            if case == "nand":
                plain.place(top, spec)
                plain.finish(top, spec)
            else:
                schematic.apply(top, spec, plain=True)
                self.assertIn("M1.G[1]", [a[3] for a in schematic.anchors(top, spec)])
            wanted = terminals(schematic.anchors(top, spec))
            for suffix in ("gds", "oas"):
                for context in (True, False):
                    with self.subTest(case=case, suffix=suffix, context=context):
                        path = self.root / f"{case}-{context}.{suffix}"
                        options = pya.SaveLayoutOptions()
                        options.set_format_from_filename(str(path))
                        options.write_context_info = context
                        layout.write(str(path), options)
                        schematic.save(str(path) + ".penguin.json", spec, top)
                        copy = pya.Layout()
                        copy.read(str(path))
                        again = schematic.load(str(path) + ".penguin.json", copy.cell(top.name))
                        self.assertEqual(terminals(schematic.anchors(copy.cell(top.name), again)), wanted)

    def test_update_keeps_the_form(self):
        """A layout keeps what it has. Only new devices of a new layout follow the argument."""
        for form in (True, False):
            with self.subTest(plain=form):
                spec = schematic.read(self.sheets["inv"])
                layout = pya.Layout()
                self.addCleanup(layout._destroy)
                top = layout.create_cell(spec["cell"])
                schematic.apply(top, spec, plain=form)
                next(d for d in spec["devices"] if d["name"] == "M2")["w"] = 5.0
                schematic.apply(top, spec)
                bound = schematic._instances(top, spec)
                self.assertEqual({schematic.is_plain(bound[uid], d) for uid, d, _ in schematic._devices(spec)}, {form})
                schematic.anchors(top, spec)
                uid = schematic._uid("M2", 0)
                bound[uid].delete()
                schematic.apply(top, spec)
                self.assertEqual(schematic.is_plain(schematic._instances(top, spec)[uid],
                                                    next(d for d in spec["devices"] if d["name"] == "M2")), form)

    def test_old_layout_opens(self):
        spec = schematic.read(self.sheets["nand"])
        layout = pya.Layout()
        self.addCleanup(layout._destroy)
        top = layout.create_cell(spec["cell"])
        schematic.apply(top, spec)
        self.assertTrue(all("_pg1_" in i.cell.name for i in schematic._instances(top, spec).values()))
        self.assertEqual({a[1] for a in schematic.anchors(top, spec)}, {"M1"})

    def test_labels_are_not_terminals(self):
        """A finger has a gate of its own in one form only. The counts differ, the names do not."""
        for form in (True, False):
            with self.subTest(plain=form):
                spec = schematic.read(self.sheets["mirror"])
                layout = pya.Layout()
                self.addCleanup(layout._destroy)
                top = layout.create_cell(spec["cell"])
                schematic.apply(top, spec, plain=form)
                own = schematic.anchors(top, spec)
                far = pya.Trans(top.bbox().right + 50000, 0)
                top.shapes(layout.layer(*editor.LAYERS["M1"])).insert(pya.Box(0, 0, 3000, 3000).transformed(far))
                top.shapes(layout.layer(*editor.LABELS["M1"])).insert(pya.Text("REF", far * pya.Trans(1000, 1000)))
                found = editor.anchors(top, spec)
                self.assertGreater(len(found), len(own))
                self.assertEqual(schematic.count_terminals(schematic.terminal_map(spec), found), len(own))

    def issues(self, top, spec):
        """What the live check says, apart from the contacts that gates wait for."""
        state = editor.snapshot(top, spec)
        return state, {v.rule: v for v in state.report(True) if v.rule not in state.process.completion_rules}

    def test_before_the_well(self):
        """A bare PMOS is unfinished, not shorted. The marks name what is missing."""
        top, spec = self.design("nand", well=False, taps=False)
        state, found = self.issues(top, spec)
        self.assertNotIn("SHORT", found)
        self.assertNotIn("MISSING", found)
        self.assertIn("GA.BG", found)
        opens = {v.nets: v.message for v in state.report(True) if v.rule == "OPEN"}
        self.assertIn("no N well for ", opens["VDD",])
        self.assertIn("no P+ tap for ", opens["GND",])

    def test_well_is_not_a_device_change(self):
        top, spec = self.design("nand", well=False)
        before = editor.snapshot(top, spec)
        plain.layer(top, "WN").insert(pya.DBox(-11, 15.5, 23, 47))
        after = editor.snapshot(top, spec)
        self.assertEqual(after.violations_since(before), [])
        self.assertEqual(after.report(True), [])
        # A well that also covers the NMOS turns them into something else.
        plain.layer(top, "WN").insert(pya.DBox(-11, -15, 23, 47))
        wrong = editor.snapshot(top, spec)
        self.assertTrue(any(v.blocking for v in wrong.violations_since(after)))

    def test_hover_beside_a_bare_pmos(self):
        """The live check sees only the surroundings, but whole devices in them."""
        top, spec = self.design("inv", well=False, taps=True)
        state = editor.snapshot(top, spec)
        dbu = top.layout().dbu

        def shorts(layer, *box):
            return state.device_shorts(layer, pya.Region(pya.DBox(*box).to_itype(dbu)))

        ap = pya.Region(top.begin_shapes_rec(top.layout().layer(*editor.LAYERS["AP"]))).bbox().to_dtype(dbu)
        corner = ap.left, ap.top
        # Far from its gate and its contacts, and around the whole device.
        self.assertEqual(shorts("GC", corner[0] - 1, corner[1] - .3, corner[0] + .3, corner[1] + 1), [])
        self.assertEqual(shorts("WN", -11, 15.5, 11, 47), [])
        # Only one side of the device in the well.
        self.assertEqual([v.rule for v in shorts("WN", -11, 15.5, 0, 47)][:1], ["SHORT"])

    def test_well_that_cuts_the_device(self):
        """Half in the well is judged like in the deck. The rest is a tie to the substrate."""
        top, spec = self.design("inv", well=False)
        plain.layer(top, "WN").insert(pya.DBox(-11, 15.5, 0, 47))
        self.assertIn("SHORT", self.issues(top, spec)[1])

    def test_poly_over_a_tap(self):
        """A tap that a gate runs into is still a tap, so a wrong net on it is a short."""
        top, spec = self.design("inv")
        x, y = 40, 0
        library, layout = schematic._library(), top.layout()
        tap = layout.add_pcell_variant(library, library.layout().pcell_id("cont_p"), {})
        top.insert(pya.CellInstArray(tap, plain.at(x, y, layout.dbu)))
        plain.layer(top, "M1").insert(pya.DPath([pya.DPoint(10, 9), pya.DPoint(x, 9), pya.DPoint(x, y)], 1.8, .9, .9))
        self.assertIn("SHORT", self.issues(top, spec)[1])
        plain.layer(top, "GC").insert(pya.DBox(x - 1, y - 4, x - .7, y + 4))
        self.assertIn("SHORT", self.issues(top, spec)[1])

    def test_other_size_is_not_the_device(self):
        top, spec = self.design("inv", wires=False)
        uid = schematic._uid("M2", 0)
        schematic._instances(top, spec)[uid].change_pcell_parameter("w", 5.0)
        with self.assertRaisesRegex(ValueError, "M2: missing or mismatched"):
            schematic.anchors(top, spec)
        found = explain_layout.Terminals(top, spec)
        self.assertEqual([(f.kind, f.label) for f in found.faults], [("stale", "M2")])

    def test_other_sizes_are_named_whatever_else_is_wrong(self):
        """Changed outside of the dock, so that no mark says it. Each row is the same as with the mark."""
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)
        def delete(name):
            return lambda top, bound: bound[schematic._uid(name, 0)].delete()
        def cut(top, bound):
            for shape in list(plain.layer(top, "M1").each()):
                if shape.is_path() and any(p == pya.Point(20000, 9000) for p in shape.path.each_point()):
                    shape.delete()
        def bridge(top, bound):
            plain.layer(top, "M1").insert(pya.DPath([pya.DPoint(-10, 9), pya.DPoint(-10, -10), pya.DPoint(-2, -10)],
                                                    1.8, .9, .9))
        for name, change, sizes, rows in (
                ("missing", delete("M1"), [("M2", "w", 6.0)], ["素子がない (M1)", "M2 の W (回路図 3.4、実際 6)"]),
                ("split", cut, [("M2", "w", 6.0)], ["分離 (Y)", "M2 の W (回路図 3.4、実際 6)"]),
                ("short", bridge, [("M7", "l", 2.0)], ["短絡 (A, GND)", "M7 の L (回路図 1、実際 2)"]),
                ("both", lambda *_: None, [("M2", "w", 6.0), ("M2", "l", 2.0)],
                 ["M2 の W (回路図 3.4、実際 6, L: 回路図 1、実際 2)"])):
            with self.subTest(name):
                top, spec = self.design("nand")
                bound = schematic._instances(top, spec)
                for device, key, value in sizes:
                    bound[schematic._uid(device, 0)].change_pcell_parameter(key, value)
                change(top, bound)
                found, _ = explain.connections(top, spec)
                self.assertEqual([explain.row(p) for p in found], rows)
                self.assertTrue(all(p.sizes for p in found if p.kind == "size"))

    def test_a_device_of_another_form_stays_unexplained(self):
        """A shape of the cell that no size of the PDK gives has no W to compare."""
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)
        top, spec = self.design("inv")
        inst = schematic._instances(top, spec)[schematic._uid("M2", 0)]
        copy = top.layout().create_cell(inst.cell.name)
        for index in top.layout().layer_indexes():
            copy.shapes(index).insert(pya.Region(inst.cell.begin_shapes_rec(index)))
        copy.shapes(top.layout().layer(*editor.LAYERS["GC"])).insert(pya.DBox(-.5, 2, -.2, 5))
        copy.shapes(top.layout().layer(*editor.LAYERS["M1"])).insert(pya.DBox(1, 1, 5, 5))
        inst.cell_index = copy.cell_index()
        found, _ = explain.connections(top, spec)
        self.assertIn("回路図と違う素子 (M2)", [explain.row(p) for p in found])

    def test_damaged_layout_is_explained(self):
        top, spec = self.design("nand")
        whole = explain_layout.Terminals(top, spec)
        self.assertEqual(whole.faults, [])
        self.assertEqual(terminals(whole.anchors), terminals(schematic.anchors(top, spec)))
        ed = SimpleNamespace(top=top, project=spec, parent=None)
        rebuild.remember(ed)
        digest = schematic._binding_digest(top, spec)
        schematic._instances(top, spec)[schematic._uid("M2", 0)].delete()
        # An export puts the same form back to compute what the file belongs to.
        self.assertEqual(rebuild.complete(ed)[0], digest)
        found = explain_layout.Terminals(top, spec)
        self.assertEqual([(f.kind, f.label) for f in found.faults], [("missing", "M2")])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PlainMos)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Plain MOS checks failed")
