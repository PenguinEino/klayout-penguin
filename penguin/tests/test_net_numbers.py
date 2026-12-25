# SPDX-License-Identifier: GPL-3.0-or-later
"""#429 The number that LVS gives to a net without a label may change. Nothing else may.

The official deck gives the same GDS $11 in one run and $14 in the next. Everything here starts from one real
report of the NAND whose two NMOS share a net without a label.
"""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import examples
from penguin import lvs_order, report_check, schematic, strict_audit, verify
from test_shared_diffusion import nand

SPICE, LVS = "layout.extracted", "lvs.lvsdb"


class NetNumbers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="net-numbers-", dir=os.environ.get("PENGUIN_RESULTS"))).resolve()
        cls.project = schematic.read(examples.make(cls.root / "sch")["nand"])
        layout = pya.Layout()
        layout.dbu, layout.technology_name = .001, "TR-1um"
        top = layout.create_cell(cls.project["cell"])
        nand(top, cls.project, 4, 4, True)
        report = verify.run(top, cls.project, cls.root)
        assert report["lvs_match"] and not report["drc_count"], report
        cls.run_dir, cls.expected = Path(report["directory"]), verify.revision(top)
        cls.files = {name: (cls.run_dir / name).read_bytes() for name in (SPICE, LVS)}
        cls.source = pya.Layout()
        cls.source.read(str(cls.run_dir / "layout.gds"))
        cls.number = re.search(rb"(?m)^  N\(\d+ I\(\$(\d+)\)$", cls.files[LVS])[1]
        cls.trial = cls.root / "trial"
        cls.trial.mkdir()
        cls.original = cls.read(**{})

    @classmethod
    def read(cls, spice=None, lvs=None, source=None):
        (cls.trial / SPICE).write_bytes(cls.files[SPICE] if spice is None else spice)
        (cls.trial / LVS).write_bytes(cls.files[LVS] if lvs is None else lvs)
        return report_check._extraction(cls.trial, cls.project["cell"], source or cls.source)

    def edit(self, name, old, new, count=1):
        self.assertRegex(self.files[name], old)
        changed = re.sub(old, new, self.files[name], count=count)
        self.assertNotEqual(changed, self.files[name])
        return changed

    def renumbered(self, new=b"99"):
        """As another run writes both files."""
        return dict(spice=self.edit(SPICE, rb"\\\$" + self.number + rb"\b", rb"\\$" + new, 0),
                    lvs=self.edit(LVS, rb"(?m)^(  N\(\d+ I\(\$)" + self.number + rb"\)$", rb"\g<1>" + new + b")"))

    def test_number(self):
        self.assertEqual(self.read(**self.renumbered()), self.original)
        self.assertEqual(self.read(**self.renumbered(b"I7")), self.original)

    def test_wrong_spice(self):
        net = rb"\\\$" + self.number
        for label, old, new in (
                ("another number in this file only", net, rb"\\$98"),
                ("connected to GND", net, b"GND"),
                ("GND without its label", rb"(?m)^(XM.*) GND ", rb"\1 \\$98 "),
                ("terminals exchanged", rb"(?m)^(XM\S+) (\S+) (\S+) ", rb"\1 \3 \2 "),
                ("width", rb"W=3.4u", b"W=6.8u"), ("length", rb"L=1u", b"L=2u"),
                ("model", rb" NMOS ", b" PMOS "), ("one device less", rb"(?m)^XM.*\n", b""),
                ("one device more", rb"(?m)^(XM.*\n)", rb"\1\1"), ("ports", rb"(\.SUBCKT NAND2) (\S+) (\S+)", rb"\1 \3 \2")):
            with self.subTest(label):
                self.assertNotEqual(self.read(spice=self.edit(SPICE, old, new)), self.original)

    def test_wrong_database(self):
        """A reader may refuse the file as well."""
        layout = self.files[LVS].index(b"\nH(\n")
        place = re.search(rb"(?m)^  N\((\d+) I\(\$" + self.number, self.files[LVS])[1]
        for label, old, new in (
                ("source on another net", rb"(?m)^   T\(S " + place + rb"\)", b"   T(S 1)"),
                ("drain on this net", rb"(?m)^   T\(D (?!" + place + rb"\))\d+\)", b"   T(D " + place + b")"),
                ("a label", rb"I\(\$" + self.number + rb"\)", b"I(MID)"),
                ("no label", rb"I\(A\)", b"I($98)"),
                ("the same number twice", rb"I\(A\)", b"I($" + self.number + b")"),
                ("width", rb"E\(W 3.4\)", b"E(W 6.8)"),
                ("a shape of the net", rb"(I\(\$" + self.number + rb"\)\n   R\(\w+ \()(-?\d+) ", rb"\g<1>12345 "),
                ("the net it corresponds to", rb"(?m)^(   N\(" + place + rb") \d+ 1\)", rb"\1 1 1)")):
            with self.subTest(label):
                changed = self.edit(LVS, old, new)
                self.assertTrue(label.startswith("the net it") or changed[:layout] != self.files[LVS][:layout])
                try:
                    read = self.read(lvs=changed)
                except Exception as exc:
                    print("refused", label, exc, flush=True)
                else:
                    self.assertNotEqual(read, self.original)

    def test_two_nets(self):
        """Each number stands for one net, in the order of the database."""
        def settle(first, second, wires):
            raw = (f"#%lvsdb-klayout\nJ(\n X(TOP\n  N(1 I(${first}))\n  N(2 I(${second}))\n  N(3 I(OUT))\n )\n)\n"
                   "H(\n X(TOP\n  N(1 I($5))\n )\n)\nZ(\n)\n").encode()
            settled, places = lvs_order.database(raw, self.source)
            text = "* pin \\$7\n.SUBCKT TOP OUT\n" + "\n".join("X$%d %s M" % (i, " ".join(w)) for i, w in enumerate(wires))
            return settled, lvs_order.extracted(text, places)
        a, b, c, d = ("\\$" + n for n in ("7", "9", "30", "31"))
        base = settle(7, 9, [(a, b), (b, "OUT")])
        self.assertIn(b"H(\n X(TOP\n  N(1 I($5))", base[0])  # The schematic keeps its names.
        self.assertEqual(settle(30, 7, [(c, a), (a, "OUT")]), base)
        self.assertEqual(settle(9, 7, [(b, a), (a, "OUT")]), base)
        for wires in ([(b, a), (b, "OUT")], [(a, b), (a, "OUT")], [(a, a), (a, "OUT")], [(a, b), (c, "OUT")]):
            self.assertNotEqual(settle(7, 9, wires), base, wires)
        # A net that combining removed from the database is told apart by its use.
        lone = settle(7, 9, [(c, d), (d, "OUT")])
        self.assertEqual(settle(7, 9, [(d, c), (c, "OUT")]), lone)
        self.assertNotEqual(settle(7, 9, [(c, d), (c, "OUT")]), lone)
        self.assertNotEqual(lone, base)

    def test_label_like_a_number(self):
        """Someone wrote $11 on the metal. That name must not pass for another."""
        source = self.source.dup()
        source.top_cell().shapes(source.layer(48, 10)).insert(pya.Text("$11", 0, 0))
        self.assertNotEqual(self.read(source=source, **self.renumbered()), self.read(source=source))

    def test_audit(self):
        """The whole audit runs the official deck again."""
        path = self.run_dir / "result.json"
        saved = path.read_bytes()

        def audit(spice, lvs):
            data = json.loads(saved)
            for name, raw in ((SPICE, spice), (LVS, lvs)):
                (self.run_dir / name).write_bytes(raw)
                data["report_sha256"][str(self.run_dir / name)] = verify.digest(self.run_dir / name)
            path.write_text(json.dumps(data))
            strict_audit.inspect(self.run_dir, self.expected, attached=self.project)
        try:
            audit(**self.renumbered())
            for wrong in (dict(self.renumbered(), spice=self.files[SPICE]),
                          dict(spice=self.files[SPICE], lvs=self.edit(LVS, rb"E\(W 3.4\)", b"E(W 6.8)"))):
                with self.assertRaisesRegex(ValueError, "LVS database differs"):
                    audit(**wrong)
        finally:
            path.write_bytes(saved)
            for name, raw in self.files.items():
                (self.run_dir / name).write_bytes(raw)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NetNumbers)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Net numbers failed")
