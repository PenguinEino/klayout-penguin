# SPDX-License-Identifier: GPL-3.0-or-later
"""A beginner draws circuits with resistors, a capacitor, protection diodes and a pad, and signs them off.

One circuit is one test, so several KLayouts share them. See rough_hand.py for the hand.
"""
# penguin: default mode
# penguin: default devices
from collections import Counter
from pathlib import Path
import sys
import time
import unittest

import pya
from penguin import submission

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import examples, panel
from rough_hand import RoughHand

D = pya.DPoint


class Passive(RoughHand):
    # What the mask check finds in any cell of this kind that is not in a chip frame yet, by rule.
    outside_frame = {}

    def source(self):
        return examples.make_small(self.folder / "schematic")[self.example]

    def finish(self):
        """The usual signoff, then the check that the shuttle does before it takes a design."""
        super().finish()
        panel.buttons["Submission check"].click()  # It takes the folder of the last verification.
        end = time.monotonic() + 120
        while panel.job and time.monotonic() < end:
            self.pause(.05)
        report = panel.report
        self.assertTrue(report and "submission" in report, panel.status.text)
        self.shot("submission")
        extra = report["submission"]
        print("Submission", report["drc_count"], report["lvs_match"], extra["mask_count"], panel.status.text, flush=True)
        database = pya.ReportDatabase("")
        database.load(str(Path(report["directory"]) / "mask.lyrdb"))
        rules = Counter(database.category_by_id(item.category_id()).name().split(":")[0] for item in database.each_item())
        self.assertEqual((report["drc_count"], report["lvs_match"], rules, extra["mask_count"]),
                         (0, True, self.outside_frame, sum(self.outside_frame.values())), report["directory"])
        self.assertEqual(submission.passed(report), not self.outside_frame, extra["checks"])


class LowPass(Passive):
    example = "lowpass"

    def test_draw(self):
        at = self.at
        self.zoom(-75, -110, 115, 70)
        self.carry(R1=(0, 0), C1=(60, 0), D1=(10, 18))
        self.ports(IN=(-28, 0), OUT=(30, 34), GND=(22, -30))
        self.zoom(-40, -45, 95, 50)
        self.shot("placed")
        plate = at("C1.1")
        self.wire(at("port.IN"), at("R1.PLUS"))
        self.wire(at("R1.MINUS"), (at("R1.MINUS").x, at("port.OUT").y), (plate.x, at("port.OUT").y), plate)
        self.wire(at("D1.MINUS"), (at("D1.MINUS").x, at("port.OUT").y))
        self.wire(at("D1.PLUS"), (at("D1.PLUS").x, at("C1.3").y), at("C1.3"))
        self.wire(at("port.GND"), (at("port.GND").x, at("C1.3").y), at("C1.2"))
        self.shot("wired")
        self.assertFalse(self.open_nets())
        self.finish()


class Amplifier(Passive):
    example = "amplifier"

    def test_draw(self):
        at = self.at
        self.zoom(-110, -120, 130, 100)
        self.carry(M1=(0, 0), R1=(0, 50, "R", "R", "R"), D1=(-28, 6))
        self.ports(IN=(-45, 14), OUT=(24, 12), VDD=(0, 88), GND=(0, -20))
        self.zoom(-60, -30, 60, 95)
        self.shot("placed")
        self.zoom(-50, -28, 32, 38)
        gates = [at("M1.G"), at("M1.G[1]")]
        top = self.unit("M1").dbbox().top
        self.rect((gates[0].x - 6, top + 1.5), (gates[1].x + .5, top + 4.5), "GC")
        for g in gates:
            self.wire(g, (g.x, top + 3), layer="GC")
        contact = self.cell("cont_g", gates[0].x - 4, top + 3)
        self.wire(at("port.IN"), (at("D1.MINUS").x, at("port.IN").y), at("D1.MINUS"))
        self.wire(at("D1.MINUS"), (contact.x, at("D1.MINUS").y), contact)
        self.wire(at("D1.PLUS"), (at("D1.PLUS").x, -12), (at("M1.S[1]").x, -12), at("M1.S[1]"))
        self.wire(at("M1.S"), (at("M1.S").x, -12))
        self.wire(at("port.GND"), (at("port.GND").x, -12))
        self.zoom(-60, -30, 60, 95)
        self.wire(at("M1.D"), at("R1.MINUS"))
        self.wire(at("port.OUT"), (at("M1.D").x, at("port.OUT").y))
        self.wire(at("port.VDD"), at("R1.PLUS"))
        self.wire(at("R1.SUB"), (at("R1.SUB").x, at("port.VDD").y - 6), (at("port.VDD").x, at("port.VDD").y - 6))
        self.shot("wired")
        self.assertFalse(self.open_nets())
        self.finish()


class Input(Passive):
    example = "input"
    # The deck knows a pad only inside of the scribe line. Outside, its via counts as one that is not 1.4 µm wide.
    outside_frame = {"ERR08": 4}

    def test_draw(self):
        at = self.at
        self.zoom(-165, -125, 185, 110)
        self.carry(D1=(-20, -15), D2=(-20, 20), R1=(12, 0), M1=(50, -15), M2=(50, 22))
        self.ports(PAD=(-40, 40), Y=(75, 4), VDD=(20, 48), GND=(20, -38))
        self.zoom(-160, -70, 85, 70)
        self.shot("placed")
        pad = D(-100, 0)
        for layer, half in (("PO", 40), ("M1", 48), ("V1", 31), ("M2", 48)):
            self.rect((pad.x - half, pad.y - half), (pad.x + half, pad.y + half), layer)
            if layer == "M1":
                self.ports(PAD=(pad.x, pad.y))  # A via needs metal with a net.
        lead = pad.x + 66
        self.rect((pad.x + 38, -21), (lead, 21), "M1")  # 40 µm wide for the first 14 µm.
        self.shot("pad")
        self.zoom(28, -30, 72, 50)
        self.shift("M2", at("M1.G").x - at("M2.G").x, 0)
        g, middle = at("M1.G"), 2
        self.wire(g, at("M2.G"), layer="GC")
        self.rect((g.x - 3, middle - 1.3), (g.x, middle + 1.3), "GC")
        contact = self.cell("cont_g", g.x - 1.7, middle)
        p = self.unit("M2").dbbox()
        self.zoom(25, -30, 75, 50)
        self.rect((p.left - 14, p.bottom - 7), (p.right + 7, p.top + 7), "WN")
        well = self.cell("cont_n", p.left - 5, p.center().y)
        self.wire(at("M2.D"), at("M1.D"))
        self.wire(at("M2.S"), well)
        self.zoom(-62, -45, 82, 55)
        x = at("D1.MINUS").x
        self.wire(at("D2.PLUS"), at("D1.MINUS"))
        self.wire((lead - 2, 0), at("R1.PLUS"))
        self.wire(at("R1.MINUS"), (contact.x - 8, at("R1.MINUS").y), (contact.x - 8, contact.y), contact)
        self.wire(at("port.Y"), (at("M1.D").x, at("port.Y").y))
        vdd, ground = at("port.VDD"), at("port.GND")
        self.wire(at("D2.MINUS"), (at("D2.MINUS").x, vdd.y), (at("M2.S").x, vdd.y), at("M2.S"))
        self.wire(at("D1.PLUS"), (at("D1.PLUS").x, ground.y), (at("M1.S").x, ground.y), at("M1.S"))
        self.shot("wired")
        self.assertFalse(self.open_nets())
        self.finish()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Drawing passives with a rough hand failed")
