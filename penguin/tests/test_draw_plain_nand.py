# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw a NAND2 the way one does in a stock KLayout: bare PCells, one well, one tap each."""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, main, panel, schematic


class PlainNand(Drawing):
    example = "nand"

    def open(self):
        return {v.nets[0]: v.message for v in panel.require().issues if v.rule == "OPEN"}

    def rules(self):
        return {v.rule for v in panel.require().issues}

    def test_draw(self):
        self.zoom(-70, -60, 170, 110)
        self.shot("start")
        # Nothing but the PCells of the PDK comes from the schematic.
        for inst in schematic._instances(self.ed.top, self.ed.project).values():
            self.assertEqual((inst.is_pcell(), inst.cell.library().name()), (True, "TR-1um"))
        self.place(M3=(0, 0), M2=(12, 0), M7=(0, 28), M1=(12, 28))
        for name, x, y in (("A", -10, 9), ("B", 5, 9), ("Y", 20, 9), ("VDD", 4, 45), ("GND", -2, -10)):
            self.move_port(name, x, y)
        self.zoom(-20, -18, 40, 52)
        self.shot("placed")
        # Unfinished, not wrong: no short, and the missing body contacts are open nets.
        self.assertNotIn("SHORT", self.rules())
        self.assertNotIn("MISSING", self.rules())
        self.assertIn("no N well for", self.open()["VDD"])
        self.assertIn("no P+ tap for", self.open()["GND"])
        # The gates: poly between both devices, and a contact beside it.
        for low, high in (("M3.G", "M7.G"), ("M2.G", "M1.G")):
            a, b = self.at(low), self.at(high)
            x = a.x
            self.box((a.x - .5, a.y + .6), (b.x + .5, b.y - .6), layer="GC")
            self.box((x - 1.7, 7.7), (x + .5, 10.3), layer="GC")
            self.instance("cont_g", x - 1.7, 9)
        self.shot("gates")
        # One box around both PMOS does not count as a change of them.
        self.box((-11, 15.5), (23, 47), layer="WN")
        self.shot("well")
        self.assertNotIn("GA.BG", self.rules())
        self.assertNotIn("no N well", self.open()["VDD"])
        self.instance("cont_n", 4, 40)
        self.instance("cont_p", 4, -10)
        self.assertNotIn("no P+ tap", self.open().get("GND", ""))
        self.shot("taps")
        self.path((-2, 0), (-2, -10), (4, -10), width=1.8)
        self.path((2, 0), (10, 0), width=1.8)
        self.path((-10, 9), (-1.7, 9), width=1.8)
        self.path((5, 9), (10.3, 9), width=1.8)
        self.path((-2, 28), (-2, 40), (10, 40), (10, 28), width=1.8)
        self.path((4, 40), (4, 45), width=1.8)
        self.path((14, 0), (14, 28), width=1.8)
        self.path((2, 28), (2, 19), (14, 19), width=1.8)
        self.path((14, 9), (20, 9), width=1.8)
        self.history(3)
        self.finish()
        # The workers behind a save and a saved result need the PCells of the PDK too.
        saved = Path(panel.report["directory"]) / "result.json"
        panel.restore.start(saved)
        self.background()
        panel.invalidate_report("")
        self.dialog("Export", self.folder / "again.gds")
        self.background()

    def background(self):
        end = time.monotonic() + 60
        while not panel.report and time.monotonic() < end:
            self.pause(.05)
        self.assertTrue(panel.report, panel.status.text)
        self.assertEqual((panel.report["drc_count"], panel.report["port_error"], panel.report["lvs_match"]),
                         (0, "", True))


main(PlainNand)
