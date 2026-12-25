# SPDX-License-Identifier: GPL-3.0-or-later
"""#404 #410 #420 Bare PCells whose transistors share their diffusion, judged by the official DRC and LVS.

The terminals of two transistors with L = 1 µm lie on each other at a distance of 4.00 µm.
"""
# penguin: default devices
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent), str(here.parent / "xschem")]
import audit
import examples
import plain_circuits as plain
import plain_flow
import shards
from penguin import editor, schematic, signoff, verify

ROW = plain.ROW


def nand(top, project, series, parallel, turned, rotate=True):
    """Both NMOS and both PMOS at these distances. A turned PMOS M1 has Y on the side of M7.

    Without ``rotate`` only its wires are the other way round.
    """
    places = dict(M3=(0, 0), M2=(series, 0), M7=(0, ROW), M1=(parallel, ROW))
    ports = dict(A=(-10, 9), B=(12, 9), Y=(20, 19), VDD=(4, 45), GND=(-2, -10))
    with mock.patch.dict(plain.PLACES, NAND2=places), mock.patch.dict(plain.PORTS, NAND2=ports):
        plain.place(top, project)
    names = {label: uid for uid, _, label in schematic._devices(project)}
    unit = schematic._instances(top, project)[names["M1"]]
    if turned and rotate:
        unit.trans = pya.Trans(pya.Trans.R180, unit.trans.disp)
    layout, library = top.layout(), schematic._library()

    def cell(kind, x, y):
        variant = layout.add_pcell_variant(library, library.layout().pcell_id(kind), {})
        top.insert(pya.CellInstArray(variant, plain.at(x, y, layout.dbu)))

    plain.layer(top, "WN").insert(pya.DBox(-11, 15.5, parallel + 11, 47))
    cell("cont_n", 2, 40)
    cell("cont_p", 4, -10)
    for bottom, up, side in ((0, 0, -1), (series, parallel, 1)):
        for box in ((bottom - .5, 2, bottom + .5, 15), (min(bottom, up) - .5, 14, max(bottom, up) + .5, 15), (up - .5, 14, up + .5, ROW - 6),
                    (min(bottom - side * .5, bottom + side * 1.7), 7.7, max(bottom - side * .5, bottom + side * 1.7), 10.3)):
            plain.layer(top, "GC").insert(pya.DBox(*box))
        cell("cont_g", bottom + side * 1.7, 9)
    drain, supply = (parallel - 2, parallel + 2) if turned else (parallel + 2, parallel - 2)
    lines = [[(-10, 9), (-1.7, 9)], [(series + 1.7, 9), (12, 9)], [(-2, 0), (-2, -10), (4, -10)],
             [(2, ROW), (2, 5), (series + 2, 5), (series + 2, 0)], [(2, 19), (20, 19)], [(drain, 19), (drain, ROW)],
             [(-2, ROW), (-2, 40), (supply, 40), (supply, ROW)], [(4, 40), (4, 45)]]
    for points in lines:
        plain.layer(top, "M1").insert(pya.DPath([pya.DPoint(*p) for p in points], 1.8, .9, .9))


def nmos_pair(top, project, places, turned, ports, wires, gates, tap):
    """Two NMOS drawn by hand. gates gives x and the side of the contact for each."""
    with mock.patch.dict(plain.PLACES, {project["cell"]: places}), mock.patch.dict(plain.PORTS, {project["cell"]: ports}):
        plain.place(top, project)
    names = {label: uid for uid, _, label in schematic._devices(project)}
    for name in turned:
        unit = schematic._instances(top, project)[names[name]]
        unit.trans = pya.Trans(pya.Trans.R180, unit.trans.disp)
    layout, library = top.layout(), schematic._library()
    for kind, x, y in [("cont_p", *tap), *(("cont_g", x + side * 1.7, 9) for x, side in gates)]:
        variant = layout.add_pcell_variant(library, library.layout().pcell_id(kind), {})
        top.insert(pya.CellInstArray(variant, plain.at(x, y, layout.dbu)))
    for x, side in gates:
        plain.layer(top, "GC").insert(pya.DBox(x - .5, 2, x + .5, 10.3))
        plain.layer(top, "GC").insert(pya.DBox(min(x - side * .5, x + side * 1.7), 7.7,
                                               max(x - side * .5, x + side * 1.7), 10.3))
    for points in wires:
        plain.layer(top, "M1").insert(pya.DPath([pya.DPoint(*p) for p in points], 1.8, .9, .9))


def trade(top, project, *nets):
    """Exchange two pads together with their labels."""
    ids = {schematic._uid(p["name"], "port"): p["net"] for p in project["ports"]}
    first, second = (uid for uid, net in ids.items() if net in nets)
    other = {first: second, second: first}
    for index in top.layout().layer_indexes():
        for shape in list(top.shapes(index).each()):
            uid = other.get(shape.property(schematic._ID))
            if uid:
                shape.set_property(schematic._ID, uid)
                if shape.is_text():
                    shape.text_string = ids[uid]


def empty(project):
    layout = pya.Layout()
    layout.dbu, layout.technology_name = .001, "TR-1um"
    return layout, layout.create_cell(project["cell"])


def mos_rows(report, cell):
    text = (Path(report["directory"]) / "layout.extracted").read_text()
    return sorted(tuple(schematic.spice.split(row)[0][1:]) for row in schematic.spice._circuits(text)[cell][2])


class SharedDiffusion(unittest.TestCase):
    def judge(self, case, top, project, out):
        """DRC 0 and a match, both of the official LVS and of Penguin."""
        report = verify.run(top, project, out)
        print("CASE", case, report["drc_count"], report["deck_lvs_match"], report["port_error"],
              mos_rows(report, project["cell"]), flush=True)
        self.assertEqual((report["drc_count"], report["deck_lvs_match"]), (0, True))
        self.assertTrue(report["lvs_match"], report["port_error"])
        audit.check(out, case, Path(report["directory"]), verify.revision(top))
        return report

    @shards.split
    def test_nmos(self):
        """Two parallel NMOS that share the drain or the source. Any of them can be turned round, also none."""
        out = Path(tempfile.mkdtemp(prefix="shared-nmos-", dir=os.environ.get("PENGUIN_RESULTS")))
        sheet = examples._Sheet(dict.fromkeys(("A", "B", "Y", "GND"), "iopin"))
        sheet.nmos(0, 0, "M1", "Y", "A", "GND")
        sheet.nmos(260, 0, "M2", "Y", "B", "GND")
        source = sheet.write(out / "Pulldown.sch")
        project = schematic.read(source)
        # The common terminal goes up, the others go down. The tap is at GND.
        up, down = (2, 19), (2, -10)
        wires = [[(-10, 9), (-1.7, 9)], [(5.7, 9), (14, 9)], [(2, 0), up], [(-2, 0), (-2, -10), (6, -10), (6, 0)]]
        for turned, shared in shards.part([(turned, shared) for turned in ([], ["M1"], ["M2"], ["M1", "M2"])
                                           for shared in ("drains", "sources")]):
            case = f"pulldown, {shared} shared, turned {turned}"
            y, gnd = (up, down) if shared == "drains" else (down, up)
            with self.subTest(case):
                _, top = empty(project)
                nmos_pair(top, project, dict(M1=(0, 0), M2=(4, 0)), turned,
                          dict(A=(-10, 9), B=(14, 9), Y=y, GND=gnd), wires, [(0, -1), (4, 1)], gnd)
                report = self.judge(case, top, project, out)
                if turned:
                    continue
                gds = out / f"{shared}.gds"
                verify.write_snapshot(top, gds)
                result = plain_flow.check(source, gds, project["cell"], out / f"plain-{shared}")
                self.assertEqual((result.drc.total(), result.lvs), (0, True), result.log[-1500:])
                if shared != "drains":
                    continue
                # The point of this case: the deck did write one of them the other way round.
                self.assertIn(("GND", "B", "Y", "GND", "NMOS"), mos_rows(report, "Pulldown"))
                for nets in (("Y", "GND"), ("A", "Y"), ("B", "GND")):
                    wrong = top.layout().dup()
                    trade(wrong.cell(project["cell"]), project, *nets)
                    report = verify.run(wrong.cell(project["cell"]), project, out)
                    print("CASE traded", nets, report["deck_lvs_match"], report["port_error"], flush=True)
                    self.assertFalse(report["lvs_match"])

    def test_traded_pads_of_a_stack(self):
        """Without an order of source and drain, only the widths of the transistors tell A from Y."""
        out = Path(tempfile.mkdtemp(prefix="shared-stack-", dir=os.environ.get("PENGUIN_RESULTS")))
        sheet = examples._Sheet(dict.fromkeys(("A", "G", "Y", "GND"), "iopin"))
        sheet.nmos(0, 0, "M1", "A", "G", "MID")
        sheet.nmos(260, 0, "M2", "MID", "G", "Y", width="6.8u")
        sheet._terminal(500, 0, "GND")
        project = schematic.read(sheet.write(out / "Stack.sch"))
        _, top = empty(project)
        nmos_pair(top, project, dict(M2=(0, 0), M1=(12, 0)), [], dict(A=(22, 0), G=(4, 9), Y=(-10, 0), GND=(6, -10)),
                  [[(-1.7, 9), (10.3, 9)], [(-10, 0), (-2, 0)], [(2, 0), (10, 0)], [(14, 0), (22, 0)]],
                  [(0, -1), (12, -1)], (6, -10))
        self.judge("stack", top, project, out)
        trade(top, project, "A", "Y")
        report = verify.run(top, project, out)
        print("CASE stack, traded pads", report["drc_count"], report["deck_lvs_match"], flush=True)
        self.assertFalse(report["lvs_match"])
        # The additional check finds it by itself, whatever the deck says.
        with self.assertRaisesRegex(ValueError, "external pin connections differ"):
            signoff.compare(project, schematic.process.SPICE_TERMINALS, project["spice"],
                            (Path(report["directory"]) / "layout.extracted").read_text())

    @shards.split
    def test_official(self):
        out = Path(tempfile.mkdtemp(prefix="shared-", dir=os.environ.get("PENGUIN_RESULTS")))
        project = schematic.read(examples.make(out / "sch")["nand"])
        for i, (case, passes) in shards.part(enumerate({
                (4, 12, False): True, (3.95, 12, False): False, (4.05, 12, False): False,
                (4, 4, True): True, (4, 3.95, True): False, (4, 4.05, True): False, (4, 12, True): True,
                (4, 4, True, False): True, (4, 12, True, False): True}.items())):
            with self.subTest(case=case):
                layout = pya.Layout()
                layout.dbu, layout.technology_name = .001, "TR-1um"
                top = layout.create_cell(project["cell"])
                nand(top, project, *case)
                local = sorted({f.rule for f in editor.snapshot(top, project).report(True)})
                report = verify.run(top, project, out / str(i))
                print("SHARED", case, local, report["drc_count"], report["deck_lvs_match"], report["port_error"], flush=True)
                self.assertEqual(not report["drc_count"], passes)
                self.assertTrue(report["deck_lvs_match"])
                # #410 The deck writes the source and drain of the turned, shared PMOS the other way round.
                if case[:3] == (4, 4, True):
                    self.assertIn(("VDD", "B", "Y", "VDD", "PMOS"), mos_rows(report, "NAND2"))
                self.assertTrue(report["lvs_match"], report["port_error"])
                if passes:
                    audit.check(out, str(i), Path(report["directory"]), verify.revision(top))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SharedDiffusion)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Shared diffusion failed")
