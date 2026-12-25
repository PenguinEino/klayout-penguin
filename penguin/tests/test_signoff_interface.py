# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure SPICE interface regression controls, independent of the LVS log."""
from copy import deepcopy
from itertools import permutations
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin import signoff

TERMINALS = {"PMOS": ["D", "G", "S", "BG"], "NMOS": ["D", "G", "S", "BG"]}
LEAF = """.subckt INV_X1 VPWR A OUT GND
MM7 OUT A VPWR VPWR PMOS w=1.02e-05 l=1e-06 m=1
MM2 OUT A GND GND NMOS w=3.4e-06 l=1e-06 m=1
.ends
"""
EXTRACTED = """.SUBCKT INV_X1 A GND OUT VPWR
XM$1 OUT A VPWR VPWR PMOS L=1u W=10.2u
XM$2 OUT A GND GND NMOS L=1u W=3.4u
.ENDS INV_X1
"""
CHILD = dict(cell="INV_X1", ports=[dict(net=n) for n in ("A", "OUT", "GND", "VPWR")],
             devices=[dict(name=unit, model=kind, pins=dict(D="OUT", G="A", S=net, BG=net))
                      for unit, kind, net in (("M7", "PMOS", "VPWR"), ("M2", "NMOS", "GND"))],
             spice=LEAF)


class PortChecks(unittest.TestCase):
    def test_stale_header_even_when_reference_matches_saved_text(self):
        # Regression from the previous ECO export. Device nodes are new,
        # while the external interface still belongs to the old symbol.
        for old in ("VDD A Y GND", "VPWR A A GND", "VPWR A OUT"):
            wrong = LEAF.replace("VPWR A OUT GND", old)
            with self.assertRaises(ValueError):
                signoff.compare(dict(CHILD, spice=wrong), TERMINALS, wrong, EXTRACTED)
        with self.assertRaises(ValueError):
            signoff.compare(CHILD, TERMINALS, LEAF + "* different submission\n", EXTRACTED)

    def test_missing_open_extra_and_swapped(self):
        self.assertEqual(signoff.compare(CHILD, TERMINALS, LEAF, EXTRACTED), [])
        for wrong in (EXTRACTED.replace("A GND OUT VPWR", "A GND VPWR"),
                      EXTRACTED.replace("A GND OUT VPWR", "A GND OUT VPWR OUT"),
                      EXTRACTED.replace("A GND OUT VPWR", "A GND OUT VPWR X"),
                      EXTRACTED.replace("OUT A ", "OUT FLOAT "),
                      EXTRACTED.replace("OUT A ", "A OUT ")):
            with self.assertRaises(ValueError):
                signoff.compare(CHILD, TERMINALS, LEAF, wrong)

    def test_global_supply(self):
        # INV without a VPWR pin. The deck gives the top cell a pin for the .GLOBAL net.
        leaf = LEAF.replace("INV_X1 VPWR A", "INV_X1 A")
        project = dict(CHILD, ports=CHILD["ports"][:3], spice=leaf + ".GLOBAL VPWR\n")
        self.assertEqual(signoff.compare(project, TERMINALS, project["spice"], EXTRACTED), [])
        for wrong in (dict(project, spice=leaf), dict(project, spice=leaf + ".GLOBAL VDD\n")):
            with self.assertRaises(ValueError):
                signoff.compare(wrong, TERMINALS, wrong["spice"], EXTRACTED)
        with self.assertRaises(ValueError):
            signoff.compare(project, TERMINALS, project["spice"], EXTRACTED.replace("OUT VPWR\n", "OUT\n"))

    def test_nested_headers_and_positional_call_maps(self):
        reference = ".subckt Pair VDD IN Y GND\nx1 VDD IN Y GND INV_X1\n.ends\n" + LEAF
        extracted = ".SUBCKT Pair GND Y VDD IN\nX$1 IN GND Y VDD INV_X1\n.ENDS\n" + EXTRACTED
        project = dict(cell="Pair", ports=[dict(net=n) for n in ("VDD", "IN", "Y", "GND")],
                       devices=[], blocks=[dict(name="x1", project=CHILD,
                                              pins=dict(VPWR="VDD", A="IN", OUT="Y", GND="GND"))],
                       spice=reference)
        self.assertEqual(signoff.compare(project, TERMINALS, reference, extracted), [])
        for wrong in (extracted.replace("IN GND Y", "Y GND IN"),
                      extracted.replace("A GND OUT VPWR", "OUT GND A VPWR"),
                      extracted.split(".SUBCKT INV_X1")[0]):
            with self.assertRaises(ValueError):
                signoff.compare(project, TERMINALS, reference, wrong)
        stale = deepcopy(project)
        stale["blocks"][0]["pins"]["A"] = "Y"
        with self.assertRaises(ValueError):
            signoff.compare(stale, TERMINALS, reference, extracted)

    def test_combined_resistors(self):
        terminals = {**TERMINALS, "F_RS": ["PLUS", "MINUS"], "F_RR": ["PLUS", "MINUS", "SUB"]}
        ports = ("IN", "OUT", "VDD")

        def check(parts, extracted, blocks=(), spice=""):
            rows, devices = [], []
            for i, (nets, params) in enumerate(parts):
                model = ("F_RS", "F_RR")[len(nets.split()) - 2]
                rows.append(f"XR{i} {nets} {model} {params}")
                devices.append(dict(name=f"R{i}", model=model, pins=dict(zip(terminals[model], nets.split()))))
            rows.extend("x1 " + " ".join(b["pins"].values()) + " INV_X1" for b in blocks)
            text = "\n".join([".subckt Top IN OUT VDD", *rows, ".ends", spice])
            project = dict(cell="Top", ports=[dict(net=n) for n in ports], devices=devices, blocks=blocks, spice=text)
            rows = "\n".join(f"XR${i} {row}" for i, row in enumerate(extracted))
            return signoff.compare(project, terminals, text, f".SUBCKT Top IN OUT VDD\n{rows}\n.ENDS\n{spice}")

        def reject(*args, **kwargs):
            with self.assertRaisesRegex(ValueError, "external pin|expected ports"):
                check(*args, **kwargs)

        size = "w=4e-06 l=2e-05 m=1"
        wide = "w=5e-06 l=2e-05 m=1"
        double = "w=4e-06 l=2e-05 m=2"
        series = [("IN A", size), ("A B", "w=4e-06 l=3e-05 m=1"), ("B OUT", size)]
        merged = ["IN OUT F_RS"]
        self.assertEqual(check(series, merged), [])
        # One direction keeps the terminal order. An open or another port never fits.
        for wrong in (["OUT IN F_RS"], ["IN $1 F_RS"], ["$1 OUT F_RS"], ["IN VDD F_RS"], ["IN IN F_RS"],
                      ["IN OUT $1 F_RR"], [], ["IN $1 F_RS", "$2 OUT F_RS"], merged + ["OUT VDD F_RS"]):
            reject(series, wrong)
        # The deck may keep either resistor's order in a mixed chain or an antiparallel pair.
        for mixed in ([("IN A", size), ("OUT A", size)], [("IN OUT", size), ("OUT IN", size)]):
            for order in ("IN OUT F_RS", "OUT IN F_RS"):
                self.assertEqual(check(mixed, [order]), [])
            for wrong in ([], ["IN $1 F_RS"], ["IN VDD F_RS"], ["VDD OUT F_RS"]):
                reject(mixed, wrong)
        for mix in ([("IN A", double), ("A OUT", size), ("A OUT", size)],
                    [("IN A", size), ("A OUT", size), ("IN OUT", "w=4e-06 l=4e-05 m=1")]):
            self.assertEqual(check(mix, merged), [])
            reject(mix, ["OUT IN F_RS"])
        # These remain separate in the deck: width, multiplicity, port, branch and bulk.
        for apart, layout in (([("IN A", size), ("A OUT", wide)], ["IN $1 F_RS", "$1 OUT F_RS"]),
                              ([("IN A", size), ("A OUT", double)], ["IN $1 F_RS", "$1 OUT F_RS"]),
                              ([("IN VDD", size), ("VDD OUT", size)], ["IN VDD F_RS", "VDD OUT F_RS"]),
                              ([("IN A", size), ("A OUT", size), ("A VDD", size)],
                               ["IN $1 F_RS", "$1 OUT F_RS", "$1 VDD F_RS"]),
                              ([("IN A VDD", size), ("A OUT OUT", size)], ["IN $1 VDD F_RR", "$1 OUT OUT F_RR"])):
            check(apart, layout)
            reject(apart, ["IN OUT VDD F_RR" if "F_RR" in layout[0] else "IN OUT F_RS"])
            reject(apart, [layout[0].replace("IN $1", "$1 IN").replace("IN VDD F_RS", "VDD IN F_RS"), *layout[1:]])
        bulk = [("IN A VDD", size), ("A OUT VDD", size)]
        self.assertEqual(check(bulk, ["IN OUT VDD F_RR"]), [])
        for wrong in ("OUT IN VDD F_RR", "IN OUT $1 F_RR", "IN VDD OUT F_RR"):
            reject(bulk, [wrong])
        # The deck joins resistors across a child pin and thereby loses that
        # connection. test_series_resistors covers the GDS check that proves it.
        child = [dict(name="x1", project=CHILD, pins=dict(VPWR="VDD", A="A", OUT="Y", GND="G"))]
        divider, call = [("IN A", size), ("A OUT", size)], ["VDD $4 $5 $6 INV_X1"]
        self.assertEqual(check(divider, merged + call, child, LEAF), [])
        for wrong in (["OUT IN F_RS"], ["IN $4 F_RS", "$4 OUT F_RS"], ["IN VDD F_RS"], ["IN $4 F_RS"]):
            reject(divider, wrong + call, child, LEAF)
        for wrong in ("$4 VDD $5 $6 INV_X1", "IN $4 $5 $6 INV_X1", "VDD OUT $5 $6 INV_X1"):
            reject(divider, merged + [wrong], child, LEAF)
        # A third device on the net keeps the resistors apart in the deck as well.
        reject([*divider, ("A VDD", size)], merged + call, child, LEAF)


    def test_swapped_source_and_drain(self):
        # #410 The deck may write the source and drain of a MOS in either order.
        def swap(row):
            name, d, g, s, *rest = row.split()
            return " ".join([name, s, g, d, *rest])

        def check(ports, rows, extracted):
            devices = []
            for row in rows:
                pos = signoff.spice.split(row)[0]
                devices.append(dict(name=pos[0][1:], model=pos[-1], pins=dict(zip(terminals[pos[-1]], pos[1:-1]))))
            text = "\n".join([f".subckt Top {ports}", *rows, ".ends", ""])
            project = dict(cell="Top", ports=[dict(net=n) for n in ports.split()], devices=devices, spice=text)
            body = "\n".join(f"X${i} {row}" for i, row in enumerate(extracted))
            return signoff.compare(project, terminals, text, f".SUBCKT Top {ports}\n{body}\n.ENDS\n")

        def reject(*args):
            with self.assertRaisesRegex(ValueError, "external pin|expected ports"):
                check(*args)

        terminals = {**TERMINALS, "F_RS": ["PLUS", "MINUS"], "F_RR": ["PLUS", "MINUS", "SUB"],
                     "F_CSIO": ["1", "2", "3"], "DN": ["PLUS", "MINUS"], "DP": ["PLUS", "MINUS"]}
        p, n = "w=1.02e-05 l=1e-06 m=1", "w=3.4e-06 l=1e-06 m=1"
        P, N = "L=1u W=10.2u AS=1p AD=2p", "L=1u W=3.4u AS=1p AD=2p"
        ports = "A B Y VDD GND"
        nand = [f"XM1 Y B VDD VDD PMOS {p}", f"XM7 Y A VDD VDD PMOS {p}",
                f"XM2 Y B net1 GND NMOS {n}", f"XM3 net1 A GND GND NMOS {n}"]
        drawn = [f"Y B VDD VDD PMOS {P}", f"Y A VDD VDD PMOS {P}", f"Y B $1 GND NMOS {N}", f"$1 A GND GND NMOS {N}"]
        for turned in range(16):
            rows = [" ".join(swap("X " + row).split()[1:]) if turned >> i & 1 else row for i, row in enumerate(drawn)]
            self.assertEqual(check(ports, nand, rows), [])
            # Any other single terminal on another net, in particular gate, bulk and the pins of another device.
            for i, row in enumerate(rows):
                fields = row.split()
                for j in range(4):
                    for net in ("A", "B", "Y", "VDD", "GND", "$1", "$9"):
                        # The deck alone judges a change among the internal nets.
                        if net != fields[j] and not (net[0] == fields[j][0] == "$"):
                            wrong = " ".join([*fields[:j], net, *fields[j + 1:]])
                            reject(ports, nand, [*rows[:i], wrong, *rows[i + 1:]])
                # Two terminals of one device traded, except for the source and drain.
                for a, b in ((0, 1), (1, 2), (0, 3), (1, 3), (2, 3)):
                    if fields[a] != fields[b]:
                        wrong = list(fields)
                        wrong[a], wrong[b] = wrong[b], wrong[a]
                        if {wrong[0], wrong[2]} != {fields[0], fields[2]} or wrong[1::2] != fields[1::2]:
                            reject(ports, nand, [*rows[:i], " ".join(wrong), *rows[i + 1:]])
                reject(ports, nand, rows[:i] + rows[i + 1:])
            # Two pads traded. The stack tells A from B, and the output is not a supply.
            for a, b in ("AB", ("Y", "VDD"), ("Y", "GND"), ("A", "Y"), ("VDD", "GND")):
                reject(ports, nand, [" ".join({a: b, b: a}.get(f, f) for f in row.split()) for row in rows])

        # The neighbours of the pads look the same without an order of source and drain. The rest differs.
        gates = "A Y G VDD"
        for left, right, one, two in (
                ([f"XM1 A G x GND NMOS {n}"], [f"XM2 x G Y GND NMOS {p}"], [f"A G $1 GND NMOS {N}"], [f"$1 G Y GND NMOS {P}"]),
                ([f"XM1 A G x GND NMOS {n}", f"XM3 VDD x VDD GND NMOS {n}"], [f"XM2 x2 G Y GND NMOS {n}", "XR1 x x2 F_RS w=4e-06 l=2e-05 m=1"],
                 [f"A G $1 GND NMOS {N}", f"VDD $1 VDD GND NMOS {N}"], [f"$2 G Y GND NMOS {N}", "$1 $2 F_RS R=5 L=20u W=4u m=1"]),
                ([f"XM1 A G Y GND NMOS {n}", "XR1 A VDD F_RS w=4e-06 l=2e-05 m=1"], ["XR2 Y VDD F_RS w=4e-06 l=3e-05 m=1"],
                 [f"A G Y GND NMOS {N}", "A VDD F_RS L=20u W=4u m=1"], ["Y VDD F_RS L=30u W=4u m=1"]),
                ([f"XM1 A G Y GND NMOS {n}", "XC1 A VDD GND F_CSIO x=2e-05 y=1e-05 m=1"], ["XC2 Y VDD GND F_CSIO x=2e-05 y=2e-05 m=1"],
                 [f"A G Y GND NMOS {N}", "A VDD GND F_CSIO X=10u Y=20u m=1"],
                 ["Y VDD GND F_CSIO X=20u Y=20u m=1"])):
            for turned in (False, True):
                rows = [" ".join(swap("X " + r).split()[1:]) if turned and "NMOS" in r else r for r in one + two]
                pads = gates + " GND"
                self.assertEqual(check(pads, left + right, rows), [])
                if not turned:  # Traded and turned, the order fits again. Only the check of the GDS sees that.
                    reject(pads, left + right, [" ".join({"A": "Y", "Y": "A"}.get(f, f) for f in r.split()) for r in rows])
        # Alike on both sides, so the pads of a transmission gate are free to trade places.
        self.assertEqual(check("A Y G GND", [f"XM1 A G Y GND NMOS {n}"], [f"Y G A GND NMOS {N}"]), [])
        # Parallel devices, one of them turned round, are one in the deck.
        self.assertEqual(check("Y A GND", [f"XM1 Y A GND GND NMOS {n}", f"XM2 GND A Y GND NMOS {n}"],
                               ["GND A Y GND NMOS L=1u W=6.8u"]), [])
        reject("Y A GND", [f"XM1 Y A GND GND NMOS {n}"], ["GND A Y GND NMOS L=1u W=6.8u"])
        # Source on the bulk net or not. The bulk never trades places.
        follower = [f"XM1 VDD IN OUT GND NMOS {n}"]
        self.assertEqual(check("VDD IN OUT GND", follower, [f"OUT IN VDD GND NMOS {N}"]), [])
        for wrong in (f"OUT IN VDD OUT NMOS {N}", f"OUT IN GND VDD NMOS {N}", f"IN OUT VDD GND NMOS {N}"):
            reject("VDD IN OUT GND", follower, [wrong])
        # Only a MOS is symmetric.
        for part, turned in (("XR1 A B Y F_RR w=4e-06 l=2e-05 m=1", "B A Y F_RR L=20u W=4u m=1"),
                             ("XC1 A B Y F_CSIO x=2e-05 y=2e-05 m=1", "B A Y F_CSIO X=20u Y=20u m=1"),
                             ("XD1 A B DN area=1 pj=1 m=1", "B A DN Area=1 Pj=1 m=1"),
                             ("XR1 A B F_RS w=4e-06 l=2e-05 m=1", "B A F_RS L=20u W=4u m=1")):
            reject("A B Y VDD GND", [part, f"XM1 A Y B GND NMOS {n}"], [turned, f"B Y A GND NMOS {N}"])
        # In a child cell as well, with the calls of the parent still in order.
        child = [dict(name="x1", project=CHILD, pins=dict(VPWR="VDD", A="A", OUT="Y", GND="GND"))]
        turned = LEAF.replace("OUT A VPWR VPWR", "VPWR A OUT VPWR")
        reference = [f"XM9 B A Y GND NMOS {n}"]
        text = ".subckt Top A B Y VDD GND\n" + reference[0] + "\nx1 VDD A Y GND INV_X1\n.ends\n" + LEAF
        project = dict(cell="Top", ports=[dict(net=x) for x in ports.split()], blocks=child, spice=text,
                       devices=[dict(name="M9", model="NMOS", pins=dict(D="B", G="A", S="Y", BG="GND"))])
        for call, good in (("VDD A Y GND", True), ("Y A VDD GND", False), ("VDD Y A GND", False)):
            extracted = f".SUBCKT Top A B Y VDD GND\nXM$1 Y A B GND NMOS {N}\nX$2 {call} INV_X1\n.ENDS\n{turned}"
            if good:
                self.assertEqual(signoff.compare(project, terminals, text, extracted), [])
            else:
                with self.assertRaisesRegex(ValueError, "external pin"):
                    signoff.compare(project, terminals, text, extracted)

    def test_random_circuits(self):
        """Any order of source and drain passes. Traded pads pass only if the circuit really is the same."""
        rng = random.Random(410)
        pins, inner = ["A", "B", "C"], ["n1", "n2", "n3"]
        same = different = ordered = 0
        for _ in range(3000):
            nets = pins + inner
            parts = {}
            for _ in range(rng.randint(2, 5)):
                d, s = sorted(rng.sample(nets, 2))
                parts.setdefault((d, rng.choice(nets), s, rng.choice(nets)), rng.choice((3, 5)))
            if not set(pins) <= {net for part in parts for net in part}:
                continue
            rows = [f"XM{i} {' '.join(part)} NMOS w={w}e-06 l=1e-06 m=1" for i, (part, w) in enumerate(parts.items())]
            text = "\n".join([".subckt Top A B C", *rows, ".ends", ""])
            project = dict(cell="Top", ports=[dict(net=x) for x in pins], spice=text, devices=[
                dict(name=f"M{i}", model="NMOS", pins=dict(zip(TERMINALS["NMOS"], part))) for i, part in enumerate(parts)])

            def named(names):
                return {(frozenset((names[d], names[s])), names[g], names[b], w) for (d, g, s, b), w in parts.items()}

            names = dict(zip(nets, rng.sample(pins, 3) + rng.sample(inner, 3)))
            legal = any(named(names) == named(dict(zip(nets, pins + list(order)))) for order in permutations(inner))
            drawn = []
            for (d, g, s, b), w in parts.items():
                if rng.random() < .5:
                    d, s = s, d
                drawn.append(f"XM$ {' '.join(names[x] for x in (d, g, s, b))} NMOS L=1u W={w}u")
            rng.shuffle(drawn)
            extracted = "\n".join([".SUBCKT Top A B C", *drawn, ".ENDS", ""])
            if legal:
                same += 1
                self.assertEqual(signoff.compare(project, TERMINALS, text, extracted), [])
                continue
            # The order alone always decided first and still does.
            old = [signoff._interfaces(signoff.spice.parse(x)[0], TERMINALS)["Top"] for x in (text, extracted)]
            if signoff._agree(*old):
                ordered += 1
            else:
                different += 1
                with self.assertRaisesRegex(ValueError, "external pin"):
                    signoff.compare(project, TERMINALS, text, extracted)
        self.assertGreater(min(same, different), 200)
        self.assertLess(ordered, different / 10)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PortChecks)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("SPICE interface controls failed")
