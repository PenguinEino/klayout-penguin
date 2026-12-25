# SPDX-License-Identifier: GPL-3.0-or-later
"""Run in the TR-1um environment and retain the orientation fixture and both streams.

    export QT_QPA_PLATFORM=offscreen PENGUIN_RESULTS="$(mktemp -d)"
    PENGUIN_HOME="$PENGUIN_RESULTS/home" ./penguin/run -nc -z -r "$PWD/penguin/tests/test_schematic_eco.py"
"""
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "python"), str(root / "xschem")]
import examples
from penguin import eco, schematic as sch, staging

pya = sch.pya


@unittest.skipUnless(os.environ.get("PDK") == "TR-1um" and hasattr(pya, "Application"),
                     "Requires TR-1um PCell library in KLayout")
class TestChanges(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="penguin-eco-")
        self.addCleanup(work.cleanup)
        self.dir = Path(work.name)
        self.paths = {k: Path(v) for k, v in examples.make(work.name).items()}

    def open(self, name):
        self.file = self.paths[name]
        self.ly = pya.Layout()
        self.current = sch.read(self.file)
        self.top = self.ly.create_cell(self.current["cell"])
        sch.apply(self.top, self.current)
        self.wires = self.top.shapes(self.ly.layer(20, 0))
        self.wires.insert(pya.Box(-200, -200, 300, 300))
        self.original = self.file.read_text()

    def update(self, updated, kinds=None, aliases=None):
        edits = eco.diff(self.current, updated, aliases)
        selected = [c.id for c in edits if kinds is None or c.kind in kinds]
        self.current = eco.apply(self.top, self.current, updated, selected, aliases)
        sch.anchors(self.top, self.current)
        self.assertEqual(self.wires.size(), 1)
        if kinds is None:
            self.assertEqual(self.current, updated)

    def test_rename_and_partial_review(self):
        # Give the editable pair a distinct basename: the library INV_X1.sym
        # still declares Y, and wins Xschem lookup even beside a local copy.
        source = self.dir / "LocalInv.sch"
        source.write_bytes(self.paths["inv"].read_bytes())
        self.paths["inv"] = source
        symbol = source.with_suffix(".sym")
        lib = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
        symbol.write_bytes((lib / "INV_X1.sym").read_bytes())
        self.open("inv")
        pose = pya.Trans(1, True, 90000, 45000)
        before = sch._instances(self.top, self.current)
        before["pg1:M7:0"].trans = pose
        self.file.write_text(self.original.replace("name=M7 ", "name=M8 ").replace("10.2u", "13.6u")
                             .replace("name=p1 ", "name=p10 ").replace("lab=Y", "lab=OUT"))
        # A mismatched local symbol can also trigger Xschem ERC itself.
        with self.assertRaisesRegex(ValueError, r"Xschem failed \(10\)|\.subckt ports"):
            sch.read(self.file)
        symbol.write_text(symbol.read_text().replace("name=Y ", "name=OUT ").replace("{Y}", "{OUT}"))
        updated = sch.read(self.file)
        self.assertEqual(updated["spice"].splitlines()[0], ".subckt LocalInv VDD A OUT GND")
        self.assertTrue(sch.stale(self.current))
        self.assertEqual(eco.rename_candidates(self.current, updated)[("LocalInv", "M7")], ["M8"])
        mapping = {("LocalInv", "M7"): "M8", ("LocalInv", "p1"): "p10"}
        self.assertEqual({c.kind for c in eco.diff(self.current, updated, mapping)},
                         {"rename", "parameters", "port", "pin"})
        self.update(updated, {"rename"}, mapping)
        self.assertTrue(self.current["pending"])
        self.assertFalse(sch.stale(self.current))
        self.assertEqual(sch._instances(self.top, self.current)["pg1:M8:0"].trans, pose)
        self.assertIn("pg1:p10:port", sch._ports(self.top, self.current))
        self.assertIn("Y", sch.nets(self.current))
        self.update(updated, {"pin", "port"})
        self.assertEqual({c.kind for c in eco.diff(self.current, updated)}, {"parameters"})
        sidecar = self.dir / "partial.json"
        sch.save(sidecar, self.current)
        self.current = sch.load(sidecar)
        self.update(updated)
        self.assertEqual(sch._instances(self.top, self.current)["pg1:M8:0"].trans, pose)

    def test_header_integrity(self):
        source = self.paths["inv"]
        original = sch.read(source)
        self.assertTrue(Path(original["header_symbol"]).samefile(
            Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell/INV_X1.sym"))
        self.assertIn(original["header_symbol"], original["symbols"])
        # This real .sch keeps the library symbol. Xschem returns success,
        # but exports the old formal names while assigning OUT and VPWR.
        source.write_text(source.read_text().replace("lab=Y", "lab=OUT").replace("lab=VDD", "lab=VPWR"))
        with self.assertRaisesRegex(ValueError, r"\.subckt ports .*Y.*OUT"):
            sch.read(source)
        local = self.dir / "Header.sch"
        local.write_bytes(source.read_bytes())
        no_symbol = sch.read(local)
        self.assertFalse(sch.stale(no_symbol))
        symbol = local.with_suffix(".sym")
        text = Path(original["header_symbol"]).read_text().replace("name=Y ", "name=OUT ").replace("name=VDD ", "name=VPWR ")
        target = self.dir / "user-library.sym"
        target.write_text(text)
        symbol.symlink_to(target)
        self.assertTrue(sch.stale(no_symbol))
        fresh = sch.read(local)
        self.assertFalse(sch.stale(fresh))
        self.assertEqual(fresh["spice"].splitlines()[0], ".subckt Header VPWR A OUT GND")
        real_run = subprocess.run

        def race(*args, **kwargs):
            result = real_run(*args, **kwargs)
            saves.append("\n")
            symbol.write_text(text + "".join(saves[:last]))
            return result

        # Without an end to the changes there is no result. After one change it belongs to the new file.
        saves, last = [], None
        with patch.object(sch.subprocess, "run", side_effect=race):
            with self.assertRaisesRegex(ValueError, "途中で回路図が変わりました|changed during export"):
                sch.read(local)
        saves, last = [], 1
        with patch.object(sch.subprocess, "run", side_effect=race):
            self.assertFalse(sch.stale(sch.read(local)))
        self.assertTrue(sch.stale(fresh))
        symbol.unlink()
        self.assertTrue(sch.stale(fresh))
        self.assertFalse(sch.stale(no_symbol))

    def test_positional_mapping(self):
        lib = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
        lines = (lib / "INV_X1.sym").read_text().splitlines()
        pins = [i for i, line in enumerate(lines) if line.startswith("B 5 ")]
        lines[pins[1]], lines[pins[2]] = lines[pins[2]], lines[pins[1]]
        symbol = self.dir / "Ordered.sym"
        symbol.write_text("\n".join(lines) + "\n")
        symbol.with_suffix(".sch").write_bytes(self.paths["inv"].read_bytes())
        top = self.paths["hierarchy"]
        top.write_text(top.read_text().replace("INV_X1.sym", str(symbol)))
        valid = sch.read(top)
        self.assertIn(".subckt Ordered VDD Y A GND", valid["spice"])
        self.assertIn("x1 VDD MID A GND Ordered", valid["spice"])
        self.assertIn("x2 VDD Y MID GND Ordered", valid["spice"])
        sch.validate_reference(valid)
        for before, after in (("x1 VDD MID A", "x1 VDD A MID"), ("MM7 Y A", "MM7 A Y")):
            invalid = dict(valid, spice=valid["spice"].replace(before, after))
            with self.assertRaisesRegex(ValueError, "terminal order"):
                sch.validate_reference(invalid)

    def test_modify_units(self):
        self.open("inv")
        self.assertFalse(any(staging.staged(i) for i in self.top.each_inst()))
        spec = deepcopy(self.current)
        d = spec["devices"][0]
        d.update(m=3, rotation=1, mirror=True)
        self.update(spec)
        self.assertEqual(len(list(self.top.each_inst())), 4)
        self.assertEqual({uid for uid, i in sch._instances(self.top, spec).items() if staging.staged(i)},
                         {"pg1:M7:1", "pg1:M7:2"})
        inst = sch._instances(self.top, self.current)["pg1:M7:0"]
        self.assertEqual(inst.trans.rot, sch._orientation(d).rot)
        self.update(sch.read(self.file))
        self.assertEqual(len(list(self.top.each_inst())), 2)
        self.assertFalse(any(staging.staged(i) for i in self.top.each_inst()))

    def test_stage_collision(self):
        self.open("inv")
        first, second = sch._instances(self.top, self.current).values()
        second.set_property(staging.STAGE, "designer data")
        with self.assertRaisesRegex(ValueError, "already in use"):
            staging.stage(self.top, self.current)
        self.assertIsNone(first.property(staging.STAGE))
        self.assertEqual(second.property(staging.STAGE), "designer data")

    def test_ambiguous(self):
        self.open("mirror")
        self.file.write_text(self.original.replace("name=M1 ", "name=M3 ").replace("name=M2 ", "name=M4 "))
        incoming = sch.read(self.file)
        aliases = eco.rename_candidates(self.current, incoming)
        key = (self.current["cell"], "M1")
        self.assertEqual(aliases[key], ["M3", "M4"])
        self.assertEqual({c.kind for c in eco.diff(self.current, incoming)}, {"add", "remove"})
        before = sch.anchors(self.top, self.current)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.update(incoming, aliases={k: "M3" for k in aliases})
        with self.assertRaisesRegex(ValueError, "out of date"):
            eco.apply(self.top, self.current, incoming, ["absent"])
        self.assertEqual(before, sch.anchors(self.top, self.current))
        self.update(incoming)
        self.assertEqual({sch.instance_name(i) for i in self.top.each_inst()}, {"M3", "M4"})

    def test_stale_before_commit(self):
        self.open("inv")
        incoming = sch.read(self.file)
        self.file.write_text(self.original + "\n")
        before = sch.anchors(self.top, self.current)
        with self.assertRaisesRegex(ValueError, "latest"):
            self.update(incoming)
        self.assertEqual(before, sch.anchors(self.top, self.current))

    def test_symbol_orientations(self):
        """Use Xschem pin coordinates and a separate raw netlist as the oracle."""
        work = self.dir
        if os.environ.get("PENGUIN_RESULTS"):
            work = Path(tempfile.mkdtemp(prefix="orientations-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
        home = self.dir / "home"
        home.mkdir()
        profile = patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"))
        profile.start()
        self.addCleanup(profile.stop)
        sheet = work / "Orientations.sch"
        origins = {f"x{i}": (350 * (i % 4) - 620, 370 * (i // 4) - 240) for i in range(8)}
        sheet.write_text(examples._HEADER + "".join(
            f"C {{INV_X1.sym}} {x} {y} {i % 4} {i // 4} {{name={name}}}\n"
            for i, (name, (x, y)) in enumerate(origins.items())))
        # Query the symbol graphics directly before adding a label to each
        # measured pin. This step does not use Penguin's Tcl exporter.
        script = """
            set f [open pins.tsv w]
            foreach row [split [xschem instance_list] "\\n"] {
                if {![llength $row]} continue
                set id [lindex $row 0]
                foreach pin {A Y VDD GND} {
                    lassign [xschem instance_pin_coord $id name $pin] _ x y
                    puts $f "$id $pin $x $y"
                }
            }
            close $f
        """
        subprocess.run(["xschem", "-x", "-q", "--command", script, str(sheet)],
                       cwd=work, check=True, timeout=15)
        offsets = {name: {} for name in origins}
        nets = {name: {} for name in origins}
        with sheet.open("a") as f:
            for i, row in enumerate((work / "pins.tsv").read_text().splitlines()):
                name, pin, x, y = row.split()
                x, y = int(float(x)), int(float(y))
                ox, oy = origins[name]
                offsets[name][pin] = pya.Vector(x - ox, oy - y)  # layout Y points up
                net = nets[name][pin] = pin if pin == "GND" else f"{pin}_{name}"
                symbol = "lab_pin" if pin == "GND" and name != "x0" else "iopin"
                f.write(f"C {{devices/{symbol}.sym}} {x} {y} 0 0 {{name=p{i} lab={net}}}\n")
        self.assertEqual(len({tuple(p.values()) for p in offsets.values()}), 8)
        subprocess.run(["xschem", "-x", "-q", "-n", "-s", "-o", str(work),
                        "--tcl", "set lvs_netlist 1", str(sheet)], cwd=work, check=True, timeout=15)
        rows = [line.split() for line in sheet.with_suffix(".spice").read_text().splitlines()]
        formals = next(r[2:] for r in rows if r[:2] == [".subckt", "INV_X1"])
        self.assertCountEqual(formals, ["A", "Y", "VDD", "GND"])
        calls = {r[0]: dict(zip(formals, r[1:-1], strict=True)) for r in rows if r and r[0] in origins}
        self.assertEqual(calls, nets)

        project = sch.read(sheet)
        self.assertEqual({b["name"]: b["pins"] for b in project["blocks"]}, calls)
        ly = pya.Layout()
        top = ly.create_cell(project["cell"])
        sch.apply(top, project)
        local = sch.anchors(ly.cell("INV_X1"), sch.children(project)[0])
        # The port order of the standalone layout need not match @pinlist.
        expected = {f"port.{pin}": pin for pin in formals}
        for row in rows:
            if row and row[0] in ("MM2", "MM7"):
                for pin, net in zip(("D", "G", "S", "BG"), row[1:5], strict=True):
                    expected[f"{row[0][1:]}.{pin}"] = net
        self.assertEqual(len(expected), 12)
        self.assertEqual({label: net for net, _, _, label, _ in local}, expected)

        def check(cell, restored):
            terms = {label: (net, layer, pt) for net, layer, pt, label, _ in sch.anchors(cell, restored)}
            units = sch._instances(cell, restored)
            self.assertEqual(len(units), 8)
            for name, pins in offsets.items():
                # Compare all four asymmetric offsets to Xschem's unrotated x0.
                trans = units[f"pg1:{name}:block"].trans
                for pin in formals:
                    actual = trans * offsets["x0"][pin]
                    self.assertEqual((actual.x, actual.y), (pins[pin].x, pins[pin].y), (name, pin))
                for formal, layer, point, label, _ in local:
                    self.assertEqual(terms[f"{name}/{label}"], (calls[name][formal], layer, trans * point))

        check(top, project)
        for ext in ("gds", "oas"):
            path = sheet.with_suffix("." + ext)
            top.write(str(path))
            sidecar = Path(str(path) + ".penguin.json")
            sch.save(sidecar, project, top)
            copy = pya.Layout()
            copy.read(str(path))
            cell = copy.top_cell()
            restored = sch.load(sidecar, cell)
            self.assertEqual(restored, project)
            check(cell, restored)
        print("8 Xschem poses, 32 measured pins and 96 layout anchors · import / GDS / OASIS PASS", work)

    def test_repeated_child(self):
        lib = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
        sym = self.dir / "LocalInv.sym"
        sym.write_text((lib / "INV_X1.sym").read_text())
        child = sym.with_suffix(".sch")
        child.write_text(self.paths["inv"].read_text())
        top = self.paths["hierarchy"]
        top.write_text(top.read_text().replace("INV_X1.sym", str(sym)))
        self.open("hierarchy")
        child.write_text(child.read_text().replace("10.2u", "13.6u"))
        updated = sch.read(top)
        self.assertEqual([(c.kind, c.cell) for c in eco.diff(self.current, updated)], [("parameters", "LocalInv")])
        self.update(updated, set())
        self.assertEqual(len(self.current["pending"]), 1)
        self.update(updated)
        self.assertEqual(len({i.cell_index for i in self.top.each_inst()}), 1)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
    if not result.wasSuccessful():
        raise RuntimeError("ECO integration tests failed")
