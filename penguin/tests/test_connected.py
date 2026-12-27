# SPDX-License-Identifier: GPL-3.0-or-later
"""Widen a selection along connected wires and delete a wire, through menu actions and clicks."""
from pathlib import Path
import sys
import unittest

import pya
from penguin import connected, editor, overlap, schematic, verify
from penguin.physical import Anchor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
from test_overlap import Overlap, panel, settle, window

B, P, R = pya.Box, pya.Point, pya.Region
WIDEN, DELETE = ("edit_menu.selection_menu." + n for n in ("penguin_expand", "penguin_delete_route"))
FRAME = pya.DBox(-35, -25, 45, 35)


def path(*points, width=2000):
    return pya.Path([P(x * 1000, y * 1000) for x, y in points], width)


class Connected(unittest.TestCase):
    setUpClass = classmethod(lambda cls: Overlap.setUpClass.__func__(cls))
    show, plain, put = Overlap.show, Overlap.plain, Overlap.put
    position, mouse, click = Overlap.position, Overlap.mouse, Overlap.click

    def wires(self, net="A", **items):
        """name=(layer, shape); every wire is tagged like a drawn one."""
        for name, (layer, shape) in items.items():
            made = self.put(self.top, layer, shape)
            if layer != "V1" and net:
                made.set_property(editor.NET, editor.PREFIX + net)
            self.names[layer, str(made)] = name

    def attach(self):
        self.ed = panel.add_editor(self.view, self.top)
        self.show(FRAME)

    def selected(self):
        table = {self.layout.find_layer(*editor.LAYERS[k]): k for k in ("M1", "V1", "M2", "GC", "CO")}
        return sorted(self.names[table[p.layer], str(p.shape)] for p in self.view.object_selection)

    def press(self, action):
        window.menu().action(action).trigger()
        settle()

    def stages(self, x, y):
        self.click(pya.DPoint(x, y))
        self.assertEqual(len(self.selected()), 1, panel.status.text)
        result = []
        for _ in range(4):
            before = self.selected()
            self.press(WIDEN)
            if self.selected() == before:
                break
            result.append(self.selected())
        self.assertIn("これ以上", panel.status.text)
        return result

    def setUp(self):
        self.names = {}

    def tree(self):
        """Two runs, a T, a corner and a via to M2, plus a separate piece of the same net."""
        self.plain()
        self.wires(a1=("M1", path((-20, 0), (0, 0))), a2=("M1", path((0, 0), (20, 0))),
                   b=("M1", path((0, 0), (0, 16))), c=("M1", path((0, 15), (15, 15))),
                   pad=("M1", B(13300, 13300, 16700, 16700)), via=("V1", B(14300, 14300, 15700, 15700)),
                   top=("M2", path((15, 15), (35, 15), width=3400)), far=("M1", B(-20000, -20000, -10000, -17000)))
        self.wires("B", other=("M1", path((-20, 8), (-6, 8))))
        self.attach()

    def test_stages(self):
        self.tree()
        before = verify.revision(self.top)
        everything = ["a1", "a2", "b", "c", "pad", "top", "via"]
        self.assertEqual(self.stages(7, 15), [["b", "c", "pad"], everything])
        self.assertEqual(self.stages(0, 9), [["b", "c", "pad"], everything])
        self.assertEqual(self.stages(-12, 0), [everything])
        self.assertEqual(self.stages(28, 15), [everything])
        # Selecting another wire starts again.
        self.click(pya.DPoint(7, 15))
        self.press(WIDEN)
        self.click(pya.DPoint(0, 9))
        self.press(WIDEN)
        self.assertEqual(self.selected(), ["b", "c", "pad"])
        self.assertEqual(verify.revision(self.top), before)
        self.assertFalse(self.view.is_transacting())

    def test_terminal_ends_a_wire(self):
        self.tree()
        # The third stage passes the terminal, the first two do not.
        self.ed.base.anchors.append(Anchor("A", "M1", P(0, 0), "M1.D"))
        self.assertEqual(self.stages(-12, 0), [["a1", "a2", "b", "c", "pad", "top", "via"]])
        self.assertEqual(self.stages(7, 15), [["b", "c", "pad"], ["b", "c", "pad", "top", "via"],
                                              ["a1", "a2", "b", "c", "pad", "top", "via"]])

    def test_branch_in_the_middle_of_a_wire(self):
        self.plain()
        self.wires(long=("M1", B(-20000, -1000, 20000, 1000)), stem=("M1", B(-1000, 900, 1000, 9000)),
                   turn=("M1", path((0, 8), (12, 8))))
        self.attach()
        self.assertEqual(self.stages(8, 8), [["stem", "turn"], ["long", "stem", "turn"]])
        self.assertEqual(self.stages(-12, 0), [["long", "stem", "turn"]])

    def test_boxes_and_diagonal(self):
        self.plain()
        self.wires(left=("M1", B(-20000, -1000, -4000, 1000)), right=("M1", B(-6000, -1000, 6000, 1000)),
                   butt=("M1", B(6000, -1000, 12000, 1000)),
                   slope=("M1", path((11, 0), (21, 10))), end=("M1", path((20.5, 9.5), (20.5, 20))))
        self.attach()
        everything = ["butt", "end", "left", "right", "slope"]
        for x, y in ((-14, 0), (0, 0), (16, 5), (20.5, 16)):
            self.assertEqual(self.stages(x, y), [everything], (x, y))

    def refused(self, text, actions=(WIDEN, DELETE)):
        before, kept = verify.revision(self.top), [overlap.describe(p) for p in self.view.object_selection]
        for action in actions:
            self.press(action)
            self.assertIn(text, panel.status.text)
            self.assertEqual([overlap.describe(p) for p in self.view.object_selection], kept)
        self.assertEqual(verify.revision(self.top), before)

    def test_drawn_device_excludes_only_overlapping_poly_and_contacts(self):
        self.plain()
        self.assertEqual(editor.PROCESS.cut_metals, {"V1": {"M1", "M2"}, "CO": {"M1", "GC"}})
        for x, layer in ((0, "AN"), (10000, "AP")):
            self.put(self.top, layer, B(x, 0, x + 5000, 5000))
        self.attach()
        wires = connected.Wires(self.ed)
        shapes = pya.Shapes()
        for x in (0, 10000):
            touching = shapes.insert(B(x - 1000, 0, x, 1000))
            crossing = shapes.insert(B(x - 500, 0, x + 500, 1000))
            for layer in ("GC", "CO"):
                self.assertTrue(wires.owned(layer, touching))
                self.assertIn("手描きの素子", wires.refusal(layer, crossing))
            self.assertTrue(wires.owned("M1", crossing))

    def test_unknown_short_and_cell(self):
        self.plain()
        self.wires(None, free=("M1", path((-20, 15), (-10, 15))), free2=("M1", path((-10, 15), (0, 15))))
        self.wires("A", a=("M1", path((-20, 0), (0, 0))))
        self.wires("B", b=("M1", path((0, 0), (20, 0))))
        self.wires("C", c=("M1", path((-20, -12), (-5, -12))))
        child = self.layout.create_cell("CHILD")
        self.put(child, "M1", B(0, 0, 8000, 2000))
        self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(25000, -20000)))
        self.attach()
        mode = panel.mode.currentText
        self.addCleanup(lambda: setattr(panel.mode, "currentText", mode))
        panel.mode.currentText = editor.WHILE_DRAWING  # Enforce does not let Undo bring a short back.
        self.refused("選んでから")
        for spot, text, gone in (((-15, 15), "どのネットにも", 1), ((-15, 0), "短絡", 1), ((29, -19), "セルの中", 0)):
            self.click(pya.DPoint(*spot))
            self.assertTrue(self.view.has_selection())
            self.refused(text, (WIDEN,) if gone else (WIDEN, DELETE))
            if gone:
                # Without one net only the selected wire goes. That is how a short is repaired.
                metal, before = self.top.shapes(self.layout.layer(*editor.LAYERS["M1"])), verify.revision(self.top)
                count = metal.size()
                self.press(DELETE)
                self.assertEqual(metal.size(), count - 1, panel.status.text)
                window.cm_undo()
                settle()
                panel.tick()
                self.assertEqual(verify.revision(self.top), before)
        self.click(pya.DPoint(-15, -12))
        self.press(WIDEN)
        self.assertEqual(self.selected(), ["c"])
        self.view.switch_mode("path")
        settle()
        self.press(WIDEN)
        self.assertIn("Select", panel.status.text)

    def linked(self):
        panel.demo()
        self.addCleanup(window.close_current_view)
        panel.call(channels.place_and_route, panel)
        self.ed = panel.require()
        self.view, self.top, self.layout = self.ed.view, self.ed.top, self.ed.top.layout()
        self.show(self.top.dbbox().enlarged(3))

    def test_whole_net_matches_the_extraction(self):
        self.linked()
        before, tested = verify.revision(self.top), 0
        tables = {k: self.layout.find_layer(*editor.LAYERS[k]) for k in ("M1", "V1", "M2", "GC", "CO")}
        fixed = {}
        for name, index in tables.items():
            it = self.top.begin_shapes_rec(index)
            it.min_depth = 1
            fixed[name] = R(it) + R([s.polygon for s in self.top.shapes(index).each()
                                     if s.property(schematic._ID) is not None])
        for net in schematic.nets(self.ed.project):
            seed = next((s for s in self.top.shapes(tables["M1"]).each()
                         if editor.tag(s, editor.NET) == net and s.property(schematic._ID) is None), None)
            if seed is None:
                continue
            tested += 1
            item = pya.ObjectInstPath()
            item.cv_index, item.top = self.view.active_cellview_index, self.top.cell_index()
            item.layer, item.shape = tables["M1"], seed
            self.view.object_selection = [item]
            for _ in range(4):
                self.press(WIDEN)
            self.assertIn("これ以上", panel.status.text)
            for name, index in tables.items():
                chosen = R([p.shape.polygon for p in self.view.object_selection if p.layer == index])
                actual = self.ed.base.region(net, name)
                self.assertTrue((chosen - actual).is_empty(), (net, name))
                self.assertTrue((actual - fixed[name] - chosen).is_empty(), (net, name))
        self.assertGreaterEqual(tested, 3)
        self.assertEqual(verify.revision(self.top), before)

    def test_delete_and_undo(self):
        self.linked()
        before, links = verify.revision(self.top), len(self.ed.base.flightlines())
        self.assertEqual(links, 0)
        wires = connected.Wires(self.ed)
        shape = next(s for s in self.top.shapes(wires.indices["M1"]).each()
                     if editor.tag(s, editor.NET) == "Y" and wires.owned("M1", s))
        expected = len(wires.expand([("M1", shape)], connected.ROUTE))
        count = sum(self.top.shapes(i).size() for i in wires.numbers)
        item = pya.ObjectInstPath()
        item.cv_index, item.top = self.view.active_cellview_index, self.top.cell_index()
        item.layer, item.shape = wires.indices["M1"], shape
        self.view.object_selection = [item]
        self.press(DELETE)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertIn("消しました", panel.status.text)
        self.assertEqual(sum(self.top.shapes(i).size() for i in wires.numbers), count - expected)
        panel.tick()
        opens = [i for i in self.ed.issues if i.rule == "OPEN"]
        self.assertEqual({n for i in opens for n in i.nets}, {"Y"})
        self.assertIn("Y", " ".join(panel.issues.item(i).text for i in range(panel.issues.count)))
        window.cm_undo()
        settle()
        panel.tick()
        self.assertEqual(verify.revision(self.top), before)
        self.assertFalse(self.ed.base.flightlines())

    def test_shortcuts_are_free(self):
        menu, used = window.menu(), {}

        def walk(root):
            for item in menu.items(root):
                if menu.is_menu(item):
                    walk(item)
                elif key := menu.action(item).effective_shortcut():
                    used.setdefault(key, []).append(item)

        for root in ("file_menu", "edit_menu", "view_menu", "bookmark_menu", "display_menu", "tools_menu",
                     "macros_menu", "help_menu", "@secrets", "@toolbar"):
            walk(root)
        self.assertEqual(used["U"], [WIDEN])
        self.assertEqual([v for v in used.values() if DELETE in v], [[DELETE]])
        self.assertIn(DELETE, used.get("Shift+Del", []))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Connected)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Following connected wires failed")
