# SPDX-License-Identifier: GPL-3.0-or-later
"""Every Penguin key with the klayoutrc of the PDK, pressed like on a keyboard.

The PDK sets keys of its own, e.g. L for Text. Other suites start without any
settings (-nc), so each case here is a KLayout process with a real home folder.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from unittest.mock import patch

import pya

here = Path(__file__).resolve()
sys.path[:0] = [str(here.parent), str(here.parents[1] / "xschem")]
from real_keys import CONTROL, SHIFT, Fired, app, pdk_config, press, qt, settle, window
from penguin import connected, editor, keys, overlap, pick_up, placement, stock_preview, ui, verify
import channels

VIA, LIST, PASTE = "@secrets.via", "edit_menu.selection_menu.penguin_overlap", "edit_menu.paste"
dock, hooks = ui.panel, stock_preview.hooks


def rewrite(home, **changes):
    """The settings of a user who started from those of the PDK."""
    text = pdk_config().read_text()
    begin, end = text.index("<key-bindings>") + len("<key-bindings>"), text.index("</key-bindings>")
    stored = pya.AbstractMenu.unpack_key_binding(text[begin:end])
    stored.update(changes.pop("bindings", {}))
    extra = "".join(f" <{k}>{v}</{k}>\n" for k, v in changes.items())
    (home / "klayoutrc").write_text(text[:begin] + pya.AbstractMenu.pack_key_binding(stored) + text[end:].replace(
        "</key-bindings>\n", "</key-bindings>\n" + extra, 1))


class Settings(unittest.TestCase):
    """Runs in the outer process and starts one KLayout per home folder."""
    def start(self, case, **changes):
        with tempfile.TemporaryDirectory(prefix="penguin-keys-") as folder:
            if changes:
                rewrite(Path(folder), **changes)
            env = dict(os.environ, PENGUIN_HOME=folder, PENGUIN_KEYS_CASE=case)
            done = subprocess.run([str(here.parents[1] / "run"), "-z", "-t", "-r", str(here)], env=env, timeout=240,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(f"--- {case}\n{done.stdout}", flush=True)
        self.assertEqual(done.returncode, 0, case)
        self.assertIn("KEYS PASS", done.stdout)

    def test_first_start(self):
        self.start("first")

    def test_stored_default_becomes_v(self):
        """The setup dialog had written the old default O into the settings."""
        self.start("via=V", bindings={VIA: "O"})

    def test_chosen_o_stays(self):
        self.start("via=O", bindings={VIA: "O"}, **{keys.MOVED: "true"})

    def test_chosen_key_stays(self):
        self.start("via=X", bindings={VIA: "X"})

    def test_v_of_the_user_stays(self):
        self.start("text=V", bindings={"edit_menu.mode_menu.text": "V"})

    def test_paste(self):
        """The stored default of an earlier version and a chosen key both belong to the ordinary Paste."""
        self.start("paste=Ctrl+V", bindings={PASTE: "Ctrl+V"})
        self.start("paste=Ctrl+Y", bindings={PASTE: "Ctrl+Y"})

    def test_chosen_list_key_stays(self):
        self.start("list=J", bindings={LIST: "J"})


class Keys(unittest.TestCase):
    """Runs in the inner process."""
    @classmethod
    def setUpClass(cls):
        import test_stock_gui as gui
        import examples
        cls.gui = gui
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="keys-", dir=os.environ["PENGUIN_RESULTS"]))
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.files = examples.make(folder.name)
        gui.StockGui.setUpClass()
        window.activateWindow()
        settle()

    def open(self, case="nand", route=False):
        self.ed = dock.generate(self.files[case])
        self.view = self.ed.view
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.addCleanup(dock.net_focus.clear)
        if route:
            dock.call(channels.place_and_route, dock)
        for name, value in (("edit-grid", "0.5"), ("edit-snap-to-objects", "false")):
            self.view.set_config(name, value)
        self.view.zoom_box(self.ed.top.bbox().to_dtype(self.ed.dbu).enlarged(30, 30))
        settle()
        dock.tick()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        window.activateWindow()  # The offscreen platform forgets it after a popup.
        self.canvas.setFocus()
        settle()
        self.fired = Fired()

    def mouse(self, *args, **kwargs):
        self.gui.StockGui.mouse(self, *args, **kwargs)

    def ran(self, *key):
        return self.fired.during(press, *key)

    def layer(self, name):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[name]:
            node.next()
        self.view.current_layer = node

    def device(self):
        return next(i for _, name, i in placement.entries(self.ed.top, self.ed.project) if name == "M1")

    def wire(self):
        shapes = self.ed.top.shapes(self.ed.top.layout().find_layer(*editor.LAYERS["M1"]))
        return max((s for s in shapes.each() if editor.tag(s, editor.NET)), key=lambda s: s.area()).dbbox()

    def test_no_key_is_used_twice(self):
        # The toolbar shows the same action as the menu.
        for key, items in keys.shortcuts().items():
            self.assertEqual(len({i.rpartition(".")[2] for i in items}), 1, (key, items))

    def test_tools_of_the_pdk(self):
        self.open()
        for key, mode in (("L", "text"), ("R", "box"), ("P", "path"), ("I", "instance"), ("K", "ruler"), ("M", "move")):
            self.view.switch_mode("select")
            # The ruler has a menu of its own, which does not report the key.
            self.assertEqual(len(self.ran(key)), key != "K", key)
            self.assertEqual(self.view.mode_name(), mode)
        self.view.switch_mode("select")
        self.view.zoom_box(pya.DBox(0, 0, 1, 1))
        self.assertEqual(len(self.ran("F")), 1)
        self.assertGreater(self.view.box().width(), 10)
        self.assertEqual(self.ran("O"), [])
        self.assertEqual(self.view.mode_name(), "select")

    def test_list(self):
        self.open()
        # List the shapes inside the device too. Penguin's default takes it whole.
        self.view.set_config("edit-top-level-selection", "false")
        c = self.device().dbbox().center()
        self.mouse(c.x, c.y, click=False)
        self.assertEqual(len(self.ran("W")), 1)
        menu = overlap.picker.menu
        self.assertTrue(menu and menu.isVisible(), dock.status.text)
        self.assertGreater(len(overlap.picker.rows), 1)
        overlap.picker.close()

    def test_wires(self):
        self.open(route=True)
        c = self.wire().center()
        count = self.ed.top.shapes(self.ed.top.layout().find_layer(*editor.LAYERS["M1"])).size
        before = count()
        self.mouse(c.x, c.y)
        path, = self.view.object_selection
        self.assertFalse(path.is_cell_inst())
        self.assertEqual(len(self.ran("U")), 1)
        self.assertGreater(self.view.selection_size(), 1)
        self.view.object_selection = [path]
        # A nested call of the native command is the same action.
        self.assertIn(len(self.ran(int(qt.Key_Delete), SHIFT)), (1, 2))
        self.assertLess(count(), before, dock.status.text)
        self.ran("Z", CONTROL)
        self.assertEqual(count(), before)
        self.assertEqual(len(self.ran("Z", CONTROL | SHIFT)), 1)
        self.assertLess(count(), before)

    def test_highlight_and_area(self):
        self.open(route=True)
        c = self.wire().center()
        self.mouse(c.x, c.y, click=False)
        self.assertEqual(self.ran("H", SHIFT), [])
        self.assertEqual(len(dock.net_focus.nets), 1, dock.status.text)
        self.assertEqual(self.ran("H"), [])
        self.assertEqual(self.ran(int(qt.Key_Escape)) and dock.net_focus.active, False)
        area = hooks.area
        self.layer("M1")
        self.view.switch_mode("path")
        on, details = area.veil, dock.details.checked
        self.mouse(c.x, c.y, click=False)
        self.assertEqual(self.ran("A"), [])
        self.assertNotEqual(area.veil, on)  # On M1 and M2 the faint area alone.
        self.assertEqual(dock.details.checked, details)
        self.ran("A")
        self.assertEqual(area.veil, on)

    def test_highlight_selection(self):
        """Shift+H takes what is selected and lets go anywhere, in the mode of a new design."""
        self.open(route=True)
        self.assertEqual(self.ed.mode, editor.MODES[0])
        focus = dock.net_focus
        box = self.ed.top.bbox().to_dtype(self.ed.dbu)
        empty = box.left - 20, box.bottom - 20
        shapes = self.ed.top.shapes(self.ed.top.layout().find_layer(*editor.LAYERS["M1"]))
        spots = {}
        for shape in sorted((s for s in shapes.each() if editor.tag(s, editor.NET)), key=lambda s: -s.area()):
            c = shape.dbbox().center()
            if shape.polygon.inside(c.to_itype(self.ed.dbu)):
                spots.setdefault(editor.tag(shape, editor.NET), (c.x, c.y))
        (one, a), (two, b) = list(spots.items())[:2]

        def highlight(expected, *where):
            if where:
                self.mouse(*where, click=False)
            self.assertEqual(self.ran("H", SHIFT), [])
            self.assertEqual(set(focus.nets), set(expected), dock.status.text)

        # Nothing selected, nothing below, nothing bright: only now a reason.
        # A net of another layout is not bright here.
        focus.show(["ANOTHER_LAYOUT"])
        self.mouse(*empty)
        self.ran("H", SHIFT)
        self.assertIn(dock.status.text, ("ポインタの下に金属がありません", "No metal under the pointer"), self.ed.dirty)
        # A clicked wire. The pointer is elsewhere, first on nothing and then on another net.
        self.mouse(*a)
        self.assertEqual(self.view.selection_size(), 1)
        highlight([one], *empty)
        self.assertTrue(focus.marks)
        self.assertFalse(dock.status.styleSheet)
        highlight([], *b)
        highlight([one])
        # Nothing selected and no metal below still removes it.
        self.mouse(*empty)
        self.assertEqual(self.view.selection_size(), 0)
        highlight([])
        self.assertFalse(focus.marks or dock.status.styleSheet, dock.status.text)
        # Pointing or selecting another net replaces it.
        highlight([one], *a)
        highlight([two], *b)
        self.mouse(*a)
        highlight([one], *b)
        # Two selected nets, and back to one of them.
        self.mouse(*b, mods=qt.ShiftModifier)
        self.assertEqual(self.view.selection_size(), 2)
        highlight([one, two], *empty)
        self.assertEqual(len({m.color for m in focus.marks}), 2)
        self.canvas.grab().save(os.path.join(os.environ.get("PENGUIN_RESULTS", "/tmp"), "highlight-selection.png"))
        self.mouse(*b)
        highlight([two], *empty)
        self.assertEqual(self.ran(int(qt.Key_Escape)) and focus.active, False)

    def test_highlight_port_and_device(self):
        """The label and the pad of a terminal name their net. A device leaves it to the pointer."""
        self.open(route=True)
        focus = dock.net_focus
        port = next(a for a in self.ed.base.anchors if a.label.startswith("port."))
        p = port.point.to_dtype(self.ed.dbu)
        kinds = set()
        for listed in (False, True):  # A click takes the label, the list also offers the pad.
            self.mouse(p.x, p.y)
            if listed:
                self.assertEqual(len(self.ran("W")), 1)
                picker = overlap.picker
                index = next(i for i, r in enumerate(picker.rows) if r.kind == overlap.WIRE and r.net == port.net)
                spot = pya.QPointF(picker.menu.actionGeometry(picker.actions[index]).center())
                for kind, held in ((pya.QEvent.MouseMove, qt.NoButton), (pya.QEvent.MouseButtonPress, qt.LeftButton),
                                   (pya.QEvent.MouseButtonRelease, qt.NoButton)):
                    button = qt.NoButton if kind == pya.QEvent.MouseMove else qt.LeftButton
                    app.sendEvent(picker.menu, pya.QMouseEvent(kind, spot, button, held, qt.NoModifier))
                settle()
                window.activateWindow()  # The offscreen platform forgets it after a popup.
                settle()
            picked = list(self.view.object_selection)
            self.assertTrue(picked)
            kinds.update("text" if o.shape.is_text() else "metal" for o in picked)
            self.mouse(p.x, p.y + 500, click=False)
            self.assertEqual(self.ran("H", SHIFT), [])
            self.assertEqual(focus.nets, [port.net], dock.status.text)
            self.ran("H", SHIFT)
            self.assertEqual(focus.nets, [])
        self.assertEqual(kinds, {"text", "metal"})
        box = self.device().dbbox()
        self.mouse(box.left + 3, box.bottom + 3)
        self.assertTrue(any(o.is_cell_inst() for o in self.view.object_selection))
        self.mouse(self.ed.top.dbbox().left - 20, self.ed.top.dbbox().bottom - 20, click=False)
        self.ran("H", SHIFT)
        self.assertEqual(focus.nets, [])
        self.assertTrue(dock.status.styleSheet)
        c = self.wire().center()
        self.mouse(c.x, c.y, click=False)
        self.ran("H", SHIFT)
        self.assertEqual(len(focus.nets), 1, dock.status.text)

    def test_path(self):
        self.open()
        left = self.ed.top.bbox().to_dtype(self.ed.dbu).left - 25
        self.layer("M1")
        self.assertEqual(len(self.ran("P")), 1)
        self.mouse(left, 0)
        self.mouse(left + 8, 0, click=False)
        dock.detour.checked = True
        side = hooks.walk.vertical
        self.assertEqual(self.ran("/"), [])
        self.assertNotEqual(hooks.walk.vertical, side)
        dock.detour.checked = False
        self.assertEqual(hooks.layer, "M1")
        self.assertEqual(self.ran("S") + self.ran("N"), [])
        self.assertEqual(len(self.ran("V")), 1)
        self.assertEqual((self.view.mode_name(), hooks.layer), ("path", "M1"), dock.status.text)
        self.mouse(left + 8, 0)
        self.assertEqual((self.view.mode_name(), hooks.layer), ("path", "M2"), dock.status.text)

    def test_quiet_path_via(self):
        """M1, V, then M2 to the right. A line without a violation shows nothing red and no text.

        A line that comes along too narrow gets the minimum width of the layer, without a word. The official deck has the last word.
        """
        from test_gate_trim import official
        main = pya.Dispatcher.instance()
        self.addCleanup(main.set_config, "edit-path-width", main.get_config("edit-path-width"))
        for mode, width in (("While drawing", None), ("Notify", 3), ("Notify", None)):
            with self.subTest(mode=mode, width=width):
                self.open()
                self.assertFalse(dock.details.checked)
                self.addCleanup(setattr, dock.mode, "currentText", dock.mode.currentText)
                dock.mode.currentText = mode
                left = self.ed.top.bbox().to_dtype(self.ed.dbu).left - 25
                self.layer("M1")
                self.ran("P")
                main.set_config("edit-path-width", "1.8")
                self.mouse(left, 0)
                self.quiet(left + 4)
                self.quiet(left + 8)
                self.assertEqual(len(self.ran("V")), 1)
                self.quiet(left + 8)  # The via at the end of the wire says nothing either.
                self.mouse(left + 8, 0)
                self.assertEqual(hooks.layer, "M2", dock.status.text)
                if width:
                    main.set_config("edit-path-width", str(width))
                for step in (0.5, 1, 2, 4, 8):
                    self.quiet(left + 8 + step)
                self.mouse(left + 16, 0)
                self.ran(int(qt.Key_Return))
                dock.tick()
                self.assertEqual({v.rule for v in dock.require().issues} - {"OPEN"}, set())
                with tempfile.TemporaryDirectory() as folder:
                    codes = official(self.ed.top, Path(folder))
                self.assertEqual({c for c in codes if c.startswith(("M1", "M2", "V1"))}, set())

    def quiet(self, x):
        self.mouse(x, 0, click=False)
        text = dock.status.text
        red = [m for m in (*hooks.markers, *hooks.ghosts, *hooks.via_marks, *dock.focus)
               if m.color & 0xffffff == ui.RED]
        self.assertNotIn("Gold before", text)
        self.assertFalse(hooks.faults, text)
        self.assertEqual((dock.notice.text, red), ("", []), text)

    def test_via_and_undo(self):
        """V shows the via, a click places it. Undo steps back while drawing and takes all after the end."""
        self.open()
        self.addCleanup(setattr, dock.mode, "currentText", dock.mode.currentText)
        dock.mode.currentText = editor.WHILE_DRAWING  # The mode of a new design
        settle()
        self.assertEqual(self.ed.mode, editor.WHILE_DRAWING)
        left = self.ed.top.bbox().to_dtype(self.ed.dbu).left - 25
        self.layer("M1")
        self.ran("P")

        def drawn():
            layout = self.ed.top.layout()
            return ([str(i) for i in self.ed.top.each_inst() if i.is_pcell() and i.cell.basic_name() == "Via"],
                    [str(s) for k in ("M1", "M2") for s in self.ed.top.shapes(layout.layer(*editor.LAYERS[k])).each()
                     if s.is_path()])

        self.view.zoom_box(pya.DBox(left - 6, -9, left + 22, 18))
        settle()

        def at_the_via():
            scale = self.view.viewport_width() / self.canvas.width
            p, half = self.view.viewport_trans() * pya.DPoint(left + 8, 0), round(2.5 * self.view.viewport_trans().mag / scale)
            x, y = round(p.x / scale), self.canvas.height - 1 - round(p.y / scale)
            return self.canvas.grab(pya.QRect(x - half, y - half, 2 * half, 2 * half)).toImage()

        before = drawn(), verify.revision(self.ed.top)
        self.mouse(left, 0)
        self.mouse(left + 8, 0, click=False)
        plain = at_the_via()
        self.assertEqual(len(self.ran("V")), 1)
        self.assertEqual((drawn(), verify.revision(self.ed.top), hooks.layer), (*before, "M1"))
        self.canvas.grab().save(os.path.join(os.environ.get("PENGUIN_RESULTS", "/tmp"), "via-placing.png"))
        self.assertNotEqual(at_the_via(), plain)
        self.ran("V")
        self.assertEqual(at_the_via(), plain)
        self.ran("V")
        self.mouse(left + 8, 0)
        self.assertEqual((len(drawn()[0]), hooks.layer), (1, "M2"), dock.status.text)
        self.mouse(left + 8, 10)
        self.ran("Z", CONTROL)
        self.assertEqual((len(drawn()[0]), hooks.layer), (1, "M2"))
        self.ran("Z", CONTROL)
        self.assertEqual((drawn(), verify.revision(self.ed.top), hooks.layer), (*before, "M1"))
        self.mouse(left + 6, 0)
        self.mouse(left + 6, 12)
        self.ran(int(qt.Key_Return))
        done = drawn()
        self.assertEqual([len(k) for k in done], [1, len(before[0][1]) + 2], dock.status.text)
        self.ran("Z", CONTROL)
        self.assertEqual((drawn(), verify.revision(self.ed.top)), before)
        self.assertEqual(len(self.ran("Z", CONTROL | SHIFT)), 1)
        self.assertEqual(drawn(), done)
        self.ran("Z", CONTROL)
        # Before the first point is left, Undo gives up the drawing only.
        self.mouse(left, 0)
        self.ran("Z", CONTROL)
        self.assertIsNone(hooks.ed)
        self.assertEqual((drawn(), verify.revision(self.ed.top)), before)

    def test_undo_keys_at_once(self):
        """The keys work right after P, Undo and Redo, wherever the 200 ms timer of the menu stands."""
        self.open()
        self.addCleanup(setattr, dock.mode, "currentText", dock.mode.currentText)
        dock.mode.currentText = editor.WHILE_DRAWING
        left = self.ed.top.bbox().to_dtype(self.ed.dbu).left - 25
        self.layer("M1")
        self.view.zoom_box(pya.DBox(left - 6, -9, left + 22, 18))

        def wait(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                settle()

        undo, redo = (window.menu().action("edit_menu." + name) for name in ("undo", "redo"))
        for n in range(5):
            self.view.switch_mode("select")
            wait(.25 + .04 * n)
            self.assertFalse(undo.is_enabled())  # Nothing is drawn yet.
            self.ran("P")
            self.assertEqual(len(self.ran("Z", CONTROL)), 1, n)
        self.mouse(left, 0)
        self.mouse(left + 8, 0)
        self.ran(int(qt.Key_Return))
        revision = verify.revision(self.ed.top)
        for n in range(5):
            wait(.25 + .04 * n)
            self.assertEqual(len(self.ran("Z", CONTROL)), 1, n)
            self.assertNotEqual(verify.revision(self.ed.top), revision)
            self.assertEqual(len(self.ran("Z", CONTROL | SHIFT)), 1, n)
            self.assertEqual(verify.revision(self.ed.top), revision)
            self.assertFalse(redo.is_enabled())

    def test_held_units(self):
        """R and F turn what is on the pointer. They neither draw a box nor zoom."""
        self.open()
        dock.placement.open()
        dock.placement.pick.click()
        window.activateWindow()
        self.canvas.setFocus()
        settle()
        pick = dock.placement.pickup
        self.assertTrue(pick.active, dock.status.text)
        self.mouse(0, 0, click=False)
        view, index = self.view.box(), pick.index
        for key, mirror in (("R", False), ("F", True)):
            with patch.object(pick_up.PickUp, "turn", autospec=True, side_effect=pick_up.PickUp.turn) as turn:
                self.assertEqual(self.ran(key), [], key)
            turn.assert_called_once_with(pick, mirror)
            self.assertEqual((self.view.box(), self.view.mode_name(), pick.active), (view, "move", True))
        self.assertEqual(self.ran(int(qt.Key_Tab)), [])
        self.assertNotEqual(pick.index, index)
        self.ran(int(qt.Key_Escape))
        self.assertFalse(pick.active)

    def test_move(self):
        """K toggles the wires that follow. It does not start a ruler."""
        self.open(route=True)
        c = self.device().dbbox().center()
        self.ran("M")
        self.mouse(c.x, c.y)
        self.mouse(c.x, c.y - 4, click=False)
        keep = dock.keep.checked
        self.assertEqual(self.ran("K"), [])
        self.assertEqual((dock.keep.checked, self.view.mode_name()), (not keep, "move"))
        self.ran("K")
        self.assertEqual(self.ran("S"), [])


class Bindings(unittest.TestCase):
    """Inner process with other settings: which single action a key belongs to."""
    def test_bindings(self):
        name, key = os.environ["PENGUIN_KEYS_CASE"].split("=")
        path = dict(via=VIA, text="edit_menu.mode_menu.text", list=LIST, paste=PASTE)[name]
        used = keys.shortcuts()
        self.assertEqual({i.rpartition(".")[2] for i in used[key]}, {path.rpartition(".")[2]})
        if name == "text":
            self.assertEqual(used["O"], [VIA])
        if name == "paste" and key != "Ctrl+V":
            self.assertNotIn("Ctrl+V", used)
        if name == "list":
            self.assertNotIn("W", used)
            self.assertEqual(used["V"], [VIA])


def run(*cases):
    load = unittest.defaultTestLoader.loadTestsFromTestCase
    return unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(
        unittest.TestSuite(map(load, cases))).wasSuccessful()


if __name__ == "__main__":
    case = os.environ.get("PENGUIN_KEYS_CASE")
    if case:
        try:
            passed = run(Keys if case == "first" else Bindings)
        except Exception:
            traceback.print_exc(file=sys.stdout)
            passed = False
        print("KEYS PASS" if passed else "KEYS FAILED", flush=True)
        os._exit(not passed)  # Leave no question about unsaved layouts.
    if not run(Settings):
        raise RuntimeError("Keys with the settings of the PDK failed")
