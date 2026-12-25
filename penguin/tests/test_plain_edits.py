# SPDX-License-Identifier: GPL-3.0-or-later
"""Edits of bare PCells after they are placed. All pass and leave marks, see spec.md."""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, main, panel, qt, schematic


class PlainEdits(Drawing):
    example = "inv"

    def rules(self):
        return {v.rule for v in panel.require().issues}

    def test_edits(self):
        self.zoom(-70, -60, 170, 110)
        # M2 waits at (0, 0). A click there would move nothing.
        self.place(M2=(-0.5, 0), M7=(0, 28))
        self.zoom(-30, -20, 60, 60)
        self.box((-11, 15.5), (11, 47), layer="WN")
        self.instance("cont_n", 4, 40)
        whole = self.rules()
        self.assertNotIn("GA.BG", whole)
        # Out of its well and back. The well stays, the PMOS waits for another one.
        self.move_device("M7", 32, 0)
        self.assertIn("GA.BG", self.rules())
        self.assertNotIn("SHORT", self.rules())
        self.shot("outside")
        self.history(1)
        self.menu("cm_undo")
        self.ready()
        self.assertEqual(self.rules(), whole)
        # Deleting the device passes as well, and Undo brings the same PCell back.
        p, before = self.body("M7"), self.revision
        self.assertEqual(self.pick(p.x, p.y), ["cell"])
        self.key(qt.Key_Delete)
        if self.revision == before:
            self.menu("cm_delete")
        self.committed(before)
        self.assertIn("M7", str(panel.require().base.device_fault))
        self.menu("cm_undo")
        self.ready()
        self.assertEqual((self.revision, self.rules()), (before, whole))
        # Another width is a change of the device. LVS judges it, the layout stays usable.
        ed = panel.require()
        self.view.transaction("Change PCell parameters")
        schematic._instances(ed.top, ed.project)[schematic._uid("M2", 0)].change_pcell_parameter("w", 6.0)
        self.view.commit()
        self.pause()
        self.ready()
        self.assertNotEqual(self.revision, before, panel.status.text)
        self.shot("wider")
        self.box((20, 0), (26, 6), layer="M1")
        self.menu("cm_undo")
        self.ready()
        self.menu("cm_undo")
        self.ready()
        self.assertEqual((self.revision, self.rules()), (before, whole))


main(PlainEdits)
