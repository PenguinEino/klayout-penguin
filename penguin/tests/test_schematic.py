# SPDX-License-Identifier: GPL-3.0-or-later
"""Run in the TR-1um Nix shell with klayout -zz -r penguin/tests/test_schematic.py."""
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin import schematic as sch, verify
from penguin import schematic_spice as spice
from penguin.physical import Physical
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inverter_fixture import route_inverter

pya = sch.pya


class UnitTest(unittest.TestCase):
    def test_dimensions(self):
        for s in ("3.4u", "3.4E-6", "3400n"):
            self.assertEqual(sch._microns(s), 3.4)
        for s in ("", "-1u", "4.123u", "W_N", "nan", "1.2+2"):
            with self.assertRaises(ValueError):
                sch._microns(s)

    def test_invalid_export(self):
        for s in ("", "ABORTED", "\n"):
            with self.assertRaises(ValueError):
                list(sch._records(s))

    def test_safe_expression(self):
        self.assertAlmostEqual(spice.number("{2*min(W,4u)}", {"w": "3400n"}), 6.8e-6)
        for s in ("a", "1/0", "__import__('os')", "abs.__class__", "unknown(2)", "1e888"):
            with self.assertRaises(ValueError):
                spice.number(s, {"a": "b", "b": "a"})


@unittest.skipUnless(os.environ.get("PDK") == "TR-1um" and hasattr(pya, "Application"),
                     "Requires TR-1um PCell library in KLayout")
class IntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
        cls.inv = sch.read(cls.source / "INV_X1.sch")

    def setUp(self):
        self.layout = pya.Layout()
        self.top = self.layout.create_cell(self.inv["cell"])
        self.project = deepcopy(self.inv)
        self.work = tempfile.TemporaryDirectory(prefix="penguin-sch-test-")
        self.addCleanup(self.work.cleanup)
        self.dir = Path(self.work.name)

    def test_import(self):
        self.assertEqual(sch.nets(self.project), ["A", "GND", "VDD", "Y"])
        sch.apply(self.top, self.project)
        terms = sch.anchors(self.top, self.project)
        self.assertEqual(len(terms), 12)
        self.assertEqual({label for net, _, _, label, _ in terms if net == "Y"}, {"M7.D", "M2.D", "port.Y"})
        physical = Physical(self.top, terms)
        self.assertEqual({item.rule for item in physical.report(True)}, {"OPEN"})
        self.assertEqual(len(physical.flightlines()), 8)
        for net, layer, point, label, _ in terms:
            self.assertEqual(physical.probe(layer, point), {net}, label)
        for suffix in (".gds", ".oas"):
            stream = str(self.dir / ("test" + suffix))
            self.layout.write(stream)
            ly = pya.Layout()
            ly.read(stream)
            self.assertEqual(sch.anchors(ly.cell("INV_X1"), self.project), terms)

    def test_update(self):
        sch.apply(self.top, self.project)
        temp = self.top.shapes(self.layout.layer(20, 0))
        temp.insert(pya.Box(-100, -100, 100, 100))
        inst = next(i for i in self.top.each_inst() if sch.instance_name(i) == "M7")
        pose = pya.Trans(1, True, 110000, 35000)
        inst.trans = pose
        dev = next(d for d in self.project["devices"] if d["name"] == "M7")
        dev["w"] = 14.0
        self.project["ports"][1]["net"] = "OUT"
        for d in self.project["devices"]:
            d["pins"]["D"] = "OUT"
        sch.apply(self.top, self.project)
        self.assertEqual(temp.size(), 1)
        self.assertEqual(len(list(self.top.each_inst())), 2)
        loc = {label: pt for net, _, pt, label, _ in sch.anchors(self.top, self.project)}
        self.assertEqual(loc["M7.G"], pose * pya.Point(-7000, -11000))
        self.assertIn("port.OUT", loc)
        with self.assertRaises(ValueError):
            route_inverter(self.top, self.project)
        self.project["devices"].remove(dev)
        with self.assertRaisesRegex(ValueError, "removed"):
            sch.apply(self.top, self.project)

    def test_duplicates(self):
        sch.apply(self.top, self.project)
        inst = next(self.top.each_inst())
        duplicate = self.top.insert(pya.CellInstArray(inst.cell_index, pya.Trans(70000, 0)))
        duplicate.set_property(122, inst.property(122))
        with self.assertRaisesRegex(ValueError, "duplicated"):
            sch.anchors(self.top, self.project)

    def test_parallel_array_name_collision(self):
        source = Path(examples.make(self.dir)["mirror"])
        original = source.read_text().replace(" m=1 ", " m=2 ", 1)
        for index in (0, 1):
            source.write_text(original.replace("name=M2 ", f"name=M1[{index}] "))
            with self.assertRaisesRegex(ValueError, "ambiguous parallel unit"):
                sch.read(source)
        source.write_text(original.replace("name=M2 ", "name=M1[2] "))
        project = sch.read(source)
        top = self.layout.create_cell(project["cell"])
        sch.apply(top, project)
        labels = [label for _, _, _, label, _ in sch.anchors(top, project)]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertIn("M1[2].G", labels)
        project["devices"].reverse()
        project["devices"][0]["name"] = "M1[1]"
        before = list(top.each_inst())
        with self.assertRaisesRegex(ValueError, "ambiguous parallel unit"):
            sch.apply(top, project)
        self.assertEqual(before, list(top.each_inst()))

    def test_multiple_and_unnamed(self):
        for name, count in [("AND2_X1", 6), ("INV_X16", 32)]:
            project = sch.read(self.source / (name + ".sch"))
            if name.startswith("AND"):
                self.assertIn("#net1", sch.nets(project))
            top = self.layout.create_cell(name)
            sch.apply(top, project)
            self.assertEqual(len(list(top.each_inst())), count)
            terms = sch.anchors(top, project)
            self.assertEqual(len(terms), 4 * count + len(project["ports"]))
            self.assertEqual({item.rule for item in Physical(top, terms).report(True)}, {"OPEN"})

    def test_standard_cell_library(self):
        for src in sorted(self.source.glob("*.sch")):
            with self.subTest(schematic=src.name):
                project = sch.read(src)
                layout = pya.Layout()
                top = layout.create_cell(project["cell"])
                sch.apply(top, project)
                issues = Physical(top, sch.anchors(top, project)).report(True)
                self.assertFalse({item.rule for item in issues} - {"OPEN"})

    def test_examples(self):
        paths = examples.make(self.dir)
        for kind, path in paths.items():
            with self.subTest(example=kind):
                project = sch.read(path)
                ly = pya.Layout()
                top = ly.create_cell(project["cell"])
                sch.apply(top, project)
                terms = sch.anchors(top, project)
                self.assertFalse({i.rule for i in Physical(top, terms).report(True)} - {"OPEN"})
                if kind == "mirror":
                    self.assertEqual([d["nf"] for d in project["devices"]], [2, 2])
                    self.assertEqual({label for n, _, _, label, _ in terms if n == "GND"},
                                     {"M1.S", "M1.S[1]", "M2.S", "M2.S[1]", "M1.BG", "M2.BG", "port.GND"})
                elif kind in {"array", "hierarchy"}:
                    self.assertEqual(len(sch.children(project)), 1)
                    child = sch.child_project(project, "INV_X1")
                    self.assertIsNotNone(child)
                    self.assertEqual(len(list(top.each_inst())), 2)
                    if kind == "array":
                        self.assertEqual(set(sch.nets(project)), {"A[1]", "A[0]", "Y[1]", "Y[0]", "VDD", "GND"})
                        self.assertIn(("A[0]", "x1[0]/M2.G"), {(n, l) for n, _, _, l, _ in terms})
                    else:
                        self.assertEqual({i.trans.rot for i in top.each_inst()}, {0, 2})
                        self.assertEqual({l for n, _, _, l, _ in terms if n == "MID"},
                                         {"x1/M2.D", "x1/M7.D", "x1/port.Y", "x2/M2.G", "x2/M7.G", "x2/port.A"})
                    route_inverter(ly.cell("INV_X1"), child)
                    inst = next(top.each_inst())
                    inst.transform(pya.Trans(0, 100000))
                    terms = sch.anchors(top, project)
                    sch.apply(top, project)
                    self.assertEqual(terms, sch.anchors(top, project))
                    self.assertFalse(Physical(ly.cell("INV_X1"), sch.anchors(ly.cell("INV_X1"), child)).report(True))
                stream = str(self.dir / f"{kind}.gds")
                sidecar = self.dir / f"{kind}.json"
                sch.save(sidecar, project)
                ly.write(stream)
                copy = pya.Layout()
                copy.read(stream)
                self.assertEqual(sch.anchors(copy.cell(project["cell"]), sch.load(sidecar)), terms)

    def test_scope_and_dependency(self):
        paths = examples.make(self.dir)
        src = Path(paths["hierarchy"])
        sym = self.dir / "LOCAL.sym"
        sym.write_text((self.source / "INV_X1.sym").read_text())
        sub = self.dir / "LOCAL.sch"
        sub.write_text((self.source / "INV_X1.sch").read_text())
        src.write_text(src.read_text().replace("INV_X1.sym", str(sym)))
        project = sch.read(src)
        self.assertFalse(sch.stale(project))
        for file in (sym, sub):
            original = file.read_text()
            file.write_text(original + "\n")
            self.assertTrue(sch.stale(project))
            file.write_text(original)
        # A private node may have the same local name in two sibling cells.
        child = sch.child_project(project, "LOCAL")
        child["devices"][0]["pins"]["G"] = "#net1"
        self.assertIn("x1/#net1", sch.nets(project))
        self.assertIn("x2/#net1", sch.nets(project))
        project["blocks"][0]["pins"].pop("GND")
        with self.assertRaisesRegex(ValueError, "port map"):
            sch.save(self.dir / "bad.json", project)

    def test_scoped_net_names(self):
        source = Path(examples.make(self.dir)["hierarchy"])
        template = source.read_text()
        # A literal slash in a local label must not navigate to a child pin.
        source.write_text(template.replace("lab=MID", "lab=x1/A"))
        project = sch.read(source)
        bridge = sch.Bridge(project)
        self.addCleanup(bridge.close)
        env = dict(os.environ, PENGUIN_BRIDGE=str(bridge._dir),
                   PENGUIN_TCL=str(sch._DIR / "bridge.tcl"))

        def run(command):
            subprocess.run(["xschem", "-x", "-q", "--command",
                            "source $::env(PENGUIN_TCL); " + command, str(source)],
                           env=env, cwd=self.dir, check=True, timeout=15)
        run("xschem select instance p3; ::penguin::update")
        self.assertEqual(bridge.poll(), "x1/A")
        run("xschem select instance x1; xschem descend 1; xschem select instance p1; ::penguin::update")
        self.assertEqual(bridge.poll(), "A")
        bridge.highlight("x1/A")
        run("::penguin::send result [list [xschem get sch_path] [xschem list_hilights all_nets]]")
        result = (bridge._dir / "result").read_text()
        self.assertTrue(result.startswith(". ") and "x1/A" in result, result)

        # The first child now has a private MID. It cannot share its physical
        # owner string with a distinct net literally named x1/MID in the parent.
        symbol = self.dir / "LOCAL.sym"
        symbol.write_text((self.source / "INV_X1.sym").read_text())
        symbol.with_suffix(".sch").write_text(template)
        nested = template.replace("INV_X1.sym", str(symbol), 1)
        source.write_text(nested.replace("lab=MID", "lab=x1/MID"))
        with self.assertRaisesRegex(ValueError, "ambiguous hierarchical net"):
            sch.read(source)
        source.write_text(nested.replace("lab=MID", "lab=x1/LINK"))
        project = sch.read(source)
        self.assertTrue({"x1/MID", "x1/LINK"}.issubset(sch.nets(project)))

    def test_reopen_binding_integrity(self):
        project = sch.read(examples.make(self.dir)["hierarchy"])
        ly = pya.Layout()
        top = ly.create_cell(project["cell"])
        sch.apply(top, project)
        for suffix in ("gds", "oas"):
            with self.subTest(stream=suffix):
                path = self.dir / f"chain.{suffix}"
                sidecar = self.dir / f"chain.{suffix}.json"
                # An ordinary moved placement is accepted on a fresh export.
                next(top.each_inst()).transform(pya.Trans(0, 20000))
                ly.write(str(path))
                sch.save(sidecar, project, top)
                copy = pya.Layout()
                copy.read(str(path))
                reopened = copy.cell(project["cell"])
                self.assertEqual(sch.load(sidecar, reopened), project)
                self.assertNotIn("binding_sha256", project)
                x1, x2 = list(reopened.each_inst())
                a, b = x1.property(122), x2.property(122)
                x1.set_property(122, b)
                x2.set_property(122, a)
                # Even though these are instances of the same child and both
                # names are valid, they do not match the exported positions.
                with self.assertRaisesRegex(ValueError, "bindings differ"):
                    sch.load(sidecar, reopened)
                x1.set_property(122, a)
                x2.set_property(122, b)
                corrupt = deepcopy(project)
                corrupt["blocks"][0]["pins"]["A"] = "Y"
                sch.save(sidecar, corrupt, reopened)
                with self.assertRaisesRegex(ValueError, "blocks disagree"):
                    sch.load(sidecar, reopened)
                corrupt = deepcopy(project)
                sch.children(corrupt)[0]["devices"][0]["pins"]["BG"] = "GND"
                sch.save(sidecar, corrupt, reopened)
                with self.assertRaisesRegex(ValueError, "blocks disagree"):
                    sch.load(sidecar, reopened)

    def test_parameters(self):
        paths = examples.make(self.dir)
        src = Path(paths["mirror"])
        text = src.read_text().replace("w=6.8u", """w="'2*W0'" """).replace("nf=2", "nf=N")
        text += 'C {devices/code_shown.sym} 500 0 0 0 {name=s1 only_toplevel=false value=".param W0=3.4u N=2"}\n'
        src.write_text(text)
        project = sch.read(src)
        self.assertEqual([(d["nf"], d["w"]) for d in project["devices"]], [(2, 6.8), (2, 6.8)])
        self.assertNotIn("W0", project["spice"])
        self.assertEqual(src.read_text(), text)
        src = Path(paths["hierarchy"])
        sym = self.dir / "ParamInv.sym"
        sym.write_text((self.source / "INV_X1.sym").read_text()
                       .replace('template="name=x1"', 'template="name=x1 wn=3.4u"')
                       .replace('@symname"', '@symname wn=@wn"'))
        sym.with_suffix(".sch").write_text((self.source / "INV_X1.sch").read_text()
                                            .replace("w=3.4u", """w="'wn*2'" """))
        src.write_text(src.read_text().replace("INV_X1.sym", str(sym)).replace("name=x1}", "name=x1 wn=4u}"))
        project = sch.read(src)
        self.assertEqual(len(sch.children(project)), 2)
        self.assertEqual([p["devices"][1]["w"] for p in sch.children(project)], [8, 6.8])
        top = self.layout.create_cell(project["cell"])
        sch.apply(top, project)
        self.assertEqual(len({i.cell_index for i in top.each_inst()}), 2)

    def test_stale(self):
        file = self.dir / "test.sch"
        file.write_text((self.source / "INV_X1.sch").read_text())
        project = sch.read(file)
        sidecar = self.dir / "test.json"
        sch.save(sidecar, project)
        self.assertEqual(project, sch.load(sidecar))
        sidecar.write_text(sidecar.read_text().replace('"BG":', '"B":'))
        with self.assertRaisesRegex(ValueError, "pin map"):
            sch.load(sidecar)
        file.write_text(file.read_text().replace("10.2u", "13.6u"))
        self.assertTrue(sch.stale(project))
        with self.assertRaises(ValueError):
            sch.apply(self.top, project)

    def test_moved_kit(self):
        """With Nix a kit has another place after every update, and the old place can be gone."""
        project = sch.read(examples.make(self.dir)["hierarchy"])
        sidecar = self.dir / "moved.json"
        sch.save(sidecar, project)
        kit = Path(os.environ["PDK_ROOT"], "TR-1um")
        moved = sidecar.read_text()
        for place, old in ((kit, "old-root/TR-1um"), (kit.resolve(), "old-source")):
            moved = moved.replace(f"{place}/libs", f"/nix/store/{old}/libs")
        self.assertIn("/nix/store/old", moved)
        self.assertNotIn(str(kit.resolve()), moved)
        sidecar.write_text(moved)
        loaded = sch.load(sidecar)
        self.assertEqual(loaded, project)
        self.assertFalse(sch.stale(loaded))
        sch.authenticate_source(loaded)
        # The new kit has another symbol.
        for sha in sch.children(project)[0]["symbols"].values():
            moved = moved.replace(sha, "0" * 64)
        sidecar.write_text(moved)
        self.assertTrue(sch.stale(sch.load(sidecar)))
        # Somebody's own copy of the kit stays the one that counts.
        own = self.dir / "libs.tech/xschem/MN.sym"
        own.parent.mkdir(parents=True)
        own.touch()
        project["header_symbol"] = str(own)
        sch.save(sidecar, project)
        self.assertEqual(sch.load(sidecar)["header_symbol"], str(own))

    def test_bridge(self):
        bridge = sch.Bridge(self.project)
        self.addCleanup(bridge.close)
        env = dict(os.environ, PENGUIN_BRIDGE=str(bridge._dir),
                   PENGUIN_TCL=str(sch._DIR / "bridge.tcl"))
        def xschem(command):
            subprocess.run(["xschem", "-x", "-q", "--command",
                            "source $::env(PENGUIN_TCL); " + command, self.project["source"]],
                           env=env, cwd=self.dir, timeout=15, check=True)

        def instance(name, other):
            prefix, _, device = name.rpartition("/")
            path = f".{prefix}." if prefix else "."
            for selected in (device, other):
                bridge.highlight_instance(name)
                xschem(
                    '::penguin::update; set f [open selected.txt w]; '
                    'puts $f [list [xschem get sch_path] [lindex [xschem selected_set] 0] '
                    '[file exists [file join $::env(PENGUIN_BRIDGE) to-klayout]]]; close $f; '
                    'xschem unselect_all; ::penguin::update; '
                    f'xschem select instance {selected}; ::penguin::update')
                output = self.dir / "selected.txt"
                self.assertEqual(output.read_text().strip(), f"{path} {device} 0")
                output.unlink()
                self.assertEqual(bridge.poll_instance(), f"{prefix}/{selected}" if prefix else selected)
                self.assertIsNone(bridge.poll_instance())
        xschem("xschem select instance p1; ::penguin::update")
        self.assertEqual(bridge.poll(), "A")
        self.assertIsNone(bridge.poll())
        instance("M2", "M7")
        bridge.highlight("GND")
        xschem("::penguin::send result [xschem list_hilights all_nets]")
        self.assertIn("GND", (bridge._dir / "result").read_text())
        xschem("xschem select wire 0; ::penguin::update")
        self.assertEqual(bridge.poll(), "Y")
        and2 = sch.read(self.source / "AND2_X1.sch")
        bridge = sch.Bridge(and2)
        self.addCleanup(bridge.close)
        env["PENGUIN_BRIDGE"] = str(bridge._dir)
        self.project = and2
        xschem("xschem select wire 0; ::penguin::update")
        self.assertEqual(bridge.poll(), "#net1")
        self.project = sch.read(examples.make(self.dir)["hierarchy"])
        bridge = sch.Bridge(self.project)
        self.addCleanup(bridge.close)
        env["PENGUIN_BRIDGE"] = str(bridge._dir)
        instance("x1/M7", "M2")
        xschem("xschem select instance x1; xschem descend 1; xschem select instance p2; ::penguin::update")
        self.assertEqual(bridge.poll(), "MID")
        bridge.highlight_terminal("x2/M7.G")
        xschem("::penguin::send result [list [xschem get sch_path] [xschem list_hilights all_nets]]")
        result = (bridge._dir / "result").read_text()
        self.assertIn(".x2.", result)
        self.assertIn("A", result)
        xschem("xschem select instance x1; xschem descend 1; ::penguin::probe_pin M7 G; ::penguin::update")
        self.assertEqual(bridge.poll_terminal(), "x1/M7.G")
        xschem("::penguin::probe_pin x2 A; ::penguin::update")
        self.assertEqual(bridge.poll_terminal(), "x2/port.A")
        bridge.reindex(self.inv)
        bridge.highlight_terminal("x2/M7.G")
        self.assertFalse((bridge._dir / "to-xschem").exists())

    def test_inverter_drc_lvs(self):
        sch.apply(self.top, self.project)
        route_inverter(self.top, self.project)
        self.assertFalse(Physical(self.top, sch.anchors(self.top, self.project)).report(True))
        with self.assertRaises(ValueError):
            route_inverter(self.top, self.project)
        result = verify.run(self.top, self.project, self.dir)
        self.assertEqual(result["drc_count"], 0)
        self.assertTrue(result["lvs_match"])
        for key in ("drc_report", "lvs_report", "drc_log", "lvs_log"):
            self.assertTrue(Path(result[key]).is_file())
        # A short plus a subminimum metal width exercise both failure paths.
        self.top.shapes(self.layout.layer(13, 0)).insert(pya.Box(-2000, 0, 2000, 500))
        bad = verify.run(self.top, self.project, self.dir)
        self.assertGreater(bad["drc_count"], 0)
        self.assertFalse(bad["lvs_match"])
        self.assertNotEqual(bad["directory"], result["directory"])

    def test_tr1um_devices(self):
        # Exercise each PDK symbol through Xschem, not a hand-built project dict.
        for kind, attrs, pins in [
                ("DN", "name=D1 model=DN w=3.6u l=3.6u", ["B", "A"]),
                ("DP", "name=D1 model=DP w=3.6u l=3.6u", ["B", "A"]),
                ("CSIO", "name=C1 model=F_CSIO x=28.5u y=28.5u", ["A", "B", "GND"]),
                ("RS", "name=R1 model=F_RS w=4u l=20u", ["A", "B"]),
                ("RR", "name=R1 model=F_RR w=4u l=13u", ["A", "B", "VDD"])]:
            with self.subTest(symbol=kind):
                src = self.dir / f"TEST_{kind}.sch"
                text = "v {xschem version=3.4.7 file_version=1.2}\nG {}\nK {}\nV {}\nS {}\nE {}\n"
                text += f"C {{{kind}.sym}} 0 0 0 0 {{{attrs} m=1}}\n"
                positions = ["0 0", "0 60", "-20 30" if kind == "CSIO" else "20 30"]
                for i, net in enumerate(pins):
                    text += f"C {{devices/iopin.sym}} {positions[i]} 0 0 {{name=p{i} lab={net}}}\n"
                src.write_text(text)
                project = sch.read(src)
                self.assertEqual(src.read_text(), text)
                top = self.layout.create_cell(project["cell"])
                sch.apply(top, project)
                before = Physical(top, sch.anchors(top, project))
                inst = next(top.each_inst())
                inst.transform(pya.Trans(30000, 0))
                terms = sch.anchors(top, project)
                after = Physical(top, terms)
                self.assertFalse(after.violations_since(before, allow_device_moves=True))
                # Move M1 port pads and labels onto generated terminal shapes.
                points = {net: pt for net, _, pt, label, _ in terms if not label.startswith("port.")}
                for layer in ((13, 0), (48, 0)):
                    shapes = top.shapes(self.layout.layer(*layer))
                    for obj in list(shapes.each()):
                        uid = obj.property(122)
                        port = next(p for p in project["ports"] if sch._uid(p["name"], "port") == uid)
                        center = obj.text.trans.disp.to_p() if obj.is_text() else obj.box.center()
                        obj.transform(pya.Trans(points[port["net"]] - center))
                self.assertFalse(Physical(top, sch.anchors(top, project)).report(True))
                result = verify.run(top, project, self.dir)
                self.assertEqual(result["drc_count"], 0)
                self.assertTrue(result["lvs_match"])


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
    if not result.wasSuccessful():
        raise RuntimeError("Schematic integration tests failed")
