# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
# penguin: default devices
"""#481 In a child cell, a moved device snaps as in a top cell: the cases of test_device_snap and test_device_rate.

The parent has the cell turned, mirrored and in another block. Synthetic Qt events, offscreen.
"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import child_cell
import test_device_place as place
import test_device_rate as rate
import test_device_snap as snap
from test_device_place import D, editor, hooks, panel


class ChildDevices(child_cell.InChild, snap.DeviceSnap):
    pass


class ChildPlaces(child_cell.InChild, place.DevicePlace):
    def test_no_snap_into_parent(self):
        """#530 No device, moved or new, snaps closer to the outline of the parent than a rule allows."""
        for tool in "move", "instance":
            for index, name in enumerate(child_cell.POSES):
                # Metal or active area of the parent, this far from the device where that of the child holds it.
                for layer, short, snaps in ((None, 0, True), ("M1", 100, False), ("M1", 0, True), ("AN", 100, False), ("AN", 0, True)):
                    with self.subTest(name, tool=tool, layer=layer, short=short):
                        self.start("M2", (30, 14), dict(M3=(0, 0)), (), D(-22, -18, 24, 20))
                        panel.context.choice.currentIndex = index
                        unit = self.find("M2")
                        if layer:
                            space = max(d for _, a, b, d in self.ed.base.process.move_spacings() if a == b == layer)
                            own = unit.cell.bbox(self.layout.find_layer(*editor.LAYERS[layer])).moved(8000, 0)
                            right = own.left - space + short
                            self.metal_in_parent(name.rpartition("/")[2], place.pya.Box(right - 3000, own.bottom - 500, right, own.top + 500), layer=layer)
                            self.assertEqual(panel.context.current().path, "PARENT/" + name)
                        at = 8 + 5 * self.pixel, .3
                        if tool == "move":
                            self.grab()
                            self.hover(at[0] + 4, at[1])
                            x, held = self.hover(*at)[0][0], hooks.move.devices.held
                        else:
                            self.new(unit.cell.name)
                            for p in (at[0] + 4, at[1]), at:
                                self.send(place.pya.QEvent.MouseMove, *p)
                            x, held = place.spy.array.cplx_trans.disp.x / 1000, hooks.placement.placer.held
                        if snaps:
                            self.assertEqual((x, 0 in held.rules), (8, True), panel.status.text)
                        else:
                            self.assertGreater(x, 8 + 3 * self.pixel, panel.status.text)
                            self.assertFalse(held and 0 in held.rules)
                        self.view.cancel()
                    self.doCleanups()

    def new(self, cell):
        """Take a cell with the Instance tool."""
        for key, value in (("lib-name", ""), ("cell-name", cell), ("pcell-parameters", ""), ("array", "false"),
                           ("place-origin", "true"), ("angle", "0"), ("mirror", "false"), ("scale", "1")):
            self.view.set_config("edit-inst-" + key, value)
        self.view.switch_mode("instance")
        rate.gui.settle()


if __name__ == "__main__":
    names = [n for n in vars(snap.DeviceSnap) if n.startswith("test_") and n != "test_without_schematic"]
    names += ["test_rates", "test_kept"]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, ChildDevices)
    suite.addTest(ChildPlaces("test_no_snap_into_parent"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Child devices failed")
