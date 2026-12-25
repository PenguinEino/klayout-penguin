# SPDX-License-Identifier: GPL-3.0-or-later
"""#420 Penguin and the official LVS give the same answer when the source and the drain of a MOS trade places.

A routed layout is judged against other schematics for the same devices. Instead of a turned device in the layout,
its source and drain trade places in the schematic, which is the same for LVS. Wrong pins have to fail as before.
"""
from collections import Counter, namedtuple
from itertools import permutations, product
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent), str(here.parent / "xschem")]
import audit
import channels
import examples
import shards
import together
from penguin import schematic, ui, verify

Mos = namedtuple("Mos", "drain gate source")
PORTS, INNER = ("A", "B", "C", "Y"), ("N1", "N2")
dock = ui.panel


def routed(source):
    ed = dock.generate(source)
    channels.place_and_route(dock)
    layout = pya.Layout()
    layout.assign(ed.top.layout())
    return layout


def write(folder, mos):
    """An NMOS circuit. The names of devices and ports do not depend on the wiring."""
    sheet = examples._Sheet({})
    for i, port in enumerate((*PORTS, "GND")):
        sheet.lines.append(f"C {{devices/iopin.sym}} -400 {40 * i} 0 0 {{name=port{port} lab={port}}}\n")
    for i, (drain, gate, source) in enumerate(mos):
        sheet.nmos(260 * i, 0, f"M{i + 1}", drain, gate, source)
    folder.mkdir(parents=True)
    return sheet.write(folder / "Circuit.sch")


def sound(mos):
    """Every port is used, no net has one end only, and no device joins one net to itself."""
    ends = Counter(net for pins in mos for net in pins)
    return (all(ends[port] for port in PORTS) and all(ends[net] != 1 for net in INNER)
            and all(pins.drain != pins.source for pins in mos))


def circuit(rng):
    while True:
        mos = [Mos(*(rng.choice(nets) for nets in ((*PORTS, "GND", *INNER), PORTS, (*PORTS, "GND", *INNER)))) for _ in range(4)]
        if sound(mos):
            return mos


def damaged(rng, mos):
    """One wrong net, or two pins or two pads that have traded places."""
    while True:
        new, kind = list(mos), rng.choice(("net", "pins", "gate and terminal", "pads"))
        i, j = rng.sample(range(len(mos)), 2)
        pin, other = rng.choice(Mos._fields), rng.choice(Mos._fields)
        if kind == "net":
            new[i] = mos[i]._replace(**{pin: rng.choice((*PORTS, "GND", *INNER))})
        elif kind == "pins":
            new[i] = mos[i]._replace(**{pin: getattr(mos[j], other)})
            new[j] = mos[j]._replace(**{other: getattr(mos[i], pin)})
        elif kind == "gate and terminal":
            new[i] = Mos(mos[i].gate, mos[i].drain, mos[i].source)
        else:
            a, b = rng.sample((*PORTS, "GND"), 2)
            trade = {a: b, b: a}
            new = [Mos(*(trade.get(net, net) for net in pins)) for pins in mos]
        if sound(new) and new != list(mos):
            return kind, new


def same(layout, circuit, trade):
    """Whether some choice of source and drain gives both the same nets. With ``trade``, like devices may change places."""
    orders = permutations(circuit) if trade else [circuit]
    for order in orders:
        for bits in product((0, 1), repeat=len(order)):
            names, back = {net: net for net in (*PORTS, "GND")}, {net: net for net in (*PORTS, "GND")}
            pairs = ((a, b) for drawn, pins, bit in zip(layout, order, bits)
                     for a, b in zip(drawn, pins[::-1] if bit else pins))
            if all(names.setdefault(a, b) == b and back.setdefault(b, a) == a for a, b in pairs):
                return True
    return False


def pins_of(project):
    """The nets at the drain and at the source of each device."""
    return {d["name"]: (d["pins"]["D"], d["pins"]["S"]) for d in project["devices"]}


class Official(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="swap-official-", dir=os.environ.get("PENGUIN_RESULTS")))

    @shards.split
    def test_random_circuits(self):
        rng, checks, cases = random.Random(420), together.Verifications(), []
        for n in range(7):
            mos, others = circuit(rng), []
            for k in range(6):
                kind, new = ("turned", mos) if k < 2 else damaged(rng, mos)
                new = [Mos(*pins[::-1]) if rng.random() < .5 else pins for pins in new]
                others.append((kind, new, same(mos, new, False), same(mos, new, True)))
            cases.append((n, mos, others))
        seen = Counter((kind == "turned", official, expected) for *_, others in cases for kind, _, expected, official in others)
        self.assertEqual(seen[True, True, True], 14)
        self.assertGreater(seen[False, False, False], 15)
        for n, mos, others in shards.part(cases):
            layout = routed(write(self.root / f"{n}-layout", mos))
            for k, (kind, new, expected, official) in enumerate(others):
                project = schematic.read(write(self.root / f"{n}-{k}", new))

                def judge(report, case=(n, k, kind, mos, new), expected=expected, official=official):
                    with self.subTest(case=case):
                        print("CIRCUIT", *case[:3], report["deck_lvs_match"], report["lvs_match"], report["port_error"], flush=True)
                        self.assertEqual(report["drc_count"], 0)
                        self.assertEqual(report["deck_lvs_match"], official)
                        # Two devices of one size that have traded places have to be named like in the schematic.
                        self.assertEqual(report["lvs_match"], expected, report["port_error"])
                checks.run(layout.cell(project["cell"]), project, self.root / f"{n}-{k}", judge)
        checks.finish()

    @shards.split
    def test_examples(self):
        """Every choice of source and drain of the inverter, the NAND, the mirror and the differential pair."""
        sources, checks, layouts = examples.make(self.root / "examples"), together.Verifications(), {}
        symbols = {key: re.findall(r"C {M[NP]\.sym} \S+ \S+ 0 0 {name=\w+", Path(sources[key]).read_text())
                   for key in ("inv", "nand", "mirror", "differential")}
        for key, bits in shards.part([(key, bits) for key, found in symbols.items() for bits in product((0, 1), repeat=len(found))]):
            if key not in layouts:
                layouts[key] = routed(sources[key]), pins_of(schematic.read(sources[key]))
            (layout, before), text, turned = layouts[key], Path(sources[key]).read_text(), {}
            for symbol, bit in zip(symbols[key], bits):
                # Mirrored at the line of its gate, a symbol has its drain where the source was.
                name = symbol.rpartition("=")[2]
                text = text.replace(symbol, symbol.replace(" 0 0 {", " 2 1 {")) if bit else text
                drain, source = before[name]
                turned[name] = (source, drain) if bit else (drain, source)
            folder = self.root / (key + "-" + "".join(map(str, bits)))
            folder.mkdir()
            path = folder / Path(sources[key]).name
            path.write_text(text)
            project = schematic.read(str(path))
            self.assertEqual(pins_of(project), turned)

            def judge(report, case=f"{key} {bits}", project=project, folder=folder, layout=layout):
                with self.subTest(case=case):
                    print("EXAMPLE", case, report["drc_count"], report["deck_lvs_match"], report["port_error"], flush=True)
                    self.assertEqual((report["drc_count"], report["deck_lvs_match"], report["lvs_match"]), (0, True, True),
                                     report["port_error"])
                    audit.check(folder, case, Path(report["directory"]), verify.revision(layout.cell(project["cell"])))
            checks.run(layout.cell(project["cell"]), project, folder, judge)
        checks.finish()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Official)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Swapped terminals failed")
