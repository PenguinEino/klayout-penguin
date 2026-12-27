# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw a circuit from its schematic with the stock tools, then sign it off.

Every edit is a mouse or key event on the canvas, a menu command, or a click
on a dock button. Nothing here writes geometry. The input is synthetic and
offscreen: it says nothing about a real mouse or trackpad.
"""
import json
import os
import re
from pathlib import Path
import sys
import tempfile
import time
import unittest

import pya
from penguin import editor, landmarks, placement, schematic, staging, strict_audit, ui, verify, wording

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import examples
import official
import plain_circuits
import plain_flow

app, qt = pya.QApplication, pya.Qt
window, panel = pya.MainWindow.instance(), ui.panel
D = pya.DPoint
LAYER_UP, LAYER_DOWN = "via_up", "via_down"


class Drawing(unittest.TestCase):
    """One circuit. Subclasses name the example and draw it."""
    example = None
    settings = (("edit-grid", "0.1"), ("edit-connect-angle-mode", "ortho"), ("edit-move-angle-mode", "any"))

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        wording.language = "ja"
        cls.addClassCleanup(setattr, wording, "language", None)
        cls.folder = Path(tempfile.mkdtemp(prefix=f"circuit-{cls.example}-", dir=os.environ.get("PENGUIN_RESULTS")))
        print("Evidence", cls.folder, flush=True)
        window.resize(1500, 1000)
        window.show()
        # KLayout keeps these for the application, like its toolbox does.
        main = pya.Dispatcher.instance()
        for key, value in cls.settings:
            cls.addClassCleanup(main.set_config, key, main.get_config(key))
            main.set_config(key, value)

    def setUp(self):
        self.shots = 0
        self.sch = self.source()
        self.ed = panel.generate(self.sch)
        self.view = self.ed.view
        self.addCleanup(self.close)
        self.pause()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()

    def source(self):
        return examples.make(self.folder / "schematic")[self.example]

    @staticmethod
    def close():
        while window.current_view():
            window.current_view().cancel()
            window.close_current_view()

    # Input

    def record(self, **fields):
        with (self.folder / "actions.jsonl").open("a") as stream:
            stream.write(json.dumps(dict(fields, status=panel.status.text), ensure_ascii=False) + "\n")

    def pause(self, seconds=0):
        """Let the timers of the application run, as between two real events."""
        end = time.monotonic() + seconds
        for _ in range(4):
            app.processEvents()
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(.005)

    def ready(self):
        """Wait until the dock has read the last edit."""
        end = time.monotonic() + 20
        while panel.ed is None or panel.ed.dirty:
            self.assertLess(time.monotonic(), end, "The dock did not read the last edit: " + panel.status.text)
            self.pause(.02)

    pressed = qt.NoModifier  # While Ctrl is down, every mouse event carries it.

    def send(self, kind, x, y, button=qt.NoButton, held=qt.NoButton, mods=None):
        pixel = self.view.viewport_trans() * D(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        self.assertTrue(0 <= pos.x < self.canvas.width and 0 <= pos.y < self.canvas.height, f"({x}, {y}) is off screen")
        app.sendEvent(self.canvas, pya.QMouseEvent(kind, pos, button, held, self.pressed if mods is None else mods))
        self.pause()

    def hover(self, x, y):
        self.send(pya.QEvent.MouseMove, x, y)

    def click(self, x, y, double=False):
        self.hover(x, y)
        presses = [pya.QEvent.MouseButtonPress] + [pya.QEvent.MouseButtonDblClick] * double
        for kind in presses:
            self.send(kind, x, y, qt.LeftButton, qt.LeftButton)
            self.send(pya.QEvent.MouseButtonRelease, x, y, qt.LeftButton)
        self.record(click=[round(x, 4), round(y, 4)], double=double)

    def key(self, key, mods=qt.NoModifier):
        for kind in (pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            app.sendEvent(self.canvas, pya.QKeyEvent(kind, int(key), mods))
            self.pause()
        self.record(key=int(key))

    def menu(self, symbol):
        window.call_menu(symbol)
        self.pause()
        self.record(menu=symbol)

    def press(self, widget, x, y, mods=qt.NoModifier):
        """Click a widget of the window, not the canvas."""
        self.assertTrue(widget.isVisible() and 0 <= x < widget.width and 0 <= y < widget.height, (x, y))
        for kind, held in ((pya.QEvent.MouseButtonPress, qt.LeftButton), (pya.QEvent.MouseButtonRelease, qt.NoButton)):
            app.sendEvent(widget, pya.QMouseEvent(kind, pya.QPointF(x, y), qt.LeftButton, held, mods))
            self.pause()

    def tool(self, name, layer=None, width=None):
        """Click the button of the toolbar and the row of the layer list."""
        button = next(w for w in app.allWidgets() if w.isVisible() and w.inherits("QToolButton")
                      and getattr(w, "text", "") == name.capitalize())
        self.press(button, button.width // 2, 10)
        self.assertEqual(self.view.mode_name(), name)
        if layer:
            tree = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "layer_tree")
            sources = [(n.source_layer, n.source_datatype) for n in self.view.each_layer()]
            index = tree.model.index(sources.index(editor.LAYERS[layer]), 0, pya.QModelIndex())
            tree.scrollTo(index)
            self.pause()
            row = tree.visualRect(index).center()
            self.press(tree.viewport, row.x, row.y)
            node = self.view.current_layer.current()
            self.assertEqual((node.source_layer, node.source_datatype), editor.LAYERS[layer])
        if width:
            pya.Dispatcher.instance().set_config("edit-path-width", str(width))
        self.pause()
        self.record(tool=name, layer=layer, width=width)

    def zoom(self, *box):
        self.view.zoom_box(pya.DBox(*box))
        self.pause()

    def shot(self, name):
        self.shots += 1
        self.pause(.1)
        window.grab().save(str(self.folder / f"{self.shots:02}-{name}.png"))

    # The design as the user sees it

    @property
    def top(self):
        return panel.require().top

    @property
    def revision(self):
        return verify.revision(self.ed.top)

    def at(self, label):
        ed = panel.require()
        point = next(p for _, _, p, name, _ in schematic.anchors(ed.top, ed.project) if name == label)
        return point.to_dtype(ed.dbu)

    # Gestures

    def refused(self, x, y, reason, mark=None, double=False):
        """This click has to be stopped, and nothing may change.

        ``mark`` is where the violation is, if not at the click.
        """
        before, history = self.revision, window.manager().transaction_for_undo()
        self.click(x, y, double)
        self.shot("refused")
        self.assertEqual(self.revision, before)
        self.assertEqual(window.manager().transaction_for_undo(), history)
        self.assertIn(reason, panel.status.text)
        # The mark has to be where the wire meets the other net.
        where = re.search(r"\((-?[\d.]+), (-?[\d.]+)\) µm", panel.status.text)
        self.assertLess(D(*map(float, where.groups())).distance(mark or D(x, y)), 4, panel.status.text)

    def hold_ctrl(self, down):
        kind = pya.QEvent.KeyPress if down else pya.QEvent.KeyRelease
        self.pressed = qt.ControlModifier if down else qt.NoModifier
        app.sendEvent(self.canvas, pya.QKeyEvent(kind, int(qt.Key_Control), self.pressed))
        self.pause()

    def path(self, *steps, width=None, layer="M1", refuse=()):
        """Points are clicked. A layer change puts a via at the point before it.

        ``refuse`` holds (index, x, y, reason[, mark]): a bad place before that step.
        The wire stops in front of it by itself. With Ctrl held it follows, and the click is refused.
        """
        self.tool("path", layer, width)
        before = self.revision
        steps = [s if isinstance(s, str) else (s.x, s.y) if isinstance(s, D) else s for s in steps]
        for i, step in enumerate(steps):
            for index, *bad in refuse:
                if index == i:
                    self.hover(*bad[:2])
                    self.assertFalse(panel.stock_preview.faults, panel.status.text)
                    if len(bad) == 3:
                        # With a mark only the way there is blocked, and a bend may still reach the place.
                        self.assertGreater(panel.stock_preview.steer.end().distance(pya.DPoint(*bad[:2])), 1)
                    self.hold_ctrl(True)
                    self.refused(*bad)
                    self.hold_ctrl(False)
            if isinstance(step, str):
                window.menu().action("@secrets." + step).trigger()
                self.pause()
                self.record(via=step)
                self.click(*steps[i - 1])
                self.assertNotIn("Rejected", panel.status.text)
            elif i + 1 < len(steps) and isinstance(steps[i + 1], str):
                self.hover(*step)
            else:
                self.click(*step, double=i + 1 == len(steps))
        self.committed(before)

    def box(self, a, b, layer="M1"):
        self.tool("box", layer)
        before = self.revision
        self.click(*a)
        self.click(*b)
        self.committed(before)

    def polygon(self, *points, layer="M1"):
        self.tool("polygon", layer)
        before = self.revision
        for i, p in enumerate(points):
            self.click(*p, double=i + 1 == len(points))
        self.committed(before)

    def partial(self, grab, drop):
        """Move one edge with two clicks."""
        self.tool("partial")
        before = self.revision
        self.click(*grab)
        self.click(*drop)
        self.committed(before)

    def instance(self, cell, x, y):
        """Place a cell of the PDK. The cell is the choice in the library panel."""
        self.tool("instance")
        main = pya.Dispatcher.instance()
        for key, value in (("lib-name", editor.PROCESS.name), ("cell-name", cell), ("array", "false")):
            self.addCleanup(main.set_config, "edit-inst-" + key, main.get_config("edit-inst-" + key))
            main.set_config("edit-inst-" + key, value)
        self.pause()
        before = self.revision
        self.click(x, y)
        self.view.cancel()
        self.committed(before)

    def committed(self, before):
        self.assertFalse(self.view.is_transacting(), panel.status.text)
        self.assertNotEqual(self.revision, before, panel.status.text)
        self.ready()

    def place(self, **targets):
        """Carry the unplaced units in this order. A target is x, y and keys."""
        panel.buttons["Place"].click()
        self.pause()
        dialog = panel.placement
        for i, name in enumerate(targets):
            item = dialog.units.item(next(i for i, row in enumerate(dialog.rows) if row[1] == name))
            row = dialog.units.visualItemRect(item).center()
            self.press(dialog.units.viewport, row.x, row.y, qt.ControlModifier if i else qt.NoModifier)
        dialog.pick.click()
        self.pause()
        pick = dialog.pickup
        for i, (name, (x, y, *keys)) in enumerate(targets.items()):
            self.assertTrue(pick.active, panel.status.text)
            uid, = pick.queue[pick.index]
            self.assertEqual(pick.names[uid], name)
            inst = schematic._instances(self.ed.top, self.ed.project)[uid]
            # KLayout grips the unit at the point of its box nearest to the pointer.
            box, origin, pointer = inst.dbbox(), inst.dtrans.disp, panel.tracking.pointer
            gx, gy = min(max(pointer.x, box.left), box.right), min(max(pointer.y, box.bottom), box.top)
            offset = pya.DVector(origin.x - gx, origin.y - gy)
            for key in keys:
                self.key(ord(key))
                offset = (pya.DTrans.R90 if key == "R" else pya.DTrans.M90) * offset
            self.hover(x - offset.x, y - offset.y)
            if not i:
                self.shot("carry")
            self.click(x - offset.x, y - offset.y)
            self.pause()
            inst = schematic._instances(self.ed.top, self.ed.project)[uid]
            self.assertFalse(staging.staged(inst), panel.status.text)
            # The unit may keep its spacing from a neighbor up to 10 pixels away, but it lands where it was put.
            self.assertLess((inst.dtrans.disp - pya.DVector(x, y)).length(), max(1.5, 12 * landmarks.pixel_size(self.ed)),
                            inst.dtrans)
            self.record(placed=name, trans=str(inst.dtrans))
        self.assertFalse(pick.active, panel.status.text)
        self.ready()
        self.assertFalse([n for _, n, i in placement.entries(self.ed.top, self.ed.project)
                          if n in targets and staging.staged(i)])

    def select_box(self, left, bottom, right, top):
        """Drag a rubber band around whole objects."""
        self.tool("select")
        self.send(pya.QEvent.MouseMove, left, bottom)
        self.send(pya.QEvent.MouseButtonPress, left, bottom, qt.LeftButton, qt.LeftButton)
        for x, y in (((left + right) / 2, (bottom + top) / 2), (right, top)):
            self.send(pya.QEvent.MouseMove, x, y, held=qt.LeftButton)
        self.send(pya.QEvent.MouseButtonRelease, right, top, qt.LeftButton)
        self.record(select=[left, bottom, right, top], objects=self.view.selection_size())

    def move_port(self, name, x, y):
        """A port is a pad with its label. Move accepts only both together."""
        old = self.at("port." + name)
        before = self.revision
        self.select_box(old.x - 2, old.y - 2, old.x + 2, old.y + 2)
        self.assertEqual(self.view.selection_size(), 2)
        self.tool("move")
        self.click(old.x - 1, old.y - 1)
        self.click(x - 1, y - 1)
        self.committed(before)
        self.assertLess(self.at("port." + name).distance(D(x, y)), 1.5, panel.status.text)

    def pick(self, x, y):
        """Click one object with Select. Returns the kinds that are selected."""
        self.tool("select")
        self.click(x, y)
        layout = self.top.layout()
        return ["cell" if o.is_cell_inst() else str(layout.get_info(o.layer))
                for o in self.view.each_object_selected()]

    def body(self, name):
        """A point on a device, where a user would grab it."""
        ed = panel.require()
        uid = next(u for u, n, _ in placement.entries(ed.top, ed.project) if n == name)
        return schematic._instances(ed.top, ed.project)[uid].dbbox().center()

    def move_device(self, name, dx, dy):
        """Click a device with Move and put it down anywhere, legal or not."""
        p, before = self.body(name), self.revision
        self.tool("select")
        self.key(qt.Key_Escape)
        self.tool("move")
        self.click(p.x, p.y)
        self.click(p.x + dx, p.y + dy)
        self.shot("moved-" + name)
        self.committed(before)
        moved = self.body(name) - p
        self.assertLess((moved - pya.DVector(dx, dy)).length(), 2, panel.status.text)

    def erase(self, *points):
        """Click each wire and press Delete."""
        for x, y in points:
            before = self.revision
            picked = self.pick(x, y)
            self.assertEqual(len(picked), 1, (x, y, picked))
            self.assertNotEqual(picked, ["cell"], (x, y))
            self.key(qt.Key_Delete)
            if self.revision == before:
                self.menu("cm_delete")
            self.committed(before)

    def open_nets(self):
        return sorted({v.nets[0] for v in panel.require().issues if v.rule == "OPEN" and v.nets})

    def history(self, steps):
        """Undo and Redo the last steps with the menu commands."""
        seen = [self.revision]
        for _ in range(steps):
            # The first use of a PDK cell is a step of its own in KLayout.
            if window.manager().transaction_for_undo() == "Create reference cell":
                self.menu("cm_undo")
                self.ready()
            self.menu("cm_undo")
            self.ready()
            seen.append(self.revision)
        self.assertEqual(len(set(seen)), len(seen), "An Undo changed nothing")
        for expected in reversed(seen[:-1]):
            self.menu("cm_redo")
            if window.manager().transaction_for_redo() == "Create instance":
                self.ready()
                self.menu("cm_redo")
            self.ready()
            self.assertEqual(self.revision, expected, panel.status.text)

    # Signoff

    def finish(self):
        """Save twice, read both files again, and run the official decks."""
        panel.scope.currentText = self.ed.top.name
        self.view.cancel()
        self.ready()
        self.view.zoom_fit()
        self.shot("finished")
        self.assertFalse(panel.require().issues, panel.require().issues)
        self.assertFalse(self.ed.base.flightlines())
        name, revision = self.ed.top.name, self.revision
        files = [self.folder / f"{name}.{suffix}" for suffix in ("gds", "oas")]
        for file in files:
            self.dialog("Export", file)
            self.assertTrue(file.exists(), panel.status.text)
        self.close()
        for file in files:
            window.load_layout(str(file), 1)
            self.pause()
            panel.buttons["Attach"].click()
            self.pause()
            ed = panel.require()
            self.assertTrue(ed.project and not ed.issues, panel.status.text)
            self.assertFalse(ed.base.flightlines())
            # The file does not name its technology. Without it Path has no via and the colors differ.
            self.assertEqual(ed.view.active_cellview().technology, editor.PROCESS.name)
            out = self.folder / file.suffix[1:]
            out.mkdir()
            report = official.press(panel, lambda button: self.dialog(button, out), self.verified)
            self.assertTrue(report, panel.status.text)
            self.assertEqual((report["drc_count"], report["lvs_match"]), (0, True), report["directory"])
            # The strict comparison of ports, terminals and reports.
            strict_audit.inspect(Path(report["directory"]), verify.revision(ed.top),
                                 sidecar=Path(str(file) + ".penguin.json"))
            if file.suffix == ".gds":
                # A user without Penguin has to get the same results.
                plain = plain_flow.check(self.sch, file, name, self.folder / "plain")
                self.assertEqual((plain.drc.total(), plain.lvs), (0, True), plain.log[-1500:])
            self.record(signoff=file.name, drc=report["drc_count"], lvs=report["lvs_match"],
                        same_geometry=verify.revision(ed.top) == revision)
            self.shot("official-" + file.suffix[1:])
            print("Official", file.name, "DRC", report["drc_count"], "LVS", report["lvs_match"], flush=True)

    def verified(self):
        end = time.monotonic() + 60
        while panel.job and time.monotonic() < end:
            self.pause(.05)
        return panel.report

    def dialog(self, button, path):
        """Press a button and answer its file dialog."""
        errors = []

        def enter():
            chooser = app.activeModalWidget()
            try:
                chooser.setDirectory(str(path.parent))
                edit = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "fileNameEdit")
                edit.text = str(path)
                chooser.accept()
                if chooser.isVisible():
                    raise RuntimeError(f"The dialog did not accept {path}")
            except Exception as exc:
                errors.append(exc)
                if chooser:
                    chooser.reject()

        timer = pya.QTimer(panel.widget)
        timer.singleShot = True
        timer.timeout += enter
        timer.start(50)
        panel.buttons[button].click()
        self.pause()
        if errors:
            raise errors[0]


class BareNand(Drawing):
    """The two rows of bare PCells used for the NAND2 wiring and marker tests."""
    example = "nand"

    def place_devices(self):
        # In the overview a pixel spans several grid steps. The two gates
        # must line up for a box from one to the other to be 1 µm wide.
        self.zoom(-10, -8, 24, 36)
        targets = plain_circuits.PLACES["NAND2"]
        self.place(**targets)
        placed = {name: inst.dtrans.disp for _, name, inst in placement.entries(self.top, self.ed.project)}
        for name, xy in targets.items():
            self.assertEqual(placed[name], pya.DVector(*xy), name)

    def place_with_ports(self):
        self.place_devices()
        self.zoom(-70, -60, 170, 110)
        for name, xy in plain_circuits.PORTS["NAND2"].items():
            self.move_port(name, *xy)
        self.zoom(-20, -18, 40, 52)


def main(case):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(case)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError(case.example + " drawing failed")
