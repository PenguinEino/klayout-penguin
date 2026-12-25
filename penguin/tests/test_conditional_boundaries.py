# SPDX-License-Identifier: GPL-3.0-or-later
"""Conditional TR-1um rules on synthetic, reopened GDS. Dimensions in nm."""
from collections import Counter
import json
import os
import re
import sys
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_drawing_boundaries import B, compare, well
from penguin.physical import Physical, pya
from test_well_rules import physical


def cases(d):
    wn = ("WN", B(-20000, -20000, 80000, 80000))
    cap = [wn, ("AC", B(0, 0, 30000, 30000))]
    gate = ("GC", B(8000, -2000, 10000, 22000))
    esd = ("ESD", B(-5000, -5000, 30000, 30000))

    def cut(x=0, size=1200):
        return "CO", B(x, 5000, x + size, 5000 + size)

    for active, diode, other in (("AP", "DP", "AN"), ("AN", "DN", "AP")):
        well_mask = [wn] if active == "AP" else []
        body = [*well_mask, (active, B(0, 0, 20000, 20000))]
        yield "GC.E" + active[1], [*body, ("GC", B(8000, -1200-d, 10000, 22000))]
        yield diode + ".W1", [*well_mask, (active, B(0, 0, 3600+d, 10000))]
        yield diode + ".S1", [*body, (active, B(21400+d, 0, 30000, 20000))]
        yield diode + "." + other, [*body, (other, B(22800+d, 0, 30000, 20000))]
        yield diode + "." + active, [*body, (active, B(22800+d, 0, 30000, 20000)),
                                     ("GC", B(25000, -2000, 26000, 22000))]
        yield "GR." + active, [*body, ("GR", B(22800+d, 0, 30000, 20000))]
        protected = [*body, gate, esd]
        yield active + "E." + other, [*protected, (other, B(30000+d, 0, 40000, 20000))]
        yield active + "E.CO", [*protected, cut(22000+d)]
        yield "COE." + active, [*protected, cut(2500+d, 3000)]
    mos = [("AN", B(0, 0, 20000, 20000)), gate, esd]
    yield "COE.W1", [*mos, cut(3000, 3000+d)]
    yield "COE.S1", [*mos, cut(2000, 3000), cut(6600+d, 3000)]
    an = ("AN", B(0, 0, 20000, 20000))
    yield "CO.WB", [wn, an, cut(5000, 1000+d)]
    yield "CO.WD", [an, cut(5000, 1200+d)]
    yield "CO.AD", [an, cut(1200+d)]
    yield "CO.SD", [an, cut(5000), cut(7400+d)]
    yield "CC.W1", [*cap, cut(5000, 1200+d)]
    yield "CO.SC", [*cap, cut(5000), cut(7400+d)]
    yield "CC.AC", [*cap, cut(2900+d)]
    yield "CC.AN", [*cap, ("AN", B(40000, 0, 50000, 20000)), cut(41200+d)]
    yield "M1.SC", [*cap, ("AN", B(40000, 0, 60000+d, 6000)),
                    ("M1", B(40000, 0, 50000, 6000)), cut(44000)]
    yield "CO.GR", [("GR", B(0, 0, 20000, 10000)), cut(800+d, 1000)]
    yield "ERR00", [("PTECT", B(0, 0, 5000, 5000)), ("M1", B(5000+d, 0, 10000, 5000))]
    yield "AR.PW", [*well("R", 0), ("GC", B(2000, 0, 4000+d, 20000))]
    yield "CR.W1", [("AR", B(0, 0, 20000, 10000)), cut(800, 1000+d)]
    yield "CR.AR", [("AR", B(0, 0, 20000, 10000)), cut(800+d, 1000)]
    yield "AR.AN", [("AR", B(0, 0, 20000, 10000)), ("AN", B(24000+d, 0, 30000, 10000))]
    yield "AC.W1", [("AC", B(0, 0, 120000+d, 130000))]
    for code, size, gap in (("PO", 10000, 20000), ("PP", 70000, 64000)):
        yield code + ".W1", [("PO", B(0, 0, size+d, size+5000))]
        yield code + ".S1", [("PO", B(-size, 0, 0, size)), ("PO", B(gap+d, 0, gap+d+size, size))]
    for layer, limit in (("M2", 2000), ("GC", 1200)):
        yield layer + ".S1", [(layer, B(-5000, 0, 0, 12000)), (layer, B(limit+d, 0, 8000, 12000)),
                              (layer, B(-5000, -5000, 8000, 0))]
    yield "V1.CL", [cut(0, 1500), ("V1", B(2900+d, 5000, 4300+d, 6400))]
    yield "GA.BG", [wn, an, ("GC", B(20000+d, 0, 22000, 20000))]
    for code, kind, layer in (("WN.Z1", "R", "AP"), ("WN.Z2", "C", "AP"), ("WN.Z3", "C", "AR")):
        yield code, [*well(kind, 0), (layer, B(80000+d, 0, 90000, 10000))]


def gate_cases(d):
    # Counts distinguish the too-close pair from the uncovered row edge.
    ac = B(0, 0, 30000, 30000)
    ring = pya.Region(ac.enlarged(6000)) - pya.Region(ac.enlarged(2800+d))
    cap = [("WN", ac.enlarged(12000)), ("AC", ac), ("GC", ac.enlarged(1400+d))]
    yield "plate", cap + [("AN", next(ring.each()))], {"AC.AN": 4, "AC.GC": 4} if d else {}
    # Cut a slit through the bottom of a nominal ring. Edge touch closes it.
    ring = pya.Region(ac.enlarged(6000)) - pya.Region(ac.enlarged(2800))
    broken = ring - pya.Region(B(12000, -7000, 18000, -2000))
    bridge = B(12000, -6000, 18000-d, -2800)
    yield "ring", [*cap[:2], ("GC", ac.enlarged(1400)), ("AN", next(broken.each())), ("AN", bridge)], (
        {"AC.R1": 1} if d > 0 else {})
    for gap, height in ((1200, 2400+d), (1200+d, 2350)):
        active = pya.Region(B(0, 0, 20000, 20000)) - pya.Region(B(8000-gap, 14000, 10000+gap, 21000))
        yield f"end-{gap}-{height}", [("AN", next(active.each())), ("GC", B(8000, -3000, 10000, 14000+height))], {
            "GC.E2": int(gap <= 1200 and height < 2400)}
    for layer in ("AN", "AP"):
        body = [("ESD", B(-1000, -1000, 31000, 13000)), (layer, B(0, 0, 24000, 12000)),
                ("GC", B(9000, -3000, 11000, 15000))]
        if layer == "AP":
            body.append(("WN", B(-9000, -9000, 33000, 21000)))
        source = ("CO", B(3000-d, 4500, 6000-d, 7500))
        drain = ("CO", B(18000+d, 4500, 21000+d, 7500))
        count = int(d != 0) + int(d < 0)
        # The new GC is over 3 µm from the active but can still violate
        # the 7 µm drain clearance. The original gate sets the row pitch.
        remote = [*body, ("CO", B(3000, 4500, 6000, 7500)), ("CO", B(18000, 4500, 21000, 7500)),
                  ("GC", B(28000+d, 3000, 30000, 9000))]
        yield layer + "-remote", remote, {"CDE.GC": int(d < 0)}
        # The 5.1 µm support test and 5.2 µm source classification
        # use different inclusivity thresholds. Keep the drain centered.
        for end in (5100, 5200):
            y = end + d
            off_center = [*body, ("CO", B(3000, y, 6000, y+3000)), ("CO", B(18000, 4500, 21000, 7500))]
            expected = {"CDE.GC": 2} if y > 5200 else {"CSE.GC": int(y > 5100)}
            yield f"{layer}-end-{end}", off_center, expected
        yield layer + "-rows", body + [source, drain], {"CSE.GC": count, "CDE.GC": count}
        yield layer + "-missing", body + [source], {"CSE.GC": count, "CDE.GC": 1}


class Conditional(unittest.TestCase):
    def test_gate_sites(self):
        root = Path(tempfile.mkdtemp(prefix="gates-", dir=os.environ["PENGUIN_RESULTS"]))
        print(root, flush=True)
        targets = {"AC.AN", "AC.GC", "AC.R1", "GC.E2", "CDE.GC", "CSE.GC"}
        sites = [(d, *case) for d in (-50, 0, 50) for case in gate_cases(d)]
        pitch = 500000
        shapes = [(layer, shape.moved(i*pitch, 0)) for i, (_, _, group, _) in enumerate(sites)
                  for layer, shape in group]
        compare(root, shapes)
        layout = pya.Layout()
        layout.read(str(root / "input.gds"))
        local = Counter((round(v.box.center().x / pitch), v.rule)
                        for v in Physical(layout.top_cell(), []).report(True) if v.rule in targets)
        official = Counter()
        for item in ET.parse(root / "drc.lyrdb").iter("item"):
            code = item.findtext("category").strip("'").split(":")[0]
            if code in targets:
                marker = item.findtext("values/value")
                x = re.search(r"[(](-?[0-9.]+),", marker)
                self.assertIsNotNone(x, marker)
                official[round(float(x[1])*1000 / pitch), code] += 1
        expected = Counter({(i, code): n for i, (_, _, _, rules) in enumerate(sites)
                            for code, n in rules.items() if n})
        self.assertEqual(official, expected, (official - expected, expected - official))
        self.assertEqual(local, official, (local - official, official - local))
        for d, name, group, rules in sites:
            with self.subTest(delta=d, name=name):
                state = physical(group)
                self.assertFalse(state.new_issues(physical(group + group), True))
                moved = physical([(layer, shape.moved(50, 0)) for layer, shape in group])
                self.assertEqual(Counter(v.rule for v in moved.new_issues(state, True) if v.rule in targets),
                                 +Counter(rules))
                for i, (layer, shape) in enumerate(group):
                    if layer in ("CO", "GC"):
                        before = physical(group[:i] + group[i+1:])
                        preview = before.local_drc({layer: pya.Region(shape)})
                        full = state.new_issues(before, True)
                        self.assertCountEqual([v for v in preview if v.rule in targets],
                                              [v for v in full if v.rule in targets])

    def test_deck(self):
        root = Path(tempfile.mkdtemp(prefix="conditional-", dir=os.environ["PENGUIN_RESULTS"]))
        print(root, flush=True)
        fixed = {"CO.WB", "CO.WD", "CC.W1", "COE.W1", "M1.SC"}
        missed, rejected = [], []
        # Separate test sites by 500 µm. Match markers by location as
        # other sites can legitimately trigger the same rule.
        pitch = 500000
        for d in (-50, 0, 50):
            sites = list(cases(d))
            targets = {rule for rule, _ in sites}
            self.assertEqual(len(targets), len(sites))
            shapes = [(layer, shape.moved(i*pitch, 0)) for i, (_, group) in enumerate(sites)
                      for layer, shape in group]
            out = root / str(d)
            out.mkdir()
            compare(out, shapes)
            layout = pya.Layout()
            layout.read(str(out / "input.gds"))
            local = {(round(v.box.center().x / pitch), v.rule)
                     for v in Physical(layout.top_cell(), []).report(True)}
            official = set()
            for item in ET.parse(out / "drc.lyrdb").iter("item"):
                code = item.findtext("category").strip("'").split(":")[0]
                if code in targets:
                    marker = item.findtext("values/value")
                    x = re.search(r"[(](-?[0-9.]+),", marker)
                    self.assertIsNotNone(x, marker)
                    official.add((round(float(x[1])*1000 / pitch), code))
            (out / "sites.json").write_text(json.dumps([
                dict(x_nm=i*pitch, rule=rule, local=(i, rule) in local, official=(i, rule) in official)
                for i, (rule, _) in enumerate(sites)], indent=2))
            for i, (rule, _) in enumerate(sites):
                with self.subTest(rule=rule, delta=d):
                    actual = (i, rule) in official
                    if ((i, rule) in local) != actual:
                        (missed if actual else rejected).append((rule, d))
                    expected = d != 0 if rule in fixed else d > 0 if rule == "AC.W1" else d < 0
                    self.assertEqual(actual, expected)
        self.assertEqual((missed, rejected), ([], []), f"missed={missed}, false rejects={rejected}")

    def test_neighbor_gate(self):
        root = Path(tempfile.mkdtemp(prefix="neighbor-", dir=os.environ["PENGUIN_RESULTS"]))
        print(root, flush=True)
        gate = B(9000, -2000, 11000, 12000)
        for active, rule in (("AN", "DN.AN"), ("AP", "DP.AP")):
            for remote in (True, False):
                with self.subTest(active=active, remote=remote):
                    shapes = [(active, B(x, 0, x+20000, 10000)) for x in (0, 22000)]
                    if active == "AP":
                        shapes.append(("WN", B(-10000, -10000, 52000, 20000)))
                    for x in ((0, 22000) if remote else (0,)):
                        shapes.extend((k, B(x+8700, 11300, x+11300, 13900)) for k in ("M1", "GC"))
                        shapes.extend([("CO", B(x+9500, 12100, x+10500, 13100)),
                                       ("M1", pya.Text(f"IN{x}", x+10000, 12500))])
                        if x:
                            shapes.append(("GC", gate.moved(x, 0)))
                    before = physical(shapes)
                    after = shapes + [("GC", gate)]
                    out = root / f"{active}-{remote}"
                    out.mkdir()
                    local, official = compare(out, after)
                    preview = before.local_drc({"GC": pya.Region(gate)})
                    delta = physical(after).new_issues(before, True)
                    for codes in (official, local, [v.rule for v in preview], [v.rule for v in delta]):
                        self.assertEqual(codes, [] if remote else [rule])

    def test_classification(self):
        # Move the device edge through WN. Mere overlap does not create WR/WC.
        root = Path(tempfile.mkdtemp(prefix="classes-", dir=os.environ["PENGUIN_RESULTS"]))
        for d in (-50, 0, 50):
            shapes = []
            for x, layer in ((0, "AR"), (200000, "AC")):
                shapes.extend([("WN", B(x, 0, x+80000, 80000)), (layer, B(x+d, 10000, x+30000, 40000)),
                               ("AP", B(x+50000, 10000, x+60000, 20000))])
            # Check both metals at the edge of the same closed scribe ring.
            die = B(-20000, -20000, 300000, 100000)
            ring = pya.Region(die.enlarged(4000)) - pya.Region(die)
            shapes.extend(("SCRB", poly) for poly in ring.each())
            for layer in ("M1", "M2"):
                shapes.extend([(layer, B(294000, 0, 299000, 5000)),
                               (layer, B(304000+d, 0, 310000, 5000))])
            out = root / str(d)
            out.mkdir()
            expected = {"WN.Z1", "WN.Z2"} if d >= 0 else {"M1.SCR", "M2.SCR"}
            for report in compare(out, shapes):
                self.assertEqual({"WN.Z1", "WN.Z2", "M1.SCR", "M2.SCR"}.intersection(report), expected)

    def test_residuals(self):
        for rule, shapes in cases(-50):
            if rule == "AC.W1":
                shapes = dict(cases(50))[rule]
            with self.subTest(rule=rule):
                before = physical(shapes)
                self.assertIn(rule, {v.rule for v in before.report(True)})
                for same in (shapes, shapes + shapes):
                    self.assertNotIn(rule, {v.rule for v in physical(same).new_issues(before, True)})
                moved = physical([(layer, shape.moved(50, 0)) for layer, shape in shapes])
                self.assertIn(rule, {v.rule for v in moved.new_issues(before, True)})

    def test_preview(self):
        for d in (-50, 0, 50):
            for rule, shapes in cases(d):
                layer, shape = shapes[-1]
                if layer not in ("M1", "M2", "GC", "CO", "V1"):
                    continue
                with self.subTest(rule=rule, delta=d):
                    before = physical(shapes[:-1])
                    local = before.local_drc({layer: pya.Region(shape)})
                    full = physical(shapes).new_issues(before, True)
                    self.assertEqual(rule in {v.rule for v in local}, rule in {v.rule for v in full})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Conditional)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Conditional boundary comparison failed")
