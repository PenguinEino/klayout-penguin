# SPDX-License-Identifier: GPL-3.0-or-later
"""Native Move By and canvas moves of an Xschem port in the routed inverter."""
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, schematic, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_move_veto import MoveVeto, gui, hooks, panel, window


class PortMove(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        MoveVeto.setUpClass()
        cls.addClassCleanup(MoveVeto.doClassCleanups)

    def setUp(self):
        case = self.case = MoveVeto("test_linked_save_signoff_and_redo")
        self.addCleanup(case.doCleanups)
        case.folder = case.folder / self._testMethodName
        case.folder.mkdir()
        case.fixture(linked=True)
        self.ed, self.view = case.ed, case.view
        self.view.zoom_box(pya.DBox(-5, -5, 23, 6))
        gui.settle()
        case.mouse(-1.2, -1.2)
        obj, = self.view.object_selection
        self.uid = obj.shape.property(schematic._ID)
        self.assertEqual(schematic._ports(case.top, self.ed.project)[self.uid].text_string, "A")
        self.assertEqual(obj.shape.bbox(), pya.Box(-1500, -1500, 1500, 1500))

    def move_by(self, x):
        errors = []

        def displace():
            dialog = gui.app.activeModalWidget()
            try:
                fields = {w.objectName: w for w in gui.app.allWidgets() if w.isVisible()}
                fields["disp_x_le"].text = str(x)
                fields["disp_y_le"].text = "0"
                dialog.accept()
            except Exception as exc:
                errors.append(exc)
                if dialog:
                    dialog.reject()

        timer = pya.QTimer(panel.widget)
        timer.singleShot = True
        timer.timeout += displace
        timer.start(40)
        window.call_menu("cm_sel_move")
        gui.settle()
        panel.tick()
        if errors:
            raise errors[0]

    def unchanged(self, before):
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertIn(self.uid + ": move the port pad and label together", panel.status.text)
        self.assertEqual(self.case.state(), before)
        obj, = self.view.object_selection
        self.assertEqual(obj.shape.property(schematic._ID), self.uid)
        self.assertTrue(panel.focus)

    def test_move_by(self):
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.assertEqual(self.ed.mode, mode)
            before = self.case.state()
            self.move_by(3.2)
            self.unchanged(before)
        # A small displacement still contains the original label.
        panel.mode.currentText = "Enforce"
        self.move_by(-0.5)
        self.roundtrip(-500, 0)

    def test_drag(self):
        self.case.mode("move")
        self.case.mouse(-1.2, -1.2)
        before = self.case.state()
        self.case.mouse(2, -1.2, click=False)
        self.assertEqual(len(hooks.faults), 1, panel.status.text)
        fault, = hooks.faults
        self.assertEqual((fault.rule, fault.nets, fault.box),
                         ("INVALID", ("A",), pya.Box(1700, -1500, 4700, 1500)))
        self.case.mouse(2, -1.2)
        self.unchanged(before)

    def test_move_label_and_pad(self):
        # The label lies under a routed conductor. Select the exact text.
        label = schematic._ports(self.case.top, self.ed.project)[self.uid]
        item = pya.ObjectInstPath()
        item.cv_index = self.view.active_cellview_index
        item.top = self.case.top.cell_index()
        item.layer = self.case.top.layout().find_layer(*editor.LABELS[schematic.process.PORT_LAYER])
        item.shape = label
        self.view.object_selection = [*self.view.object_selection, item]
        self.assertEqual(self.view.selection_size(), 2)
        self.move_by(-1.6)
        self.roundtrip(-1600, -1600)

    def roundtrip(self, pad_x, label_x):
        self.assertFalse(self.ed.guard.vetoed, panel.status.text)
        self.assertEqual((self.case.witness.starts, self.case.witness.checks), (1, 1))
        top = self.case.top

        def positions():
            layer = top.layout().find_layer(*editor.LAYERS[schematic.process.PORT_LAYER])
            pad, = (s for s in top.shapes(layer).each() if s.property(schematic._ID) == self.uid)
            label = schematic._ports(top, self.ed.project)[self.uid]
            return pad.bbox().center().x, label.text.trans.disp.x

        self.assertEqual(positions(), (pad_x, label_x))
        self.assertNotEqual(verify.revision(top), verify.digest(self.case.saved))
        window.cm_undo()
        gui.settle()
        self.assertEqual(positions(), (0, 0))
        window.cm_redo()
        gui.settle()
        self.assertEqual(positions(), (pad_x, label_x))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PortMove)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise SystemExit(1)
