# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""Real clicks with the settings of a first start: everything lands on the grid of the PDK."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pya

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import test_free_edits as free
from penguin import editor, pdk_grid
from test_stock_gui import settle, window

dock = free.dock
GRID = editor.PROCESS.grid_um
SAVED = os.environ.get("PENGUIN_TEST_RC")  # Set in the second run, which starts from the klayoutrc of the PDK.
FIRST = {key: window.get_config(key) for key in ("edit-grid", "grid-micron")}


class PdkGrid(free.FreeEdits):
    def start(self, case="nand", route=True):
        """Like the user: nothing sets a grid, a snap option or a mode."""
        self.assertEqual({key: window.get_config(key) for key in FIRST}, FIRST)
        self.ed = dock.generate(self.files[case])
        self.view = self.ed.view
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.assertTrue(self.ed.free and self.ed.protect)
        if route:
            dock.call(channels.place_and_route, dock)
        self.assertFalse(self.ed.issues, dock.status.text)
        self.show_all()

    def grids(self):
        return [self.view.get_config(key) for key in FIRST]

    def choose(self, key, value):
        """The grid menu and the setup dialog write here."""
        window.set_config(key, value)
        dock.tick()

    def off(self):
        return [v for v in self.ed.base.report(drc=True) if v.rule == "ERR01"]

    def on_grid(self, moved, dx, dy, step=GRID):
        """How far it went, and that it is where the PDK allows it."""
        unit = round(step / self.ed.dbu)
        self.assertEqual((moved.x % unit, moved.y % unit), (0, 0), str(moved))
        far = max(abs(moved.x * self.ed.dbu - dx), abs(moved.y * self.ed.dbu - dy))
        # Both ends are whole pixels, and Smart snap may take up to ten more.
        near = step + (12 if dock.snap.checked else 2) / self.view.viewport_trans().mag
        self.assertLessEqual(far, near, f"{moved} instead of ({dx}, {dy}) µm")
        self.assertFalse(self.off())

    def wire(self):
        """A long vertical M1 wire. Nothing else is under its center."""
        shapes = self.ed.top.shapes(self.ed.top.layout().find_layer(*editor.LAYERS["M1"]))
        return max((s for s in shapes.each() if not s.is_text()), key=lambda s: s.bbox().height())

    def take(self, x, y):
        self.view.clear_object_selection()
        self.mode("select")
        self.mouse(x, y)

    def test_the_first_start_has_the_grid_of_the_pdk(self):
        self.assertFalse(pdk_grid.fits(FIRST["grid-micron"], GRID), FIRST)
        self.assertEqual(float(FIRST["grid-micron"]), .005 if SAVED else .001)
        self.start()
        self.assertEqual(self.grids(), ["", f"{GRID:g}"])
        # The settings that KLayout saves are as they were.
        self.assertEqual({key: window.get_config(key) for key in FIRST}, FIRST)

    def test_moving_a_device(self):
        self.start()
        self.addCleanup(setattr, dock.snap, "checked", True)
        at, old = self.grip("M1"), self.unit("M1").trans.disp
        for dock.snap.checked in (True, False):
            for dx, dy in ((3.013, 0), (-7.218, 4.391), (0, -20.337)):
                passed, before, _ = self.act("move", at.x, at.y, dx, dy)
                self.assertTrue(passed, dock.status.text)
                self.on_grid(self.unit("M1").trans.disp - old, dx, dy)
                self.undo(before)

    def test_moving_a_wire(self):
        self.start()
        for action in ("move", "partial"):
            wire = self.wire()
            box, at = wire.bbox(), wire.dbbox().center()
            x = at.x if action == "move" or wire.is_path() else wire.dbbox().right
            passed, before, _ = self.act(action, x, at.y, 2.013, 0)
            self.assertTrue(passed, dock.status.text)
            layer = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])
            moved = min((s.bbox() for s in self.ed.top.shapes(layer).each() if s.bbox().height() > box.height() // 2),
                        key=lambda b: abs(b.right - box.right - 2013))
            self.on_grid(pya.Vector(moved.right - box.right, 0), 2.013, 0)
            self.undo(before)

    def test_drawing_and_pasting(self):
        self.start()
        top = self.ed.top.bbox().to_dtype(self.ed.dbu)
        x, y = top.right + 5.013, top.bottom + .027
        layer = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])
        self.assertTrue(self.draw_box("M1", x, y, 4.018, 6.033), dock.status.text)
        box = max((s for s in self.ed.top.shapes(layer).each()), key=lambda s: s.bbox().right).bbox()
        self.on_grid(box.p1 - pya.Point(), x, y)
        self.on_grid(box.p2 - box.p1, 4.018, 6.033)
        self.take(x + 2, y + 3)
        self.assertEqual(self.view.selection_size(), 1)
        self.command("cm_copy")
        self.command("cm_paste")
        self.rest()
        self.show_all()
        self.assertFalse(self.off())
        self.view.set_config("edit-path-width", "2")
        self.mode("path")
        before, points = self.revision(), [(x + 15.013, y), (x + 15.013, y + 12.021)]
        self.show_all()
        self.view.zoom_box(pya.DBox(x - 5, y - 5, x + 30, y + 20))
        settle()
        self.mouse(*points[0])
        self.mouse(*points[1], double=True)
        self.rest()
        self.assertNotEqual(self.revision(), before, dock.status.text)
        path = max((s for s in self.ed.top.shapes(layer).each()), key=lambda s: s.bbox().right)
        self.on_grid(path.bbox().p2 - path.bbox().p1, 2, 12.021, step=.1)

    def test_the_arrow_keys(self):
        self.start()
        at, name = self.grip("M1"), "M1"
        self.take(at.x, at.y)
        self.assertEqual(self.view.selection_size(), 1)
        self.view.zoom_box(pya.DBox(at.x - 1, at.y - 1, at.x + 1, at.y + 1))  # One step is one grid here.
        self.mode("move")  # The arrows belong to this tool.
        old = self.unit(name).trans.disp
        self.key(pya.Qt.Key_Right)
        self.rest()
        moved = self.unit(name).trans.disp - old
        self.assertEqual((moved.x, moved.y), (round(GRID / self.ed.dbu), 0))
        self.assertFalse(self.off())

    def test_a_multiple_chosen_by_the_user_stays(self):
        self.start()
        for key, value in FIRST.items():  # Last cleanup first: the next test starts anew.
            self.addCleanup(window.set_config, key, value)
        self.addCleanup(window.set_config, "edit-grid", "global")
        for key in FIRST:
            for value in ("0.1", "0.5", "0.05", "0.1,0.5"):
                if key == "grid-micron" and "," in value:
                    continue
                self.choose(key, value)
                self.assertEqual(self.view.get_config(key), value)
            for value in ("0.01", "0.12", "0.005"):
                self.choose(key, value)
                self.assertEqual((self.view.get_config(key), window.get_config(key)), (f"{GRID:g}", value))
            self.choose(key, FIRST[key] or "global")  # The dialog writes this word.
        self.choose("edit-grid", "none")
        self.assertEqual(self.view.get_config("edit-grid"), f"{GRID:g}")
        self.choose("edit-grid", "global")
        self.assertEqual(self.grids(), ["global", f"{GRID:g}"])
        self.choose("grid-micron", "0.5")
        self.addCleanup(setattr, dock.snap, "checked", True)
        dock.snap.checked = False
        at, old = self.grip("M1"), self.unit("M1").trans.disp
        passed, before, _ = self.act("move", at.x, at.y, 3.213, 0)
        self.assertTrue(passed, dock.status.text)
        # KLayout puts the origin of a cell on the grid, not the distance.
        new = self.unit("M1").trans.disp
        self.assertEqual((new.x % 500, new.y % 500), (0, 0), str(new))
        self.assertLessEqual(abs(new.x - old.x - 3213), 750)
        self.assertFalse(self.off())

    def test_other_technologies_keep_their_grid(self):
        self.start()
        window.create_layout("", 1)
        self.addCleanup(window.close_current_view)
        dock.tick()
        other = window.current_view()
        self.assertEqual({key: other.get_config(key) for key in FIRST}, FIRST)
        # The value comes from the process, not from this module.
        mine = pdk_grid.PdkGrid(window)
        with patch.object(pdk_grid, "current", return_value=SimpleNamespace(grid_um=.02)):
            mine.apply(self.view)
        self.assertEqual(self.view.get_config("grid-micron"), f"{GRID:g}", "Only its own values are replaced")
        self.view.set_config("grid-micron", FIRST["grid-micron"])
        with patch.object(pdk_grid, "current", return_value=SimpleNamespace(grid_um=.02)):
            mine.apply(self.view)
        self.assertEqual(self.view.get_config("grid-micron"), "0.02")
        with patch.object(pdk_grid, "current", side_effect=ValueError):
            mine.apply(self.view)
        self.assertEqual(self.view.get_config("grid-micron"), FIRST["grid-micron"])


def again():
    """The same with the klayoutrc that the PDK installs."""
    root = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory() as home:
        shutil.copy(Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/klayout/klayoutrc", home)
        settings = Path(home) / "klayoutrc"
        settings.chmod(0o600)
        run = subprocess.run([root / "penguin/run", "-z", "-r", __file__], timeout=400, text=True,
                             env={**os.environ, "PENGUIN_HOME": home, "PENGUIN_TEST_RC": "1"},
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        kept = "<grid-micron>0.005</grid-micron>" in settings.read_text()
    print(run.stdout, "Settings kept:", kept)
    return run.returncode == 0 and "PDK GRID PASS" in run.stdout and kept


if __name__ == "__main__":
    names = [n for n in vars(PdkGrid) if n.startswith("test_")]
    suite = unittest.TestSuite(map(PdkGrid, names))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() or not (SAVED or again()):
        raise RuntimeError("PDK grid failed")
    print("PDK GRID PASS")
