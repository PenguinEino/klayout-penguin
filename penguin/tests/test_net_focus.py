# SPDX-License-Identifier: GPL-3.0-or-later
"""Highlighted nets and layers stay bright, everything else is dimmed or hidden.

Synthetic Qt gestures, offscreen. The brightness is read from the canvas image.
"""
import os
from pathlib import Path
import sys
import time
import unittest

import pya
from penguin import editor, landmarks, net_focus, overlap, stock_preview, ui, wording

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_keep_drawing import KeepDrawing, gui, hooks, panel, qt, window

B, P, R = pya.Box, pya.Point, pya.Region
focus = panel.net_focus
SHIFT = qt.ShiftModifier


class NetFocus(KeepDrawing):
    """Net A has pads around (-12, 0) and (-12, 8), net B around (12, 0). See MoveVeto."""

    def setUp(self):
        super().setUp()
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        self.addCleanup(focus.clear)
        self.put("C", "M1", -2000, -8000, 2000, -4000)
        self.put("D", "M2", -4000, 3000, 4000, 7000)
        self.put(None, "M1", 6000, 5000, 14000, 9000)
        self.mode("select")
        focus.tick(force=True)

    def put(self, net, layer, *box):
        if net:
            editor.put(self.top, net, {layer: R(B(*box))})
        else:
            self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer])).insert(B(*box))
        gui.settle()
        panel.tick()
        stock_preview.hooks.width._watch()  # Its timer would change the Path settings during a test.

    def press(self, key, modifiers=qt.NoModifier):
        for kind in (pya.QEvent.ShortcutOverride, pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            gui.app.sendEvent(self.canvas, pya.QKeyEvent(kind, int(key), modifiers))
        gui.settle()

    def image(self, name=None):
        gui.settle()
        self.view.get_screenshot_pixels()  # Waits for the drawing threads.
        gui.settle()
        image = self.canvas.grab().toImage()
        if name:
            image.save(os.path.join(os.environ.get("PENGUIN_RESULTS", "/tmp"), name + ".png"))
        return image

    def pixels(self, image, *box):
        """Every pixel in a box in µm. A step would alias with the hatching."""
        t, scale = self.view.viewport_trans(), self.view.viewport_width() / image.width()
        a, b = (t * pya.DPoint(*box[:2]), t * pya.DPoint(*box[2:]))
        return [image.pixel(x, image.height() - 1 - y) & 0xffffff
                for x in range(round(a.x / scale), round(b.x / scale))
                for y in range(round(a.y / scale), round(b.y / scale))]

    def contrast(self, image, *box):
        """Mean distance from the white canvas."""
        pixels = self.pixels(image, *box)
        return sum(765 - (c >> 16) - (c >> 8 & 255) - (c & 255) for c in pixels) / len(pixels)

    PADS = {"A": (-14.6, .8, -9.4, 1.8), "A2": (-14.6, 8.8, -9.4, 9.8), "B": (9.4, .8, 14.6, 1.8),
            "C": (-1.6, -5.2, 1.6, -4.2), "D": (-3.6, 5.8, 3.6, 6.8)}

    def contrasts(self, name=None):
        image = self.image(name)
        return {k: self.contrast(image, *box) for k, box in self.PADS.items()}

    def settings(self):
        """Every property of the layer panel, the configuration and the geometry."""
        nodes, it = [], self.view.begin_layers()
        while not it.at_end():
            node = it.current()
            nodes.append((node.source, node.visible, node.fill_color, node.frame_color, node.fill_brightness,
                          node.frame_brightness, node.dither_pattern, node.line_style, node.width, node.transparent))
            it.next()
        config = {k: self.view.get_config(k) for k in self.view.get_config_names()}
        path = os.path.join(str(self.folder), "layers.lyp")
        self.view.save_layer_props(path)
        return nodes, config, Path(path).read_text(), self.content(), window.manager().transaction_for_undo()

    def test_off(self):
        """Nothing is added to the canvas or to the status until the user asks."""
        self.mouse(-12, 0, click=False)
        self.mouse(-12, 0)
        self.view.zoom_box(pya.DBox(-16, -4, -8, 4))
        focus._name()
        self.assertFalse(focus.active or focus.marks or focus.names)
        self.assertEqual((self.view.spotlight(), self.view.layer_focus()), (0, 0))
        self.assertNotIn("Esc restores", panel.status.text)

    def test_two_nets(self):
        """The metal of two nets keeps its brightness and the rest fades. Read from the image."""
        before, settings = self.contrasts("focus-off"), self.settings()
        focus.toggle("A")
        focus.toggle("B")
        after = self.contrasts("focus-nets")
        for k in ("A", "A2", "B"):
            self.assertLess(abs(after[k] - before[k]), .15 * before[k], (k, before, after))
        # The rest sinks into the dark ground beside it.
        image = self.image()
        ground = self.contrast(image, -7, -9, -4, -7)
        for k in ("C", "D"):
            self.assertLess(abs(after[k] - ground), .5 * before[k], (k, before, after, ground))
        self.assertEqual({(m.color & 0xffffff, m.line_style) for m in focus.marks}, set(net_focus.STYLES[:2]))
        self.assertEqual(self.settings(), settings)
        self.assertIn("Highlight: A, B", panel.status.text)
        self.press(qt.Key_Escape)
        self.assertFalse(focus.active or focus.marks)
        self.assertEqual(self.view.spotlight(), 0)
        self.assertEqual(self.contrasts(), before)

    def test_layers(self):
        """M1 with its via and M2 stay. Another layer is dimmed, then hidden, then back."""
        # At 2x the grid itself has grey pixels here. Check every pixel against
        # the actual empty canvas at the same magnification.
        spot = 5.4, -7.2, 7.2, -5.4
        background = self.pixels(self.image(), *spot)
        self.top.shapes(self.top.layout().layer(*editor.LAYERS["AN"])).insert(B(5000, -9000, 9000, -5000))
        gui.settle()
        panel.tick()
        stock_preview.hooks.width._watch()  # Its timer writes a setting once. Not between the two readings.
        before, settings = self.contrast(self.image(), *spot), self.settings()
        pads = self.contrasts()
        self.assertGreater(before, 5)
        self.press(ord("H"))
        dim = self.contrast(self.image("focus-layers"), *spot)
        self.assertTrue(0 < dim < .6 * before, (dim, before))
        self.assertEqual(self.contrasts(), pads)
        self.assertEqual(self.view.layer_focus(), net_focus.DIM)
        self.press(ord("H"))
        self.assertEqual(self.pixels(self.image("focus-hide"), *spot), background)
        self.assertEqual(self.contrasts(), pads)
        self.assertEqual(self.settings(), settings)
        self.press(ord("H"))
        self.assertEqual((focus.mode, self.view.layer_focus()), ("normal", 0))
        self.assertAlmostEqual(self.contrast(self.image(), *spot), before)

    def test_layer_follows_drawing(self):
        lit = lambda name: focus.layers(self.ed.base.tech, name)
        self.assertEqual(lit("M1"), {"M1", "V1", "M2"})
        self.assertEqual(lit("AN"), {"AN"})

    def diffusion(self):
        self.put(None, "AN", 5000, -9000, 9000, -5000)
        return self.top.layout().layer(*editor.LAYERS["AN"])

    def test_hide_selection(self):
        """AN can be clicked when dim, never when hidden, even after an earlier selection."""
        layer = self.diffusion()
        node = next(n for n in self.view.each_layer() if n.layer_index() == layer)
        count = lambda: self.top.shapes(layer).size()

        def pick(visible):
            rows = overlap.candidates(self.view, pya.DPoint(7, -7), self.ed)
            self.assertEqual([r.path.layer for r in rows], [layer] if visible else [])
            self.assertEqual(any(i == layer for i, *_ in landmarks.displays(self.ed, "AN")), visible)
            self.mouse(7, -7)
            self.assertEqual([p.layer for p in self.view.object_selection], [layer] if visible else [])

        pick(True)
        self.press(ord("H"))
        self.assertTrue(self.view.has_selection())
        self.view.clear_selection()
        pick(True)
        self.press(ord("H"))
        self.assertTrue(node.visible)
        self.assertFalse(self.view.has_selection())
        pick(False)
        self.press(qt.Key_Backspace)
        self.assertEqual(count(), 1)
        self.view.select_all()  # Native range selection.
        selected = [p.layer for p in self.view.object_selection]
        self.assertTrue(selected)
        self.assertNotIn(layer, selected)
        self.view.clear_selection()
        self.press(ord("H"))
        pick(True)
        self.press(qt.Key_Backspace)
        self.assertEqual(count(), 0)
        self.undo()
        self.assertEqual(count(), 1)
        self.view.clear_selection()
        pick(True)
        node.visible = False
        gui.settle()
        self.assertFalse(self.view.has_selection())
        pick(False)
        node.visible = True
        pick(True)

    def select_layer(self, name):
        it = self.view.begin_layers()
        while not it.at_end() and (it.current().source_layer, it.current().source_datatype) != editor.LAYERS[name]:
            it.next()
        self.assertFalse(it.at_end())
        self.view.selected_layers = [it]
        self.view.current_layer = it
        gui.settle()
        return it.current()

    def test_layer_panel(self):
        """#572 No timer tick between the panel transaction and Backspace."""
        index = self.diffusion()
        node = self.select_layer("AN")
        for highlight in (False, True):
            if highlight:
                self.press(ord("H"))
                self.press(ord("H"))
                self.assertEqual(self.view.layer_focus(), 100)
            self.mouse(7, -7)
            self.assertEqual(self.view.selection_size(), 1)
            observations = []

            def changed():
                observations.append((self.view.selection_size(), self.view.is_transacting()))

            self.view.on_selection_changed += changed
            try:
                window.call_menu("cm_lv_toggle_visibility")
                self.assertFalse(node.visible)
                self.press(qt.Key_Backspace)
            finally:
                self.view.on_selection_changed -= changed
            self.assertEqual(observations, [(0, False)])
            self.assertEqual(self.top.shapes(index).size(), 1)
            self.undo()
            self.assertTrue(node.visible)
            self.mouse(7, -7)
            self.assertTrue(self.view.has_selection())
            window.call_menu("cm_redo")
            self.assertFalse(node.visible)
            self.assertFalse(self.view.has_selection())
            self.undo()
            self.assertTrue(node.visible)

    def test_layer_panel_reentry(self):
        """A selection observer can show the layer again after the hide has committed."""
        self.diffusion()
        node = self.select_layer("AN")
        self.mouse(7, -7)
        calls = []

        def show_again():
            calls.append((node.visible, self.view.is_transacting()))
            if len(calls) == 1 and not self.view.is_transacting():
                window.call_menu("cm_lv_show")

        self.view.on_selection_changed += show_again
        try:
            window.call_menu("cm_lv_hide")
        finally:
            self.view.on_selection_changed -= show_again
        self.assertEqual(calls, [(False, False)])
        self.assertTrue(node.visible)
        self.assertFalse(self.view.has_selection())
        self.undo()
        self.assertFalse(node.visible)
        self.undo()
        self.assertTrue(node.visible)

    def layer_tabs(self):
        """AN is absent from the second tab. M1 stays visible in both."""
        index = self.diffusion()
        window.call_menu("cm_lv_new_tab")
        self.assertEqual(self.view.current_layer_list, 1)
        self.select_layer("AN")
        window.call_menu("cm_lv_hide")
        self.view.current_layer_list = 0
        self.select_layer("AN")
        overlap.picker.watch()
        self.assertEqual(overlap.picker.watched, self.view)
        self.canvas.setFocus()
        return index

    def test_layer_tabs(self):
        index = self.layer_tabs()
        self.mouse(7, -7)
        self.assertTrue(self.view.has_selection())
        self.view.current_layer_list = 1
        self.press(qt.Key_Backspace)
        self.assertEqual(self.top.shapes(index).size(), 1)
        self.assertFalse(self.view.has_selection())
        self.mouse(-12, 0)
        for tab in (0, 1):
            self.view.current_layer_list = tab
            self.assertEqual(self.view.selection_size(), 1)

    def remove_metal(self, diffusion, action):
        """Only the visible M1 is erased, including on Redo."""
        def counts():
            return self.top.shapes(diffusion).size(), self.shapes.size()

        before = counts()
        after = (1, before[1] - 1)
        action()
        gui.settle()
        self.assertEqual(counts(), after)
        self.undo()
        self.assertEqual(counts(), before)
        window.call_menu("cm_redo")
        gui.settle()
        self.assertEqual(counts(), after)
        self.undo()
        self.assertEqual(counts(), before)

    def hide_on_click(self, hide):
        """The overlap timer must not restore the pre-click selection."""
        index = self.layer_tabs()
        metal = self.top.layout().layer(*editor.LAYERS["M1"])
        self.mouse(7, -7)
        self.assertEqual([p.layer for p in self.view.object_selection], [index])
        pending = []

        def changed():
            if not pending and any(p.layer == metal for p in self.view.object_selection):
                pending.append(overlap.picker.timer.isActive())
                hide()

        self.view.on_selection_changed += changed
        try:
            self.mouse(10, 7, mods=SHIFT)
        finally:
            self.view.on_selection_changed -= changed
        gui.settle()
        self.assertEqual(pending, [True])
        self.assertEqual([p.layer for p in self.view.object_selection], [metal])
        self.remove_metal(index, lambda: self.press(qt.Key_Backspace))

    def test_hide_on_click_tab(self):
        self.hide_on_click(lambda: setattr(self.view, "current_layer_list", 1))

    def test_hide_on_click_panel(self):
        self.hide_on_click(lambda: window.call_menu("cm_lv_hide"))

    def hide_on_replace(self, hide):
        """W clears the previous selection before it takes the new object."""
        index = self.layer_tabs()
        self.mouse(10, 7)
        self.mouse(7, -7, click=False)
        self.assertEqual([p.layer for p in self.view.object_selection],
                         [self.top.layout().layer(*editor.LAYERS["M1"])])
        cleared = []

        def changed():
            if not cleared and not self.view.has_selection():
                cleared.append(True)
                hide()

        self.view.on_selection_changed += changed
        try:
            self.press(ord("W"))
        finally:
            self.view.on_selection_changed -= changed
        self.assertTrue(cleared)
        self.assertNotIn(index, overlap.visible_layers(self.view, self.view.active_cellview_index))
        self.assertFalse(self.view.has_selection())
        self.press(qt.Key_Backspace)
        self.assertEqual(self.top.shapes(index).size(), 1)

    def test_replace_tab(self):
        self.hide_on_replace(lambda: setattr(self.view, "current_layer_list", 1))

    def test_replace_panel(self):
        self.hide_on_replace(lambda: window.call_menu("cm_lv_hide"))

    def hover(self, x, y, layer):
        self.mouse(x, y, click=False)
        deadline = time.monotonic() + 1
        # The preceding hover can remain until the timer visits the new point.
        def hovered():
            return [p.layer for p in self.view.each_object_selected_transient()]

        while hovered() != [layer] and time.monotonic() < deadline:
            time.sleep(.005)
            gui.settle()
        self.assertFalse(self.view.has_selection())
        self.assertEqual(hovered(), [layer])

    def cut_hidden_hover(self, hide):
        """Cut without moving the mouse must not promote a hidden hover."""
        index = self.layer_tabs()
        self.hover(7, -7, index)
        hide()
        self.assertFalse(self.view.has_transient_object_selection())
        window.call_menu("cm_cut")
        gui.settle()
        self.assertEqual(self.top.shapes(index).size(), 1)
        self.assertFalse(self.view.has_selection())

    def test_hover_cut_tab(self):
        self.cut_hidden_hover(lambda: setattr(self.view, "current_layer_list", 1))

    def test_hover_cut_panel(self):
        self.cut_hidden_hover(lambda: window.call_menu("cm_lv_hide"))

    def test_hide_by_undo_and_redo(self):
        """No stale target between a history step and the next Cut or Delete."""
        index = self.diffusion()
        node = self.select_layer("AN")
        manager = window.manager()
        for hide, show in ((window.cm_undo, "cm_redo"), (window.cm_redo, "cm_undo"),
                           (manager.undo, "cm_redo"), (manager.redo, "cm_undo")):
            for hover in (False, True):
                with self.subTest(hide=hide, hover=hover):
                    window.call_menu("cm_lv_hide")
                    window.call_menu("cm_lv_show" if show == "cm_redo" else "cm_undo")
                    self.assertTrue(node.visible)
                    self.mouse(-8, -8, click=False)
                    if hover:
                        self.hover(7, -7, index)
                    else:
                        self.mouse(7, -7)
                        self.assertEqual([p.layer for p in self.view.object_selection], [index])
                    hide()
                    self.assertFalse(node.visible)
                    self.assertFalse(self.view.selection_size() or self.view.has_transient_object_selection())
                    window.call_menu("cm_cut" if hover else "cm_delete")
                    self.assertEqual(self.top.shapes(index).size(), 1)
                    window.call_menu(show)
                    self.assertTrue(node.visible)

    def test_rejected_history_keeps_hover(self):
        """Discard a hidden hover only after the final history check accepts the step."""
        class Refuse(pya.EditorCheck):
            def history(self, before, undo):
                return before

        index = self.diffusion()
        node = self.select_layer("AN")
        window.call_menu("cm_lv_hide")
        window.cm_undo()
        self.hover(7, -7, index)
        guard = Refuse()
        guard.watch(self.top.layout())
        try:
            window.manager().redo()
        finally:
            guard.detach()
        self.assertTrue(node.visible)
        self.assertEqual([p.layer for p in self.view.each_object_selected_transient()], [index])
        self.hover(10, 7, self.top.layout().layer(*editor.LAYERS["M1"]))
        window.manager().redo()
        self.assertFalse(node.visible)
        self.assertTrue(self.view.has_transient_object_selection())
        self.remove_metal(index, lambda: window.call_menu("cm_cut"))

    def test_visible_hover_cut(self):
        index = self.layer_tabs()
        self.hover(10, 7, self.top.layout().layer(*editor.LAYERS["M1"]))
        self.view.current_layer_list = 1
        self.assertTrue(self.view.has_transient_object_selection())
        self.remove_metal(index, lambda: window.call_menu("cm_cut"))

    def test_layer_marks(self):
        self.select_layer("M1")
        focus.toggle("A")
        self.assertEqual(len(focus.marks), 2)
        window.call_menu("cm_lv_toggle_visibility")
        self.assertFalse(focus.marks or focus.names)
        panel.tick()
        self.assertFalse(focus.marks or focus.names)
        self.undo()
        self.assertEqual(len(focus.marks), 2)

    def test_other_cellview(self):
        """A visible M1 of the second layout must not light a hidden net in the first."""
        view = self.view
        other = window.create_layout("TR-1um", 2)
        other.cell = other.layout().create_cell("OTHER")
        other.cell.shapes(other.layout().layer(*editor.LAYERS["M1"])).insert(B(0, 0, 4000, 4000))
        view.active_cellview_index = 0
        view.add_missing_layers()
        view.clear_selection()
        gui.settle()
        panel.tick()
        self.assertFalse(self.ed.dirty)
        nodes = {n.source_cellview_(True): n for n in view.each_layer()
                 if (n.source_layer, n.source_datatype) == editor.LAYERS["M1"]}
        self.assertEqual(set(nodes), {0, 1})
        nodes[0].visible = False
        self.assertTrue(nodes[1].visible)
        self.assertNotIn("M1", focus._visible(self.ed))
        self.mouse(-12, 0, click=False)
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, [])
        nodes[0].visible = True
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, ["A"])

    def test_hide_overlap(self):
        layer = self.diffusion()
        self.put(None, "M1", 5000, -9000, 9000, -5000)
        metal = self.top.layout().layer(*editor.LAYERS["M1"])
        rows = lambda: overlap.candidates(self.view, pya.DPoint(7, -7), self.ed)
        self.assertEqual({r.path.layer for r in rows()}, {layer, metal})
        self.view.object_selection = [r.path for r in rows()]
        self.press(ord("H"))
        self.press(ord("H"))
        self.assertEqual([p.layer for p in self.view.object_selection], [metal])
        self.assertEqual([r.path.layer for r in rows()], [metal])
        self.view.clear_selection()
        self.mouse(7, -7)
        self.assertEqual([p.layer for p in self.view.object_selection], [metal])
        # The mask changes with the current layer, even before the dock timer.
        it = self.view.begin_layers()
        while it.current().layer_index() != layer:
            it.next()
        self.view.current_layer = it
        self.assertFalse(self.view.has_selection())
        self.assertEqual([r.path.layer for r in rows()], [layer])

    def test_hide_occurrence(self):
        layout = self.top.layout()
        cell = layout.create_cell("DIFFUSION")
        layer = layout.layer(*editor.LAYERS["AN"])
        cell.shapes(layer).insert(B(5000, -9000, 9000, -5000))
        inst = self.top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans()))
        self.view.max_hier_levels = 10
        gui.settle()
        panel.tick()
        path = pya.ObjectInstPath()
        path.top, path.cv_index = self.top.cell_index(), self.view.active_cellview_index
        path.append_path(pya.InstElement(inst))
        self.view.object_selection = [path]
        self.assertTrue(self.view.has_selection())
        self.press(ord("H"))
        self.press(ord("H"))
        self.assertFalse(self.view.has_selection())
        self.mouse(7, -7)
        self.assertFalse(self.view.has_selection())
        self.assertFalse(overlap.candidates(self.view, pya.DPoint(7, -7), self.ed))
        self.press(ord("H"))
        self.view.max_hier_levels = 1  # A collapsed cell has a box of its own.
        self.view.object_selection = [path]
        self.press(ord("H"))
        self.press(ord("H"))
        self.assertTrue(self.view.has_selection())

    def test_hide_during_move(self):
        layer = self.diffusion()
        for tool, x in (("move", 7), ("partial", 9)):
            with self.subTest(tool=tool):
                focus.clear()
                self.mode(tool)
                self.mouse(x, -7)
                self.mouse(x + 2, -7, click=False)
                self.assertIsNotNone(hooks.move)
                self.press(ord("H"))
                self.assertIsNotNone(hooks.move)
                self.press(ord("H"))
                self.assertIsNone(hooks.move)
                self.assertFalse(self.view.has_selection())
                self.mode(tool)
                self.mouse(x, -7)
                self.mouse(x + 2, -7, click=False)
                self.assertIsNone(hooks.move)
                self.view.cancel()
                self.assertEqual([s.bbox() for s in self.top.shapes(layer).each()], [B(5000, -9000, 9000, -5000)])

    def test_keep_visible_move(self):
        """H need not cancel a move of metal which remains visible."""
        for tool, x in (("move", -12), ("partial", -9)):
            with self.subTest(tool=tool):
                focus.clear()
                self.mode(tool)
                self.mouse(x, 0)
                self.mouse(x + 2, 0, click=False)
                move = hooks.move
                self.assertIsNotNone(move)
                self.press(ord("H"))
                self.press(ord("H"))
                self.assertIs(hooks.move, move)
                self.view.cancel()

    def test_hidden_metal_still_checked(self):
        """Hide the wire and its neighbors between clicks. The guard still sees both nets."""
        before = self.content()
        self.addCleanup(self.view.set_layer_focus, [], 0)
        for x, rule in ((8, "M1.S1"), (12, "SHORT")):
            with self.subTest(rule=rule):
                self.view.set_layer_focus([], 0)
                self.mode("path")
                self.mouse(-12, 0)
                self.view.set_layer_focus([pya.LayerInfo(*editor.LAYERS["AN"])], 100)
                self.mouse(x, 0, click=False)
                self.assertIn(rule, [f.rule for f in hooks.faults], panel.status.text)
                self.key(qt.Key_Return)
                self.assertEqual(self.content(), before)
                self.assertIn(rule if rule != "SHORT" else "Short: A, B", panel.status.text)
                self.view.cancel()

    def test_pointer(self):
        """Shift+H takes the net under the pointer. Unknown metal is refused and named by nobody."""
        self.mouse(-12, 0, click=False)
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, ["A"])
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, [])
        self.mouse(10, 7, click=False)
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, [])
        self.assertIn("No net on this metal", panel.status.text)
        # It is no other net, so it removes a highlight.
        focus.show(["A"])
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, [])

    def test_names(self):
        """Only metal with one known net has a name, and only when it fits."""
        def shown():
            return sorted((name, (at.x, at.y)) for name, _, at in net_focus.labels(
                self.ed.base, self.view.box().to_itype(.001), ["M1", "M2"],
                1000 * self.view.box().width() / self.canvas.width))
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        names = shown()
        self.assertEqual({n for n, _ in names}, {"A", "B", "C", "D"})
        self.assertEqual(len(names), 5)
        focus._name()
        self.assertFalse(focus.names)  # Only while the user highlights something.
        focus.cycle()
        self.assertEqual(len(focus.names), 5)
        focus.toggle("A")
        self.assertEqual(len(focus.names), 2)
        focus.toggle("A")
        self.image("focus-names")
        self.view.zoom_box(pya.DBox(-600, -400, 600, 400))
        self.assertEqual(shown(), [])
        focus._name()
        self.assertFalse(focus.names)
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        focus._name()
        self.assertEqual(len(focus.names), 5)
        self.press(qt.Key_Escape)
        self.assertFalse(focus.names)

    def test_drawing(self):
        """Pan, zoom, a drawing and Undo keep the marks on the metal of the net."""
        focus.toggle("A")
        boxes = lambda: sorted(str(p.bbox()) for _, p in net_focus.outlines(self.ed.base, "A"))
        self.assertEqual(len(focus.marks), 2)
        self.view.pan_left()
        self.view.zoom_box(pya.DBox(-24, -14, 16, 10))
        gui.settle()
        self.assertEqual(len(focus.marks), 2)
        start = boxes()
        self.mode("path")
        self.mouse(-12, 0)
        self.mouse(-12, 8, click=False)
        self.assertEqual(focus.nets, ["A"])
        # Esc ends the drawing first.
        self.press(qt.Key_Escape)
        self.view.cancel()
        self.assertEqual(focus.nets, ["A"])
        self.mode("path")
        self.mouse(-12, 0)
        self.mouse(-12, 8, double=True)
        panel.tick()
        self.assertEqual((len(focus.marks), len(boxes())), (1, 1))
        window.call_menu("cm_undo")
        # The old outline is gone at once, not with the next extraction.
        self.assertFalse(focus.marks)
        gui.settle()
        panel.tick()
        self.assertEqual((len(focus.marks), boxes()), (2, start))
        self.image("focus-undo")

    def test_place_and_net(self):
        """A drawing shows its placeable area. The net keeps its marks, and its dimming returns."""
        focus.toggle("A")
        self.assertEqual(set(panel.spotlight.areas), {"net"})
        self.mode("path")
        self.mouse(-12, 0)
        self.mouse(-8, 0, click=False)
        while hooks.area.busy:
            gui.app.processEvents()
        self.assertEqual(set(panel.spotlight.areas), {"net", "place"})
        self.assertTrue(focus.marks)
        self.view.cancel()
        gui.settle()
        self.assertEqual(set(panel.spotlight.areas), {"net"})

    def test_many_shapes(self):
        """Beyond the limit the rest stays bright as an area."""
        self.addCleanup(setattr, net_focus, "OUTLINES", net_focus.OUTLINES)
        net_focus.OUTLINES = 1
        before = self.contrasts()
        focus.toggle("A")
        self.assertEqual(len(focus.marks), 1)
        after = self.contrasts()
        for k in ("A", "A2"):
            self.assertLess(abs(after[k] - before[k]), .15 * before[k], (k, before, after))

    def test_button(self):
        panel.net.currentText = "B"
        panel.call(panel.net_focus.toggle, panel.net.currentText)
        self.assertEqual(focus.nets, ["B"])
        panel.call(panel.net_focus.toggle, panel.net.currentText)
        self.assertEqual(focus.nets, [])


if __name__ == "__main__":
    suite = unittest.TestSuite(NetFocus(name) for name in vars(NetFocus) if name.startswith("test_")
                               and (not os.environ.get("ONLY") or name in os.environ["ONLY"].split()))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("The highlight is wrong")
