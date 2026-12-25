# SPDX-License-Identifier: GPL-3.0-or-later
"""Pick up unplaced units with canvas events, place them all and run signoff."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

import pya
from penguin import editor, placement, schematic, staging, stock_preview, ui, verify, wording

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "xschem"), str(package / "tests")]
import channels
from real_keys import CONTROL, SHIFT, press
import examples
import test_stock_gui
from test_stock_gui import StockGui, settle, window, qt, app, B, P

T = pya.Trans
UNDO, REDO = ("Z", CONTROL), ("Z", CONTROL | SHIFT)
dock = ui.panel


class PickUp(unittest.TestCase):
    mouse, mode, key, command = StockGui.mouse, StockGui.mode, StockGui.key, StockGui.command

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = temp.name
        if os.environ.get("PENGUIN_RESULTS"):
            test_stock_gui.results = Path(tempfile.mkdtemp(prefix="pickup-", dir=os.environ["PENGUIN_RESULTS"]))
        cls.files = examples.make(temp.name)
        StockGui.setUpClass()

    def fixture(self, case):
        self.ed = dock.generate(self.files[case])
        self.view = self.ed.view
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.addCleanup(dock.placement.pickup.stop)
        for key, value in (("edit-grid", "0.5"), ("edit-snap-to-objects", "false"),
                           ("edit-move-angle-mode", "any")):
            self.view.set_config(key, value)
        dock.mode.currentText = "Enforce"
        dock.protected.checked = True
        box = self.ed.top.bbox().to_dtype(self.ed.dbu)
        self.view.zoom_box(pya.DBox(box.left - 20, box.bottom - 20, box.right + 100, box.top + 100))
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.mouse(0, 0, click=False)
        self.place = dock.placement
        self.pick = self.place.pickup

    def units(self):
        return schematic._instances(self.ed.top, self.ed.project)

    def unit(self, name):
        return next(inst for _, label, inst in placement.entries(self.ed.top, self.ed.project) if label == name)

    def pending(self):
        return {label for _, label, inst in placement.entries(self.ed.top, self.ed.project) if staging.staged(inst)}

    def rows(self):
        """The list in the dialog, as shown."""
        self.place.open()
        texts = [self.place.units.item(i).text.split() for i in range(self.place.units.count)]
        self.place.dialog.hide()
        return {t[1] for t in texts if t[0] == "Staged"}

    def start(self, *names, together=False):
        dock.buttons["Place"].click()
        for name in names:
            index = next(i for i, row in enumerate(self.place.rows) if row[1] == name)
            self.place.units.item(index).setSelected(True)
        self.place.together.checked = together
        self.place.pick.click()
        settle()
        self.assertTrue(self.pick.active, dock.status.text)
        self.assertFalse(self.place.dialog.isVisible())

    def held(self):
        return [self.pick.names[uid] for uid in self.pick.queue[self.pick.index]]

    def target(self, left, bottom):
        """Where the pointer must be to bring the held units to this corner, in µm."""
        units = self.units()
        box = pya.Box()
        for uid in self.pick.queue[self.pick.index]:
            box += units[uid].bbox()
        box = box.to_dtype(self.ed.dbu)
        p = dock.tracking.pointer
        x, y = min(max(p.x, box.left), box.right), min(max(p.y, box.bottom), box.top)
        return x + left - box.left, y + bottom - box.bottom

    def drop(self, left, bottom, *, click=True):
        point = self.target(left, bottom)
        self.mouse(*point, click=click)
        settle()
        return point

    def signoff(self):
        self.view.cancel()
        dock.tick()
        channels.route_placed(self.ed)
        report = verify.run(self.ed.top, self.ed.project, self.folder)
        self.assertEqual(report["drc_count"], 0, report["directory"])
        self.assertTrue(report["lvs_match"], report["directory"])

    def place_all(self, case):
        self.fixture(case)
        names = [label for _, label, _ in placement.entries(self.ed.top, self.ed.project)]
        cells = {name: self.unit(name).cell_index for name in names}
        self.start()
        x = self.ed.top.bbox().right * self.ed.dbu + 20
        for count in range(len(names), 0, -1):
            self.assertTrue(self.pick.active)
            name, = self.held()
            self.assertEqual(len(self.pending()), count)
            width = self.unit(name).bbox().width() * self.ed.dbu
            self.drop(x, 20)
            self.assertNotIn(name, self.pending(), dock.status.text)
            x += width + 20
        self.assertFalse(self.pick.active)
        self.assertFalse(self.pending())
        self.assertEqual(cells, {name: self.unit(name).cell_index for name in names})
        # One Undo returns exactly the last unit.
        self.command("cm_undo")
        self.assertEqual(len(self.pending()), 1)
        self.assertEqual(self.rows(), self.pending())
        self.command("cm_redo")
        self.assertFalse(self.pending())
        self.signoff()

    def test_inverter(self):
        self.place_all("inv")

    def test_differential(self):
        self.place_all("differential")

    def test_order_skip_back_and_escape(self):
        self.fixture("differential")
        names = [label for _, label, _ in placement.entries(self.ed.top, self.ed.project)]
        first, second, third = names[2], names[0], names[1]
        self.start(first, second, third)
        self.assertEqual(self.held(), [first])
        self.key(qt.Key_Tab)
        self.assertEqual(self.held(), [second])
        right = self.ed.top.bbox().right * self.ed.dbu
        self.drop(right + 30, 20)
        self.assertNotIn(second, self.pending())
        self.assertEqual(self.held(), [third])
        self.key(qt.Key_Backtab, qt.ShiftModifier)
        self.assertEqual(self.held(), [second])
        self.key(qt.Key_Backtab, qt.ShiftModifier)
        self.assertEqual(self.held(), [first])
        before = {n: str(self.unit(n).trans) for n in names}
        self.mouse(right * 0.5, 60, click=False)
        self.key(qt.Key_Escape)
        self.assertFalse(self.pick.active)
        self.assertEqual({n: str(self.unit(n).trans) for n in names}, before)
        self.assertEqual(self.pending(), set(names) - {second})
        self.assertEqual(self.rows(), self.pending())
        self.command("cm_undo")
        self.assertEqual(self.pending(), set(names))

    def test_hint_in_a_narrow_window(self):
        """What is needed most stays readable for as long as a unit is held, whatever its name is."""
        self.addCleanup(setattr, wording, "language", wording.language)
        self.addCleanup(window.resize, window.width, window.height)
        window.resize(1060, 720)
        line = dock.bottom.message

        def readable(point=None):
            if point:
                self.mouse(*point, click=False)
            time.sleep(.13)  # A Move at rest is checked once more.
            settle()
            dock.tick()
            self.assertTrue(line.isVisible(), dock.status.text)
            shown = line.text.rstrip("…")
            self.assertEqual([w for w in words if w not in shown], [], (line.text, line.width))
            self.assertEqual(line.styleSheet, "")
        for language, words in (("ja", ("クリックで置く", "R 回転", "Esc 終わる")),
                                ("en", ("Click places", "R rotates", "Esc ends"))):
            wording.language = language
            for together, mode in ((False, editor.WHILE_DRAWING), (True, editor.WHILE_DRAWING), (False, "Enforce")):
                with self.subTest(language=language, together=together, mode=mode):
                    self.fixture("differential")
                    dock.mode.currentText = mode
                    self.start(together=together)
                    self.assertEqual(window.width, 1060)
                    right = self.ed.top.bbox().right * self.ed.dbu
                    readable()
                    for x in (0, 10, 30):  # Also on top of other devices.
                        readable((x, 20))
                    if not together:
                        first = self.held()
                        self.drop(right + 30, 20)
                        self.assertNotEqual(self.held(), first)
                        readable()
                        readable((right + 40, 25))
                    self.pick.stop()
                    self.view.cancel()

    def test_undo_after_the_end(self):
        """With the real keys: after Escape or another tool, Undo returns the unit that has landed."""
        self.fixture("differential")
        names = [label for _, label, _ in placement.entries(self.ed.top, self.ed.project)]

        def focus():  # Offscreen it stays in the closed dialog.
            window.activateWindow()
            self.canvas.setFocus()
            settle()

        for end in (lambda: press(int(qt.Key_Escape)), lambda: self.mode("select"), lambda: self.mode("box")):
            self.start(*names[:2])
            self.drop(self.ed.top.bbox().right * self.ed.dbu + 30, 20)
            left = self.pending()
            self.assertEqual(left, set(names) - {names[0]})
            self.mouse(30, 60, click=False)
            focus()
            press(*UNDO)  # The unit on the pointer
            self.assertFalse(self.pick.active)
            self.assertEqual(self.pending(), left)
            self.start(names[1])
            self.mouse(30, 60, click=False)
            focus()
            end()
            settle()
            self.assertFalse(self.pick.active)
            press(*UNDO)
            self.assertEqual(self.pending(), set(names))
            press(*REDO)
            self.assertEqual(self.pending(), left)
            press(*UNDO)

    def test_turn(self):
        self.fixture("inv")
        self.start("M7")
        old = self.unit("M7").trans
        self.mouse(30, 40, click=False)
        self.key(ord("R"))
        self.key(ord("F"))
        right = self.ed.top.bbox().right * self.ed.dbu
        self.mouse(right + 60, 60)
        self.assertFalse(self.pending() & {"M7"}, dock.status.text)
        new = self.unit("M7").trans
        self.assertEqual(new.is_mirror(), not old.is_mirror())
        self.assertEqual((new.rot - old.rot) % 2, 1)

    def test_blocked(self):
        """An illegal click changes nothing and the unit stays on the pointer."""
        self.fixture("inv")
        self.start("M7")
        right = self.ed.top.bbox().right * self.ed.dbu
        self.drop(right + 60, 0)
        placed = self.unit("M7").bbox().to_dtype(self.ed.dbu)
        editor.put(self.ed.top, "A", {"M1": pya.Region(B(300000, 0, 340000, 40000))})
        dock.tick()
        self.start("M2")
        original = verify.revision(self.ed.top)
        # Too close to the other well, then on foreign metal.
        for left, bottom, words in ((placed.right + 1, 0, ("WN", "Short")), (310, 10, ("Short",))):
            self.view.zoom_box(pya.DBox(left - 60, bottom - 60, left + 60, bottom + 60))
            settle()
            self.mouse(left - 40, bottom - 40, click=False)
            self.drop(left, bottom)
            self.assertEqual(verify.revision(self.ed.top), original)
            self.assertTrue(self.pick.active)
            self.assertEqual(self.pending(), {"M2"})
            # The reason for it, not the keys.
            self.assertTrue(dock.notice.styleSheet and "Esc" not in dock.notice.text, dock.notice.text)
            self.assertTrue(any(w in dock.status.text for w in words), dock.status.text)
            dock.tick()
            self.assertTrue(self.pick.active)
            self.mouse(left - 41, bottom - 40, click=False)
            self.assertIs(stock_preview.hooks.ed, self.ed)
        # The same gesture goes on to a legal place.
        self.view.zoom_box(pya.DBox(placed.right, -40, placed.right + 120, 80))
        settle()
        p = dock.tracking.pointer
        self.mouse(placed.right + 80, 40)
        self.assertFalse(self.pending(), dock.status.text)
        self.assertFalse(self.pick.active)

    def test_escape_after_refusal(self):
        self.fixture("inv")
        self.start("M7", "M2")
        editor.put(self.ed.top, "A", {"M1": pya.Region(B(300000, 0, 340000, 40000))})
        dock.tick()
        original = verify.revision(self.ed.top)
        self.view.zoom_box(pya.DBox(280, -20, 360, 60))
        settle()
        self.mouse(290, 20, click=False)
        self.mouse(320, 20)
        self.assertTrue(self.pick.active)
        self.key(qt.Key_Escape)
        self.assertFalse(self.pick.active)
        self.mouse(300, 0, click=False)
        self.mouse(200, 0)
        self.assertEqual(verify.revision(self.ed.top), original)
        self.assertEqual(self.pending(), {"M2", "M7"})

    def test_together(self):
        self.fixture("differential")
        names = {label for _, label, _ in placement.entries(self.ed.top, self.ed.project)}
        self.start(together=True)
        self.assertEqual(set(self.held()), names)
        self.assertEqual(self.pending(), names)
        boxes = [inst.bbox() for _, _, inst in placement.entries(self.ed.top, self.ed.project)]
        self.assertFalse(any(a.touches(b) for i, a in enumerate(boxes) for b in boxes[i + 1:]))
        top = self.ed.top.bbox().top * self.ed.dbu
        self.drop(20, top + 30)
        self.assertFalse(self.pending(), dock.status.text)
        moved = [inst.bbox() for _, _, inst in placement.entries(self.ed.top, self.ed.project)]
        self.assertEqual({(b.p1 - a.p1).to_s() for a, b in zip(boxes, moved)}, {(moved[0].p1 - boxes[0].p1).to_s()})
        self.command("cm_undo")
        self.assertEqual(self.pending(), names)

    def test_save_and_reload(self):
        self.fixture("inv")
        self.start("M7")
        self.drop(self.ed.top.bbox().right * self.ed.dbu + 60, 0)
        path = str(Path(self.folder) / "partly-placed.gds")
        self.ed.top.layout().write(path)
        layout = pya.Layout()
        layout.read(path)
        found = {inst.property(schematic._ID): staging.staged(inst) for inst in layout.top_cell().each_inst()}
        self.assertEqual(found, {uid: staging.staged(inst) for uid, inst in self.units().items()})
        self.assertEqual(sorted(found.values()), [False, True])

    def test_swap(self):
        self.fixture("differential")
        rows = list(placement.entries(self.ed.top, self.ed.project))
        same = next((a, b) for i, a in enumerate(rows) for b in rows[i + 1:] if a[2].cell_index == b[2].cell_index)
        other = next(r for r in rows if r[2].cell_index != same[0][2].cell_index)
        x = 200000
        with self.ed.change("test placement"):
            for i, (_, _, inst) in enumerate(rows):
                inst.trans = T(i % 4, i == 1, x, 100000)
                x += 120000
                inst.delete_property(staging.STAGE)
        a, b = same
        before = str(a[2].trans), str(b[2].trans)
        self.place.open()
        for i, (uid, _) in enumerate(self.place.rows):
            self.place.units.item(i).setSelected(uid in (a[0], b[0]))
        self.place.swap.click()
        units = self.units()
        self.assertEqual((str(units[b[0]].trans), str(units[a[0]].trans)), before, dock.status.text)
        self.assertEqual(units[a[0]].cell_index, a[2].cell_index)
        # Different masters exchange their centers, chosen on the canvas.
        centers = [units[uid].bbox().center() for uid in (a[0], other[0])]
        self.place.dialog.hide()
        self.place.open()
        paths = []
        for uid in (a[0], other[0]):
            path = pya.ObjectInstPath()
            path.cv_index, path.top = self.view.active_cellview_index, self.ed.top.cell_index()
            path.append_path(pya.InstElement.new_i(units[uid]))
            paths.append(path)
        self.view.object_selection = paths
        self.place.swap.click()
        units = self.units()
        for uid, center in ((other[0], centers[0]), (a[0], centers[1])):
            self.assertLessEqual(units[uid].bbox().center().distance(center), self.ed.base.grid, dock.status.text)
        # A hand-drawn wire without a net must not change its owner silently.
        gate = next(p for _, _, p, label, _ in schematic.anchors(self.ed.top, self.ed.project) if label == a[1] + ".G")
        for layer, size in (("M1", 900), ("GC", 500)):
            index = self.ed.top.layout().layer(*editor.LAYERS[layer])
            with self.ed.change("test stub"):
                stub = self.ed.top.shapes(index).insert(B(gate, gate).enlarged(size))
            original = verify.revision(self.ed.top)
            for partner in (b[0], other[0]):
                with self.assertRaises(ValueError):
                    placement.swap(self.ed, [a[0], partner])
                self.assertEqual(verify.revision(self.ed.top), original)
            self.command("cm_undo")
            self.ed.refresh()
        # A swap that would short keeps everything.
        point = next(p for net, _, p, label, _ in schematic.anchors(self.ed.top, self.ed.project)
                     if label == a[1] + ".D")
        net = next(net for net, _, p, label, _ in schematic.anchors(self.ed.top, self.ed.project) if p == point)
        editor.put(self.ed.top, net, {"M1": pya.Region(B(point, point).enlarged(1000))})
        self.ed.refresh()
        original = verify.revision(self.ed.top)
        with self.assertRaises(ValueError):
            placement.swap(self.ed, [a[0], other[0]])
        self.assertEqual(verify.revision(self.ed.top), original)


result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PickUp))
if not result.wasSuccessful():
    raise RuntimeError("Pick up failed")
