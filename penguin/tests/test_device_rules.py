# SPDX-License-Identifier: GPL-3.0-or-later
"""Device rules added in #66, against the unmodified deck. Synthetic GDS, in nm.

Every rule that fires at a site is compared, not only the one under test.
"""
from collections import defaultdict
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_drawing_boundaries import B, P
from test_well_rules import physical
from penguin.physical import Physical, pya
from penguin.tr1um import JUDGED_AS, TR1UM

PITCH = 500000
# RR.RT and RS.RT cannot fire: the deck has already removed such bodies.
ADDED = """AR.W1 AR.L1 AR.GC RR.SZ GC.R1 GC.R2 GC.R3 GR.W1 GR.L1 GR.S1 RS.SZ CR.W2 CR.W3 CR.AT CR.ASN CR.ASW
CO.GS CO.RT AP.WM AP.LM AN.WM AN.LM APE.WM APE.LM ANE.WM ANE.LM COE.SE COE.APT COE.ANT ER0045 ER0047 ER1402
ER1903 ER1904 ERMP08 ERMP11 ERMN09 ERMN12 ERCSIO06 ERCSIO13 ERCSIO16""".split()
ADDED += [rule for rule in JUDGED_AS if rule.startswith("[EXT]")]


def rule_id(text):
    return text if text.startswith(("[EXT]", "Warning")) else text.split(":")[0]


def octagon(x1, y1, x2, y2, c=1000):
    return pya.Polygon([P(x1+c, y1), P(x1, y1+c), P(x1, y2-c), P(x1+c, y2),
                        P(x2-c, y2), P(x2, y2-c), P(x2, y1+c), P(x2-c, y1)])


def frame(inner, width):
    return next((pya.Region(inner.enlarged(width)) - pya.Region(inner)).each())


def pad(x, y, r=1300):
    return "M1", B(x-r, y-r, x+r, y+r)


def rr(width=2800, length=13000, gap=1000, dy=0, end=1500, tall=0, tie=True, slit=None, square=False, extra=()):
    """Complete diffusion resistor with its GC ring, N-well and well tie."""
    tall = tall or (1000 if width < 4000 else width - 2400)
    right = end + 1000 + length + 1000 + end
    body = B(0, 0, right, width)
    low = (width - tall) // 2
    shapes = [("WN", body.enlarged(23000)), ("AR", body if square else octagon(0, 0, right, width)),
              ("CO", B(end, low+dy, end+1000, low+tall+dy)),
              ("CO", B(right-end-1000, low, right-end, low+tall)),
              ("M1", B(end-1300, low-1300, end+2300, low+tall+1300)),
              ("M1", B(right-end-2300, low-1300, right-end+1300, low+tall+1300))]
    ring = pya.Region(frame(body.enlarged(gap), 5000))
    if slit is not None:
        # Cut the ring open and close it again, except for the slit.
        ring -= pya.Region(B(6000, -7000, 9000, -500))
        shapes.append(("GC", B(6000+slit, -6000, 9000, -1000)))
    shapes.extend(("GC", poly) for poly in ring.each())
    top, mid = width + gap + 3500, right // 2
    shapes += [("CO", B(mid-500, top-500, mid+500, top+500)), pad(mid, top),
               ("AN", B(mid-1300, width+10000, mid+1300, width+12600)),
               ("CO", B(mid-500, width+10800, mid+500, width+11800)),
               ("M1", B(mid-1300, top if tie else width+9500, mid+1300, width+12600))]
    return shapes + list(extra)


def rs(width=4000, length=20000, dy=0, split=0, end=800, extra=()):
    """Poly resistor with 1 µm contacts, 1.5 µm from each side."""
    right = end + 1000 + length + 1000 + end
    shapes = [("GR", B(0, 0, right, width))]
    for x in (end, right-end-1000):
        for i in range((width - 1000) // 2000):
            y = 1500 + 2000*i + dy + (split if i and x == end else 0)
            shapes.append(("CO", B(x, y, x+1000, y+1000)))
        shapes.append(("M1", B(x-1000, 0, x+2000, width)))
    return shapes + list(extra)


def mos(layer="AN", width=3400, length=1000, step=0, gate=0):
    """Contacts 1 µm apart and centered, exactly 1 µm from the gate."""
    count = max(1, (width - 800) // 2000)
    span = count * 2000 - 1000
    start = (width - span) // 2
    right = 2800 + length + 2800
    shapes = [(layer, B(0, 0, right, width)), ("GC", B(2800, -2400, 2800+length, width+2400))]
    if layer == "AP":
        shapes.append(("WN", B(-8000, -8000, right+8000, width+8000)))
    for x in (800 - gate, right - 1800):
        for i in range(count):
            y = start + 2000*i + (step if x < 1800 and i else 0)
            shapes.append(("CO", B(x, y, x+1000, y+1000)))
        shapes.append(("M1", B(x-800, 0, x+1800, width)))
    return shapes


def esd(layer="AN", width=11000, length=2000, end=0, step=0):
    """Source row 3 µm and drain row 7 µm from the gate."""
    count = max(1, (width - 8000 + 1600) // 4600)
    span = count * 4600 - 1600
    start = (width - span) // 2
    left, gate = 10000, 10000 + length
    right = gate + 14000
    shapes = [(layer, octagon(-end, 0, right, width, 1400)), ("ESD", B(-3000, -3000, right+3000, width+3000)),
              ("GC", B(left, -3000, gate, width+3000))]
    if layer == "AP":
        shapes.append(("WN", B(-12000, -12000, right+12000, width+12000)))
    for x in (left-6000, gate+7000):
        for i in range(count):
            y = start + 4600*i + (step if i else 0)
            shapes.append(("CO", B(x, y, x+3000, y+3000)))
        shapes.append(("M1", B(x-1200, 0, x+4200, width)))
    return shapes


def cap(plate=1400, opening=10000):
    """Capacitor with a guard ring in AN, open in M1 for the plate wire."""
    ac = B(0, 0, 30000, 30000)
    ring = B(-6000, -6000, 36000, 36000)
    metal = pya.Region(frame(ac.enlarged(2800), 3600)) - pya.Region(B(10000, -8000, 10000+opening, 0))
    return [("WN", ring.enlarged(4000)), ("AC", ac), ("GC", ac.enlarged(plate)),
            ("AN", frame(ac.enlarged(2800), 3600)), ("M1", next(metal.each())),
            ("CO", B(-5200, 14400, -4000, 15600)), ("CO", B(14400, 14400, 15600, 15600)),
            ("M1", B(13000, 13000, 17000, 17000))]


def cases(d):
    """Site name, shapes and the rules the deck must report at -50, 0 and 50 nm."""
    low, high, off = d < 0, d > 0, d != 0

    def when(flag, *codes):
        return set(codes) if flag else set()

    ext = {codes[0][4:]: rule for rule, codes in JUDGED_AS.items() if rule.startswith("[EXT]")}
    yield "AR.L1-min", rr(length=13000+d), when(low, "AR.L1")
    yield "AR.L1-max", rr(length=100000+d), when(high, "AR.L1")
    yield "AR.W1-min", rr(width=2800+2*d), when(low, "AR.W1", "RR.SZ") | when(high, "RR.SZ")
    yield "AR.W1-max", rr(width=20000+2*d), when(low, "RR.SZ") | when(high, "RR.SZ", "AR.W1")
    for width in (4000, 6000, 12000):
        yield f"RR.SZ-{width}", rr(width=width+2*d), when(off, "RR.SZ")
    yield "AR.GC", rr(gap=1000+d), when(off, "AR.GC")
    yield "GC.R1", rr(slit=d), when(high, "GC.R1")
    yield "GC.R3", rr(extra=[("CO", B(3000, 5800+d, 4000, 6800+d)), pad(3500, 6300)]), when(low, "GC.R3")
    yield "GC.R2", rr(tie=d <= 0), when(high, "GC.R2")
    yield "CR.ASN", rr(dy=d), when(off, "CR.ASN")
    yield "CR.ASW", rr(width=4000, dy=d), when(off, "CR.ASW")
    yield "CR.AT", rr(end=1500+d), when(low, "CR.AT")
    yield "CR.W2-min", rr(width=4000, tall=1600+2*d), when(low, "CR.W2")
    yield "CR.W2-max", rr(width=20000, tall=17600+2*d), when(high, "CR.W2")
    yield "EXT.RR", rr(end=2000+d), when(high, ext["RR"])
    yield "EXT.AR", rr(end=2000+d, square=True), when(high, ext["AR"])
    yield "EXT.CO", rr(extra=[("CO", B(-2000+d, 0, d, 1000))]), when(high, ext["CO"])
    yield "CR.W3", [(k, v if k != "CO" else B(v.left, v.bottom, v.right + (d if v.left == 1500 else 0), v.top))
                    for k, v in rr()], when(off, "CR.W3")
    yield "GR.L1-min", rs(length=20000+d), when(low, "GR.L1")
    yield "GR.L1-max", rs(length=100000+d), when(high, "GR.L1")
    yield "GR.W1-min", rs(width=4000+2*d), when(low, "GR.W1") | when(off, "RS.SZ")
    yield "GR.W1-max", rs(width=20000+2*d), when(high, "GR.W1") | when(off, "RS.SZ")
    for width in (6000, 12000):
        yield f"RS.SZ-{width}", rs(width=width+2*d), when(off, "RS.SZ")
    yield "CO.GS", rs(dy=d), when(off, "CO.GS")
    yield "GR.S1", rs(extra=[(k, v.moved(0, 6000+d)) for k, v in rs()]), when(low, "GR.S1")
    yield "EXT.CRS", rs(width=6000, split=d), when(high, ext["CRS"])
    yield "EXT.GR", rs(end=2000+d), when(high, ext["GR"])
    yield "EXT.RS", rs(width=6000, end=1000+d, split=-2000), set()
    for layer in ("AN", "AP"):
        yield layer + ".WM-min", mos(layer, width=3400+d), when(low, layer + ".WM")
        yield layer + ".WM-max", mos(layer, width=60000+d), when(high, layer + ".WM")
        yield layer + ".LM-min", mos(layer, length=1000+d), when(low, layer + ".LM")
        yield layer + ".LM-max", mos(layer, length=30000+d), when(high, layer + ".LM")
        space, gate = ("ERMN09", "ERMN12") if layer == "AN" else ("ERMP08", "ERMP11")
        yield space, mos(layer, width=6800, step=d), when(off, space)
        yield gate, mos(layer, gate=d), when(off, gate)
        yield layer + "E.WM-min", esd(layer, width=11000+d), when(low, layer + "E.WM")
        yield layer + "E.WM-max", esd(layer, width=60000+d), when(high, layer + "E.WM")
        yield layer + "E.LM-min", esd(layer, length=2000+d), when(low, layer + "E.LM")
        yield layer + "E.LM-max", esd(layer, length=30000+d), when(high, layer + "E.LM")
        yield "COE." + layer + "T", esd(layer, end=d), when(low, "COE." + layer + "T")
        yield layer + "E-COE.SE", esd(layer, width=15600, step=d), when(off, "COE.SE")
    yield "ERCSIO13", cap(plate=1400+d), when(off, "ERCSIO16") | when(high, "ERCSIO13")
    yield "ERCSIO06", cap(opening=10000+d), when(off, "ERCSIO06", "M1.SC")
    yield "ER1402", [("M1", B(0, 0, 20000, 20000)), ("M1", B(22000+d, 0, 24000, 20000))], when(low, "ER1402")
    yield "ER0045", [("M1", B(0, 0, 5000, 5000)), ("M1", B(6400+d, 0, 9000, 5000))], when(low, "ER0045")
    yield "ER0047", [("M2", B(0, 0, 5000, 5000)), ("M2", B(7000+d, 0, 11000, 5000))], when(low, "ER0047")
    yield "CO.RT", [(k, B(v.left, v.bottom, v.right, v.top + (d if v.left == 800 else 0)) if k == "CO" else v)
                    for k, v in rs(extra=[("CO", B(1500, 1500, 2300, 2500))])], when(off, "CO.RT")
    for code, layer in (("ER1903", "M1"), ("ER1904", "M2")):
        yield code, [(layer, B(0, 0, 45000+2*d, 60000))], when(high, code)


def pads(d):
    metal = [(k, B(-15000, -15000, 85000, 85000)) for k in ("M1", "M2")]
    base = [("PO", B(-1000, -1000, 71000, 71000)), ("V1", B(0, 0, 70000, 70000))]
    for layer, code in (("M1", "ER1811"), ("M2", "ER1812")):
        yield code, base + [(k, B(-15000 - (d if k == layer else 0), -15000, 85000, 85000)) for k in ("M1", "M2")]
    # An ordinary via counts as a pad via up to 10 µm from the opening.
    yield "near", base + metal + [("V1", B(81000+d, 20000, 82400+d, 21400))]


def small_pads(d):
    metal = [(k, B(-6000, -6000, 76000, 76000)) for k in ("M1", "M2")]
    yield "margin", [("PO", B(-1000, -1000, 71000, 71000)), ("V1", B(0, 0, 70000, 70000)), *metal,
                     ("V1", B(76000+d, 20000, 77400+d, 21400)),
                     *[(k, B(75000, 19000, 79000, 23000)) for k in ("M1", "M2")]]


class Deck:
    """One GDS with many sites. The decks of several layouts run side by side."""
    def __init__(self, name, sites, split=False):
        self.name, self.sites = name, sites
        self.out = Path(tempfile.mkdtemp(prefix=f"devices-{name}-", dir=os.environ["PENGUIN_RESULTS"]))
        layout = pya.Layout()
        layout.dbu = 0.001
        cell = layout.create_cell("DEVICES")
        for i, (_, group, *_) in enumerate(sites):
            for layer, shape in group:
                index, shape = layout.layer(*TR1UM.layers[layer]), shape.moved(i*PITCH, 0)
                if split:
                    self.scatter(layout, cell, index, shape)
                else:
                    cell.shapes(index).insert(shape)
        layout.write(str(self.out / "input.gds"))
        env = {k: v for k, v in os.environ.items()
               if k not in ("DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH", "KLAYOUT_PYTHONPATH")}
        deck = Path(os.environ["PDK_ROOT"]) / TR1UM.name / TR1UM.drc_deck
        with (self.out / "drc.log").open("wb") as log:
            self.job = subprocess.Popen(["klayout", "-b", "-r", str(deck), "-rd", "input=input.gds", "-rd",
                                         "top_cell=DEVICES", "-rd", "report=drc.lyrdb"],
                                        cwd=self.out, env=env, stdout=log, stderr=subprocess.STDOUT)

    @staticmethod
    def scatter(layout, top, index, shape):
        """The two halves of a shape in two cells: one turned, the other a level deeper."""
        turn, down = pya.Trans(pya.Trans.R90, 5000, 7000), pya.Trans(pya.Trans.M0, -3000, 11000)
        if layout.cell("LEFT") is None:
            left, right, middle = (layout.create_cell(n) for n in ("LEFT", "RIGHT", "MIDDLE"))
            top.insert(pya.CellInstArray(left.cell_index(), turn))
            top.insert(pya.CellInstArray(middle.cell_index(), down))
            middle.insert(pya.CellInstArray(right.cell_index(), turn))
        whole, box = pya.Region(shape), shape.bbox()
        half = pya.Region(B(box.left, box.bottom, box.center().x // 50 * 50, box.top))
        for name, place, part in (("LEFT", turn, whole & half), ("RIGHT", down * turn, whole - half)):
            layout.cell(name).shapes(index).insert(part.transformed(place.inverted()))

    @staticmethod
    def site(x):
        return round((x - 50000) / PITCH)

    def results(self):
        if self.job.wait(timeout=300):
            raise RuntimeError(self.out)
        layout = pya.Layout()
        layout.read(str(self.out / "input.gds"))
        local, official = defaultdict(set), defaultdict(set)
        for v in Physical(layout.top_cell(), []).report(True):
            local[self.site(v.box.center().x)].add(v.rule)
        for item in ET.parse(self.out / "drc.lyrdb").iter("item"):
            x = re.search(r"[(](-?[0-9.]+),", item.findtext("values/value"))
            official[self.site(float(x[1])*1000)].add(rule_id(item.findtext("category").strip("'")))
        return local, official

    def compare(self):
        """Rules the deck reports and we do not, and the reverse."""
        local, official = self.results()
        missed, rejected = [], []
        for i, (site, *_) in enumerate(self.sites):
            known = set()
            for code in official[i]:
                judged = JUDGED_AS[code]
                if isinstance(judged, tuple):
                    known.update(judged)
                    if not local[i].intersection(judged):
                        missed.append((site, code))
            rejected.extend((site, code) for code in sorted(local[i] - known))
        return official, missed, rejected


class DeviceRules(unittest.TestCase):
    maxDiff = None

    def test_boundaries(self):
        decks = {d: Deck(str(d), list(cases(d))) for d in (-50, 0, 50)}
        fired = set()
        for d, deck in decks.items():
            official, missed, rejected = deck.compare()
            fired.update(*official.values())
            with self.subTest(delta=d):
                self.assertEqual((missed, rejected), ([], []))
            for i, (site, _, expected) in enumerate(deck.sites):
                with self.subTest(site=site, delta=d):
                    # The named rule must decide exactly at its boundary.
                    named = set().union(*(sites[i][2] for sites in (x.sites for x in decks.values())))
                    self.assertEqual(named & official[i], expected)
        silent = {rule for rule in ADDED if rule not in fired}
        self.assertEqual(silent, set())

    def test_split_over_cells(self):
        """Guard rings, capacitors, ESD devices and resistors whose cuts, masks and metal lie in several cells."""
        results = {}
        for split in (False, True):
            decks = {d: Deck(f"{'split' if split else 'flat'}{d}", list(cases(d)), split) for d in (-50, 0, 50)}
            results.update({(d, split): deck.compare() for d, deck in decks.items()})
        for d in (-50, 0, 50):
            with self.subTest(delta=d):
                official, missed, rejected = results[d, True]
                self.assertEqual((missed, rejected), ([], []))
                self.assertEqual(official, results[d, False][0])  # The deck does not mind the cells either.

    def test_pads(self):
        decks = [(d, name, Deck(f"{name}{d}", list(make(d))))
                 for name, make in (("wide", pads), ("tight", small_pads)) for d in (-50, 0, 50)]
        for d, name, deck in decks:
            with self.subTest(name=name, delta=d):
                official, missed, rejected = deck.compare()
                self.assertEqual((missed, rejected), ([], []))
                if name == "wide":
                    self.assertEqual([sorted(official[i]) for i in range(3)], [
                        ["ER1811", "M1.V1P"], ["ER1812", "M2.V1P"], ["ER1811", "ER1812"]] if d < 0 else [[]] * 3)


class Coverage(unittest.TestCase):
    def test_every_deck_rule_is_classified(self):
        deck = Path(os.environ["PDK_ROOT"]) / TR1UM.name / TR1UM.drc_deck
        text = deck.read_text()
        found = set()
        for path in [*(deck.parent / n for n in re.findall(r"^# %include (\S+)", text, re.M)), deck]:
            for line in path.read_text().splitlines():
                if ".output(" in line and not line.lstrip().startswith("#"):
                    found.add(rule_id(re.search(r"""\.output\(\s*(['"])(.*?)\1""", line)[2]))
        self.assertEqual(found, JUDGED_AS.keys())

    def test_unjudged_rules_are_named(self):
        shown = [rule for rule, reason in JUDGED_AS.items() if isinstance(reason, str)]
        self.assertEqual(sum(rule.startswith("Warning") for rule in shown), 5)
        self.assertEqual({rule for rule in shown if not rule.startswith("Warning")}, {"ERR02"})


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(map(loader.loadTestsFromTestCase, (DeviceRules, Coverage)))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device rule comparison failed")
