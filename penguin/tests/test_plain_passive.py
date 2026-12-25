# SPDX-License-Identifier: GPL-3.0-or-later
"""The same GDS and .sch give the same DRC and LVS results without Penguin: diode and capacitor."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plain_flow import PlainFlow, main

# What the symbols of the PDK would compute with expr_eng().
DIODE = "a=12.96p p=14.4u a_ratio=1 p_ratio=1"
CAPACITOR = "a=812.25p p=114u c=487.35f"


class Passive(PlainFlow):
    def test_passive(self):
        """Xschem 3.4.7 has no expr_eng(), which the PDK uses for D and C.

        The plain LVS cannot read this netlist, so nothing is confirmed there.
        With numbers in the schematic both flows work and agree.
        """
        sch = self.files["passive"]
        _, plain = self.compare(sch, "passive")
        self.assertIn("expr_eng(", plain.netlist)
        self.assertIsNone(plain.lvs, "The plain flow reads expr_eng() now. Compare the results here.")
        self.assertIn("NetlistSpiceReaderDelegate", plain.log)
        text = sch.read_text()
        for old, new in (("model=DN w=3.6u l=3.6u", DIODE), ("model=DP w=3.6u l=3.6u", DIODE),
                         ("model=F_CSIO x=28.5u y=28.5u", CAPACITOR)):
            self.assertEqual(text.count(old), 1)
            text = text.replace(old, old + " " + new)
        fixed = self.root / "numbers" / sch.name
        fixed.parent.mkdir()
        fixed.write_text(text)
        for cut in (False, True):
            report, plain = self.compare(fixed, "numbers" + "-cut" * cut, cut)
            self.assertNotIn("expr_eng(", plain.netlist)
            self.assertIs(plain.lvs, report["lvs_match"], plain.log[-1500:])


main(Passive)
