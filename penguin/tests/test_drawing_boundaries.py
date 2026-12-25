# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare synthetic, reopened GDS against unmodified stock DRC, one rule at a time."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import sys
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import together
from penguin.physical import Physical, pya
from penguin.tr1um import TR1UM

B, P = pya.Box, pya.Point


def well(kind, x):
    yield "WN", B(x, 0, x + 80000, 80000)
    if kind == "C":
        yield "AC", B(x + 20000, 20000, x + 50000, 50000)
    if kind == "R":
        yield "AR", pya.Polygon([P(x + 20000 + i, 20000 + j) for i, j in (
            (0, 1000), (0, 7000), (1000, 8000), (19000, 8000),
            (20000, 7000), (20000, 1000), (19000, 0), (1000, 0))])


def cases(delta):
    for rule, kinds, limit in (("WN.S2", "RM", 9500), ("WN.S3", "CM", 12000),
                               ("WN.S4", "RC", 9500), ("WN.S5", "RR", 8000),
                               ("WN.S6", "CC", 12000)):
        yield rule, [*well(kinds[0], 0), *well(kinds[1], 80000 + limit + delta)]
    for rule, kind, margin in (("AR.WR", "R", 10000), ("AC.WC", "C", 8000)):
        _, active = well(kind, margin + delta - 20000)
        yield rule, [("WN", B(0, 0, 80000, 80000)), active]
    yield "GA.CX", [*well("C", 0), ("GC", B(-5500, 0, -1500 - delta, 8000))]
    yield "M1.SW", [("M1", B(-12000, 0, 0, 20000)), ("M1", B(2000 + delta, 0, 8000, 20000))]
    yield "M1.S1", [("M1", B(-4000, 0, 0, 12000)), ("M1", B(1400 + delta, 0, 6000, 12000)),
                    ("M1", B(-4000, -4000, 6000, 0))]
    for cut, lower, width in (("CO", "GC", 1000), ("V1", "M2", 1400)):
        yield cut + ".W1", [(cut, B(0, 0, width + delta, width + delta)),
                            (lower, B(-3000, -3000, 5000, 5000)), ("M1", B(-3000, -3000, 5000, 5000))]
    for active in ("AP", "AN"):
        yield "CO." + active, [(active, B(-800 - delta, -5000, 5000, 5000)),
                              ("CO", B(0, 0, 1000, 1000)), ("M1", B(-2000, -2000, 3000, 3000))]
    yield "V1.WP", [("V1", B(0, 0, 60000 + delta, 60000 + delta)), ("PO", B(0, 0, 60000, 60000)),
                    ("M1", B(-16000, -16000, 76000, 76000)), ("M2", B(-16000, -16000, 76000, 76000))]


def write(out, shapes):
    """Save the shapes. The rules that the local check finds in the reopened file."""
    layout = pya.Layout()
    layout.dbu = 0.001
    cell = layout.create_cell("BOUNDARY")
    for layer, shape in shapes:
        spec = TR1UM.labels[layer] if isinstance(shape, pya.Text) else TR1UM.layers[layer]
        cell.shapes(layout.layer(*spec)).insert(shape)
    path = out / "input.gds"
    layout.write(str(path))
    reopened = pya.Layout()
    reopened.read(str(path))
    return [v.rule for v in Physical(reopened.top_cell(), []).report(True)]


def judge(out):
    """The rules that the official deck finds in this file."""
    deck = Path(os.environ["PDK_ROOT"]) / TR1UM.name / TR1UM.drc_deck
    env = os.environ.copy()
    for key in ("DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH", "KLAYOUT_PYTHONPATH"):
        env.pop(key, None)
    with (out / "drc.log").open("wb") as log:
        subprocess.run(["klayout", "-b", "-r", str(deck), "-rd", "input=input.gds",
                        "-rd", "top_cell=BOUNDARY", "-rd", "report=drc.lyrdb"],
                       cwd=out, env=env, check=True, timeout=120, stdout=log, stderr=subprocess.STDOUT)
    db = ET.parse(out / "drc.lyrdb").getroot()
    if db.tag != "report-database" or db.findtext("top-cell") != "BOUNDARY":
        raise ValueError(out)
    return [item.findtext("category").strip("'").split(":")[0] for item in db.iter("item")]


def compare(out, shapes):
    local = write(out, shapes)
    return local, record(out, local, judge(out))


def record(out, local, official):
    (out / "rules.json").write_text(json.dumps(dict(local=local, official=official), indent=2))
    return official


def compare_all(cases, check):
    """compare() for many (folder, shapes, *more). check(local, official, *more) follows in the same order."""
    items = [(out, write(out, shapes), more) for out, shapes, *more in cases]
    together.in_order(lambda out, local, more: judge(out), items,
                      lambda official, out, local, more: check(local, record(out, local, official), *more))


class Boundaries(unittest.TestCase):
    def test_pad_metal(self):
        root = Path(tempfile.mkdtemp(prefix="pads-", dir=os.environ["PENGUIN_RESULTS"]))
        print(root)
        metals = ("M1", "M2")
        opening = ("PO", B(0, 0, 80000, 80000))
        cut = ("V1", B(10000, 10000, 70000, 70000))
        targets = {"PO.Z1", "PO.Z2", "PO.Z3", "V1.S1"}
        for layer in metals:
            targets.update(layer + suffix for suffix in
                           (".PO", ".V1P", "P.AA", "P.GA", "P." + layer, "P.PE"))

        todo = []

        def check(name, shapes, expected):
            out = root / name
            out.mkdir()
            todo.append((out, shapes, name, expected))

        def verdict(local, official, name, expected):
            with self.subTest(case=name):
                self.assertEqual(targets.intersection(official), expected)
                self.assertEqual(targets.intersection(local), expected)

        pads = [(k, B(-5000, -5000, 85000, 85000)) for k in metals]
        base = [opening, cut, *pads]
        for delta in (-50, 0, 50):
            def below(suffix):
                return {k + suffix for k in metals} if delta < 0 else set()

            # Moving the edge of a landing changes both enclosures at once.
            check(f"landing_{delta}", [opening, cut, *[
                (k, B(-5000 - delta, -5000, 85000, 85000)) for k in metals]],
                below(".PO") | below(".V1P"))
            check(f"cut_{delta}", [opening, *pads, ("V1", B(10000 + delta, 10000, 70000, 70000))],
                  below(".V1P"))
            obstacle = B(99000 + delta, 20000, 105000, 30000)
            check(f"clearance_{delta}", base + [(k, obstacle) for k in (*metals, "AP", "GR")],
                  below("P.AA") | below("P.GA") | ({"M1P.M1", "M2P.M2"} if delta < 0 else set()))
            check(f"lead_{delta}", base + [(k, B(80000, 20000, 130000, 60000 + delta)) for k in metals],
                  below("P.PE"))
            # The small cut is outside PO. Both classes still participate in V1.S1.
            check(f"spacing_{delta}", [("PO", B(0, 0, 71000, 80000)), cut, *pads,
                                       ("V1", B(71500 + delta, 10000, 72900 + delta, 11400))],
                  {"V1.S1"} if delta < 0 else set())
        check("overlap", base + [(k, B(80000, 10000, 90000, 20000)) for k in ("AC", "GC")],
              {"M1P.AA", "M2P.AA", "M1P.GA", "M2P.GA"})
        check("delete_cut", [opening, *pads], {"PO.Z3"})
        check("delete_metal", [opening, cut], {"PO.Z1", "PO.Z2"})
        compare_all(todo, verdict)

    def test_existing_and_moved_notch(self):
        def state(x, duplicate=False):
            layout = pya.Layout()
            layout.dbu = 0.001
            cell = layout.create_cell("NOTCH")
            metal = cell.shapes(layout.layer(*TR1UM.layers["M1"]))
            shapes = dict(cases(-50))["M1.S1"]
            for _, box in shapes:
                metal.insert(box.moved(x, 0))
            if duplicate:
                metal.insert(shapes[0][1].moved(x, 0))
            return Physical(cell, [])

        original = state(0)
        self.assertIn("M1.S1", [v.rule for v in original.report(True)])
        for other in (state(0), state(0, True)):
            self.assertEqual(other.new_issues(original, True), [])
        self.assertIn("M1.S1", [v.rule for v in state(50).new_issues(original, True)])

    def test_sliver(self):
        """A half drawn cut can be so thin that no trapezoid fits on the grid. It is a fault, not an error."""
        layout = pya.Layout()
        layout.dbu = 0.001
        cell = layout.create_cell("SLIVER")
        sliver = pya.Polygon([P(-50, -55), P(-60, 49), P(-59, 42)])
        cell.shapes(layout.layer(*TR1UM.layers["CO"])).insert(sliver)
        found = [str(v.box) for v in Physical(cell, []).report(True) if v.rule == "CO.W1"]
        self.assertIn(str(sliver.bbox()), found)

    def test_cut_classification(self):
        root = Path(tempfile.mkdtemp(prefix="cuts-", dir=os.environ["PENGUIN_RESULTS"]))
        print(root)
        # Overlap two pieces. Only the first one touches the opening.
        todo = []
        for width in (59950, 60000):
            for gap in (-50, 0, 50):
                out = root / f"pad_{width}_{gap}"
                out.mkdir()
                shapes = [("V1", B(0, 0, 40000, width)), ("V1", B(35000, 0, 80000, width)),
                          ("PO", B(-61000, 0, -gap, 60000)),
                          ("M1", B(-80000, -16000, 96000, 76000)),
                          ("M2", B(-80000, -16000, 96000, 76000))]
                todo.append((out, shapes, width, gap))

        def pad(local, official, width, gap):
            with self.subTest(width=width, gap=gap):
                expected = {"V1.W1"} if gap > 0 else ({"V1.WP"} if width < 60000 else set())
                for report in (official, local):
                    self.assertEqual({"V1.WP", "V1.W1"}.intersection(report), expected)
        compare_all(todo, pad)
        todo = []
        for margin in (-50, 0, 750, 800):
            out = root / f"merged_{margin}"
            out.mkdir()
            shapes = [("AP", B(-margin, -5000, 5000, 5000)),
                      ("CO", B(0, 0, 600, 1000)), ("CO", B(400, 0, 1000, 1000)),
                      ("M1", B(-2000, -2000, 3000, 3000))]
            todo.append((out, shapes, margin))

        def merged(local, official, margin):
            with self.subTest(margin=margin):
                self.assertEqual("CO.AP" in local, "CO.AP" in official)
                self.assertNotIn("CO.W1", local + official)
        compare_all(todo, merged)

    def test_target_rules(self):
        root = Path(tempfile.mkdtemp(prefix="drawing-", dir=os.environ["PENGUIN_RESULTS"]))
        print(root)
        todo = []
        for delta in (-50, 0, 50):
            for rule, shapes in cases(delta):
                out = root / f"{rule}_{delta}"
                out.mkdir()
                todo.append((out, shapes, rule, delta))

        def check(local, official, rule, delta):
            with self.subTest(rule=rule, delta=delta):
                expected = delta < 0 or (rule == "V1.W1" and delta > 0)
                self.assertEqual(rule in official, expected, official)
                self.assertEqual(rule in local, rule in official, local)
                if rule == "M1.SW":
                    self.assertEqual("ER1402" in official, expected)
                if rule == "M1.S1":
                    self.assertEqual("ER0045" in official, expected)
        compare_all(todo, check)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Boundaries)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Drawing boundary comparison failed")
