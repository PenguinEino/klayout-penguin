# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-project Paste where the source master is named like the destination top."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import pya
from penguin import schematic, ui, verify

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "tests"), str(root / "xschem")]
from test_move_veto import Witness, gui, window
import examples

panel = ui.panel
UID = "pg1:x1:block"
NOTE = pya.Box(-5400, -1800, -4700, -1400)


def settle():
    gui.settle()
    panel.tick()
    gui.settle()


class RecursiveCopy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        if os.environ.get("PENGUIN_RESULTS"):
            cls.folder = Path(tempfile.mkdtemp(prefix="recursive-copy-", dir=os.environ["PENGUIN_RESULTS"]))
            gui.results = cls.folder
        gui.StockGui.setUpClass()
        cls.target = examples.make(cls.folder / "destination")["hierarchy"]
        # Two independent schematics. The local inverter in Outer has the
        # same name as the other project's top, with the real symbol order.
        src = cls.folder / "source"
        src.mkdir()
        pdk = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
        for ext in ("sym", "sch"):
            shutil.copyfile(pdk / f"INV_X1.{ext}", src / f"InverterChain.{ext}")
        cls.source = src / "Outer.sch"
        cls.source.write_text(Path(cls.target).read_text().replace("INV_X1.sym", "InverterChain.sym"))

    def setup_copy(self, mode, mixed):
        app = pya.Application.instance()
        app.set_config("edit-hier-copy-mode", mode)
        ed = panel.generate(self.target)
        self.addCleanup(window.close_current_view)
        view, top = ed.view, ed.top
        self.addCleanup(view.cancel)
        self.assertEqual(top.name, "InverterChain")
        self.assertEqual(schematic._instances(top, ed.project)[UID].cell.name, "INV_X1")
        note_layer = top.layout().layer(255, 0)
        panel.protected.checked = True
        panel.mode.currentText = "Enforce"
        view.add_missing_layers()
        view.max_hier()
        view.zoom_fit()
        view.switch_mode("select")
        settle()
        source = panel.generate(self.source)
        try:
            v = source.view
            v.set_config("edit-hier-copy-mode", mode)
            inst = schematic._instances(source.top, source.project)[UID]
            self.assertEqual(inst.cell.name, top.name)
            selector = pya.ObjectInstPath()
            selector.cv_index, selector.top = v.active_cellview_index, source.top.cell_index()
            selector.append_path(pya.InstElement.new_i(inst))
            items = [selector]
            if mixed:
                layer = source.top.layout().layer(255, 0)
                marker = source.top.shapes(layer).insert(NOTE)
                marker.set_property(81, "note")
                other = pya.ObjectInstPath()
                other.cv_index, other.top = selector.cv_index, selector.top
                other.layer, other.shape = layer, marker
                items.append(other)
            v.add_missing_layers()
            v.max_hier()
            v.zoom_fit()
            v.switch_mode("select")
            settle()
            v.object_selection = items
            self.assertEqual(v.selection_size(), len(items))
            window.call_menu("cm_copy")
            gui.settle()
        finally:
            window.close_current_view()
        settle()
        self.assertIs(panel.require(), ed)
        self.assertTrue(ed.protect)
        view.save_as(view.active_cellview_index, str(self.folder / (self._testMethodName + ".gds")),
                     pya.SaveLayoutOptions())
        view.clear_transactions()
        settle()
        self.assertFalse(view.is_dirty())
        self.assertTrue(top.shapes(note_layer).is_empty())
        w = Witness()
        w.watch(top.layout())
        self.addCleanup(w.detach)
        view.on_geometry_changed += w.changed

        def disconnect():
            view.on_geometry_changed -= w.changed

        self.addCleanup(disconnect)
        return ed, note_layer, w

    def paste(self, mode, mixed, command="cm_paste"):
        ed, layer, witness = self.setup_copy(mode, mixed)
        view, top = ed.view, ed.top
        before = verify.revision(top)
        manager = window.manager()
        window.call_menu(command)
        gui.settle()
        # A rejected deep interactive paste must not enter a live drag.
        self.assertFalse(view.is_transacting())
        settle()
        gui.record(mode=mode, mixed=mixed, command=command, witness=witness.counts(),
                   dirty=view.is_dirty(), status=panel.status.text)
        self.assertEqual(top.child_instances(), 2)
        if mode == "1":
            # Deep copy creates a new master and would duplicate x1.
            self.assertTrue(ed.guard.vetoed)
            self.assertIn(UID, panel.status.text)
            self.assertEqual(witness.counts(), (0, 0, 0))
        else:
            # Shallow copy resolves by name. KLayout skips the recursive
            # instance, so independent shapes must still be pasted.
            self.assertFalse(ed.guard.vetoed, panel.status.text)
            if mixed:
                item, = top.shapes(layer).each()
                self.assertEqual((item.box, item.property(81)), (NOTE, "note"))
                self.assertTrue(view.is_dirty())
                self.assertTrue(manager.has_undo())
                after = verify.revision(top)
                self.assertNotEqual(after, before)
                window.call_menu("cm_undo")
                settle()
                self.assertEqual(verify.revision(top), before)
                window.call_menu("cm_redo")
                settle()
                self.assertEqual(verify.revision(top), after)
                return
        self.assertEqual(verify.revision(top), before)
        self.assertFalse(view.is_dirty() or view.active_cellview().is_dirty())
        if mode == "1":
            self.assertFalse(manager.has_undo() or manager.has_redo())
        elif manager.has_undo():
            # The native shallow path may record an empty Paste transaction.
            self.assertEqual(witness.changes, 0)
            window.call_menu("cm_undo")
            settle()
            self.assertEqual(verify.revision(top), before)
            window.call_menu("cm_redo")
            settle()
            self.assertEqual(verify.revision(top), before)

    def test_deep(self):
        self.paste("1", False)

    def test_deep_mixed(self):
        self.paste("1", True)

    def test_deep_interactive(self):
        self.paste("1", False, "cm_paste_interactive")

    def test_shallow(self):
        self.paste("0", False)

    def test_shallow_mixed(self):
        self.paste("0", True)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RecursiveCopy)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Recursive copy preflight failed")
