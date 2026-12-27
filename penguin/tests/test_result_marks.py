# SPDX-License-Identifier: GPL-3.0-or-later
"""Select rows of an official result with real clicks and keys, and look at the marks in the layout.

The layouts are synthetic, the verdicts come from the unmodified TR-1um decks.
Pictures of every selected row are kept in PENGUIN_RESULTS.
"""
from collections import Counter
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import pya
from penguin import deck_rules, dimension, editor, explain, reports, result_marks, schematic, ui, wording

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "xschem"), str(Path(__file__).resolve().parent)]
import examples
from inverter_fixture import route_inverter
import plain_circuits
import result_rows

B, qt, app = pya.Box, pya.Qt, pya.QApplication.instance()
SHOTS = Path(os.environ.get("PENGUIN_RESULTS") or tempfile.mkdtemp(prefix="penguin-marks-"))


class ResultMarks(unittest.TestCase):
    attached = False

    def setUp(self):
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)
        folder = tempfile.TemporaryDirectory(prefix="penguin-marks-", dir=os.environ.get("PENGUIN_RESULTS"))
        self.addCleanup(folder.cleanup)
        self.folder, self.dock = folder.name, ui.panel
        window = self.dock.window
        window.resize(1500, 950)
        window.show()
        project = schematic.read(examples.make(self.folder)["inv"])
        cv = window.create_layout(project["pdk"], 1)
        self.top = cv.layout().create_cell(project["cell"])
        cv.cell = self.top
        schematic.apply(self.top, project)
        route_inverter(self.top, project)
        self.points = {label: p for _, _, p, label, _ in schematic.anchors(self.top, project)}
        self.project = project

    def shapes(self, layer):
        return self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer]))

    def cut(self, point):
        for shape in list(self.shapes("M1").each()):
            if shape.is_path() and any((q - point).length() < 100 for q in shape.path.each_point()):
                shape.delete()

    def verify(self, clean=False):
        dock = self.dock
        if not self.attached:
            self.ed = dock.add_editor(dock.window.current_view(), self.top, self.project)
            self.ed.bridge = schematic.Bridge(self.project)
        self.ed.view.zoom_fit()
        self.settle()
        dock.run_verify(self.folder)
        dock.job.present = True
        end = time.monotonic() + 90
        while dock.job and time.monotonic() < end:
            self.settle()
            time.sleep(.02)
        self.assertTrue(dock.report, dock.status.text)
        if clean:  # A clean result opens only on request. Before the first one there is no window at all.
            self.assertFalse(hasattr(dock, "findings") and dock.findings.dialog.isVisible())
            dock.buttons["Findings"].click()
        self.found = dock.findings
        self.assertTrue(self.found.dialog.isVisible(), dock.status.text)
        self.settle()
        return self.found

    def settle(self):
        for _ in range(5):
            app.processEvents()

    def rows(self):
        return [item.text(0) for table in self.found.tables for item in result_rows.items(table)]

    def current(self):
        """The selected rows of both tables."""
        return [item.text(0) for t in self.found.tables for item in t.tree.selectedItems()]

    def click(self, text):
        """Click a row of the list where the pointer would be."""
        item = next((i for t in self.found.tables for i in result_rows.items(t) if i.text(0).startswith(text)), None)
        self.assertIsNotNone(item, f"{text}: {self.rows()}")
        tree = item.treeWidget()
        tree.scrollToItem(item)
        self.settle()
        area = tree.visualItemRect(item)
        at, port = pya.QPoint(area.left + 20, area.center().y), tree.viewport
        for kind, held in ((pya.QEvent.MouseButtonPress, qt.LeftButton), (pya.QEvent.MouseButtonRelease, qt.NoButton)):
            app.sendEvent(port, pya.QMouseEvent(kind, pya.QPointF(at.x, at.y), qt.LeftButton, held, qt.NoModifier))
            self.settle()
        self.assertEqual(self.current(), [item.text(0)])
        return item

    def key(self, widget, key):
        for kind in (pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            app.sendEvent(widget, pya.QKeyEvent(kind, int(key), qt.NoModifier))
            self.settle()

    def shot(self, name):
        self.settle()
        self.dock.window.grab().save(str(SHOTS / f"{name}.png"))

    def one(self, kind):
        found = [m for m in self.dock.focus if isinstance(m, kind)]
        self.assertEqual(len(found), 1, self.dock.focus)
        return found[0]

    def values(self, figure):
        return [p.text for p in figure.parts if isinstance(p, pya.QLabel)]

    def dimmed(self):
        return "result" in self.dock.spotlight.areas

    def sees(self, box):
        self.assertTrue(box.to_dtype(self.ed.dbu).inside(self.ed.view.box()), (self.ed.view.box(), box))

    def drawn_rules(self):
        """Three bars of M1 away from the circuit, and a via too near the edge of its metal."""
        self.shapes("M1").insert(B(60000, 0, 63000, 12000))
        self.shapes("M1").insert(B(64100, 0, 67100, 12000))
        self.shapes("M1").insert(B(80000, 0, 81200, 12000))
        self.shapes("M1").insert(B(100000, 0, 103000, 3400))
        self.shapes("M2").insert(B(99000, -1000, 105000, 5000))
        self.shapes("V1").insert(B(101000, 1000, 102400, 2400))

    def test_rules_show_the_value_and_the_limit_at_the_place(self):
        self.drawn_rules()
        self.cut(self.points["port.GND"])
        before = ""
        found = self.verify()
        self.assertFalse(self.dock.focus, "Opening alone must not mark anything")
        self.assertEqual((found.chosen, self.current()), (-1, []))
        self.assertFalse(found.about.isVisible() or found.summary.isVisible() or found.panel.isVisible())
        for text in ("✕ LVS 2", "✕ DRC 3"):
            self.assertIn(text, result_rows.verdict(found))
        self.assertFalse([row for row in self.rows() if "。" in row or len(row) > 40], self.rows())
        # Every official marker stands behind exactly one row.
        numbers = [n for p in found.entries if p.kind == "rule" for n in p.places[0].items]
        self.assertEqual(sorted(numbers), list(range(self.dock.report["drc_count"])))
        self.shot("list")
        cases = (("M1 間隔 (最小 1.4、実際 1.1)", B(63000, 5000, 64100, 7000), ["1.1", "≥ 1.4"]),
                 ("M1 幅 (最小 1.8、実際 1.2)", B(80000, 5000, 81200, 7000), ["1.2", "≥ 1.8"]),
                 ("V1 の M1 包囲 (最小 1、実際 0.6)", B(102400, 1200, 103000, 2200), ["0.6", "≥ 1"]))
        for number, (row, box, values) in enumerate(cases):
            with self.subTest(row):
                self.click(row)
                figure = self.one(dimension.Figure)
                self.assertEqual(self.values(figure), values)
                self.assertTrue(self.dimmed())
                self.sees(box)
                self.assertNotEqual(str(self.ed.view.box()), before)
                before = str(self.ed.view.box())
                self.shot(f"rule-{number}")
        self.click("分離 (GND)")
        self.one(result_marks.Relation)
        self.shot("split")

    def test_a_split_net_names_its_pieces_and_links_them(self):
        self.cut(self.points["port.GND"])
        self.verify()
        self.assertEqual(self.rows(), ["分離 (GND)"] * 2)
        self.assertTrue(self.found.lvs.tree.isVisible() and not self.found.drc.tree.isVisible())
        self.assertIn("✓ DRC", self.found.drc.head.text)
        self.click("分離 (GND)")
        figure = self.one(result_marks.Relation)
        self.assertEqual(len(self.values(figure)), 2, "Only the two ends of this connection have a name")
        self.assertEqual(len(figure.links), 1)
        self.named_metal(figure)
        self.assertTrue(self.dimmed())
        self.shot("open")

    def test_a_lone_gate_floats(self):
        self.cut(self.points["M7.G"])
        gate = self.points["M2.G"]
        self.shapes("M1").insert(pya.Path([gate, pya.Point(gate.x, 20000)], 1800))
        self.verify()
        self.click("浮遊 (M7.G)")
        self.assertIn("M7.G", self.values(self.one(result_marks.Relation)))
        self.shot("floating")

    def attach(self):
        """Attach takes intact devices only. Damage comes later, as in real work."""
        self.ed = self.dock.add_editor(self.dock.window.current_view(), self.top, self.project)
        self.ed.bridge = schematic.Bridge(self.project)
        self.dock.refresh()
        self.attached = True

    def device(self, name):
        return next(i for i in self.top.each_inst() if schematic.instance_name(i) == name)

    def active(self, name, layer):
        return self.device(name).bbox(self.top.layout().layer(*editor.LAYERS[layer]))

    def test_a_wrong_width_has_an_arrow_and_both_values(self):
        self.attach()
        box = self.active("M2", "AN")
        self.shapes("AN").insert(B(box.left, box.top - 100, box.right, box.top + 1000))
        self.verify()
        self.click("M2 の W (回路図 3.4、実際 4.4)")
        figure = self.one(result_marks.Sides)
        self.assertEqual(self.values(figure), ["W 実際 4.4", "W 回路図 3.4"])
        (low, high, *_, goals), = figure.sizes
        self.assertEqual((low.p1.y, high.p1.y), (box.bottom / 1000, box.top / 1000 + 1))
        # Only the upper edge has moved, so only it has another place in the schematic.
        self.assertEqual([goal.p1.y for goal in goals], [box.top / 1000])
        self.assertTrue(self.dimmed())
        self.sees(box)
        self.shot("width")

    def test_a_wrong_length_has_an_arrow_and_both_values(self):
        self.attach()
        gate = self.active("M7", "GC")
        middle = (self.points["M7.S"].x + self.points["M7.D"].x) // 2
        self.shapes("GC").insert(B(middle, gate.bottom, middle + 900, gate.top))
        self.verify()
        self.click("M7 の L (回路図 1、実際 1.4)")
        self.assertEqual(self.values(self.one(result_marks.Sides)), ["L 実際 1.4", "L 回路図 1"])
        self.shot("length")

    def test_a_missing_device_has_a_dashed_frame_where_it_was(self):
        place = self.device("M7").bbox()
        self.attach()
        self.device("M7").delete()
        self.verify()
        self.click("素子がない (M7)")
        figure = self.one(result_marks.Empty)
        self.assertEqual(self.values(figure), ["素子がない (M7)"])
        self.assertEqual(figure.frames[0].bbox(), place)
        self.sees(place)
        self.assertTrue(self.dimmed())
        self.shot("missing")

    def test_a_missing_device_without_a_known_place_is_shown_beside_its_nets(self):
        self.attach()
        self.device("M7").delete()
        self.verify()
        self.ed.places = {}
        self.click("素子がない (M7)")
        figure = self.one(result_marks.Empty)
        self.assertEqual(self.values(figure), ["素子がない (M7)、元の場所は不明"])
        frame = figure.frames[0].bbox()
        self.assertFalse(frame.overlaps(self.device("M2").bbox()))
        self.sees(frame)
        self.shot("missing-unknown")

    def plain_nand(self):
        """A finished NAND2 of bare PCells, attached. ``change`` damages it in one edit."""
        self.project = schematic.read(examples.make(Path(self.folder) / "plain")["nand"])
        cv = self.dock.window.create_layout(self.project["pdk"], 1)
        self.top = cv.layout().create_cell(self.project["cell"])
        cv.cell = self.top
        plain_circuits.place(self.top, self.project)
        plain_circuits.finish(self.top, self.project)
        self.attach()
        self.dock.mode.currentText = editor.WHILE_DRAWING  # Where such edits pass.
        self.assertTrue(self.ed.free)

    def change(self, edit, *sizes):
        self.ed.view.transaction("edit")
        for name, key, value in sizes:
            self.device(name).change_pcell_parameter(key, value)
        edit()
        self.ed.view.commit()
        self.settle()
        self.dock.tick()
        for name, key, value in sizes:  # The edit was not taken back.
            self.assertEqual(self.device(name).pcell_parameter(key), value)

    def sized(self, row, values, name):
        """This row, and no row that only says that something differs."""
        self.assertFalse([r for r in self.rows() if "回路図と違う素子" in r or "原因不明" in r], self.rows())
        self.click(row)
        figure = self.one(result_marks.Sides)
        self.assertEqual(self.values(figure), values)
        self.shot(name)
        return figure

    def wires_of(self, point):
        """The M1 paths with an end at this place in µm."""
        at = pya.DPoint(*point).to_itype(self.ed.dbu)
        return [s for s in list(self.shapes("M1").each())
                if s.is_path() and any((q - at).length() < 100 for q in s.path.each_point())]

    def test_a_wrong_width_beside_a_missing_device(self):
        self.plain_nand()
        self.change(lambda: self.device("M1").delete(), ("M2", "w", 6.0))
        found = self.verify()
        lvs = [item.text(0) for item in result_rows.items(found.lvs)]
        self.assertEqual(lvs, ["素子がない (M1)", "M2 の W (回路図 3.4、実際 6)"])
        self.assertFalse(self.dock.report["lvs_match"])
        figure = self.sized("M2 の W", ["W 実際 6", "W 回路図 3.4"], "nand-missing-width")
        # The PCell grows on both sides.
        self.assertEqual([goal.p1.y for goal in figure.sizes[0][-1]], [-1.7, 1.7])
        self.click("素子がない (M1)")
        self.one(result_marks.Empty)

    def test_a_wrong_width_beside_a_split_net(self):
        self.plain_nand()
        wire, = self.wires_of((20, 9))
        self.change(wire.delete, ("M2", "w", 6.0))
        found = self.verify()
        lvs = [item.text(0) for item in result_rows.items(found.lvs)]
        self.assertEqual(lvs, ["分離 (Y)", "M2 の W (回路図 3.4、実際 6)"])
        self.sized("M2 の W", ["W 実際 6", "W 回路図 3.4"], "nand-split-width")

    def test_a_wrong_length_beside_a_short(self):
        self.plain_nand()
        # A at the left of the input, down to the ground wire.
        self.change(lambda: self.shapes("M1").insert(
            pya.DPath([pya.DPoint(-10, 9), pya.DPoint(-10, -10), pya.DPoint(-2, -10)], 1.8, .9, .9)), ("M7", "l", 2.0))
        found = self.verify()
        lvs = [item.text(0) for item in result_rows.items(found.lvs)]
        self.assertEqual(lvs, ["短絡 (A, GND)", "M7 の L (回路図 1、実際 2)"])
        self.sized("M7 の L", ["L 実際 2", "L 回路図 1"], "nand-short-length")

    def test_a_right_size_with_a_wrong_net_names_the_terminal(self):
        self.plain_nand()
        wire, = self.wires_of((14, 0))
        def swap():
            # M2.D goes to VDD instead of Y.
            wire.delete()
            self.shapes("M1").insert(pya.DPath([pya.DPoint(14, 28), pya.DPoint(14, 9), pya.DPoint(20, 9)], 1.8, .9, .9))
            self.shapes("M1").insert(pya.DPath([pya.DPoint(14, 0), pya.DPoint(24, 0), pya.DPoint(24, 45),
                                                pya.DPoint(4, 45)], 1.8, .9, .9))
        self.change(swap)
        found = self.verify()
        lvs = [item.text(0) for item in result_rows.items(found.lvs)]
        self.assertEqual(lvs, ["M2.D の接続先 (回路図 Y、実際 VDD)"])

    def test_another_number_of_gates_says_both(self):
        self.plain_nand()
        self.change(lambda: None, ("M2", "n", 2))
        self.verify()
        self.click("M2 の ゲートの本数 (回路図 1、実際 2, W: 回路図 3.4、実際 6.8)")
        self.assertFalse([r for r in self.rows() if r.startswith(("認識されない", "余分な素子"))], self.rows())
        self.shot("nand-gates")

    def test_an_extra_device_has_its_row_beside_it(self):
        self.attach()
        box = self.active("M2", "AN")
        self.shapes("GC").insert(B(box.right - 1100, box.bottom - 1500, box.right - 100, box.top + 1500))
        self.verify()
        self.click("余分な素子 (NMOS)")
        self.assertEqual(self.values(self.one(result_marks.Relation)), ["余分な素子 (NMOS)"])
        self.shot("extra")

    def named_metal(self, figure):
        """Each name stands on the metal of its net or right beside it, and on no metal of another net."""
        canvas, view, dbu = dimension.canvas(self.ed.view), self.ed.view, self.ed.dbu
        scale, back = view.viewport_width() / canvas.width, view.viewport_trans().inverted()
        metal, window = pya.Region(), pya.Region(view.box().to_itype(dbu))
        for name in ("M1", "M2", "GC"):
            metal.insert(self.top.begin_shapes_rec(self.top.layout().layer(*editor.LAYERS[name])))
        labels = {p.text: p for p in figure.parts if isinstance(p, pya.QLabel)}
        for _, text, own in figure.names:
            if not (own & window & metal).is_empty():
                label = labels[text]
                left, bottom = label.x * scale, (canvas.height - label.y - label.height) * scale
                box = pya.DBox(left, bottom, left + label.width * scale, bottom + label.height * scale)
                place = pya.Region(box.transformed(back).to_itype(dbu))
                self.assertTrue((place & (metal - own)).is_empty(), f"{text} is on another net")
                reach = round(12 * scale / view.viewport_trans().mag / dbu)  # 12 pixels
                self.assertFalse((place.sized(reach) & own).is_empty(), f"{text} is away from its metal")

    def test_a_name_stays_off_the_metal_of_other_nets(self):
        """The wire of Y runs right beside the gate of B. The name B stood on it."""
        self.plain_nand()
        self.change(lambda: self.shapes("M1").insert(pya.DPath([pya.DPoint(-10, 9), pya.DPoint(5, 9)], 1.8, .9, .9)))
        self.verify()
        self.click("短絡 (A, B)")
        figure = self.one(result_marks.Relation)
        self.assertCountEqual(self.values(figure), ["A", "B"])
        self.named_metal(figure)
        self.shot("nand-short")
        # The names find a new place after every zoom.
        for box in ((-14, 2, 24, 16), (-40, -20, 60, 60), (2, 4, 16, 14), (6, -4, 22, 12), (-12, 5, 8, 13)):
            with self.subTest(box=box):
                self.ed.view.zoom_box(pya.DBox(*box))
                self.settle()
                self.named_metal(figure)

    def test_a_short_is_framed_until_another_row_escape_or_an_edit(self):
        self.shapes("M1").insert(B(-2000, 0, 2000, 500))
        found = self.verify()
        self.click("短絡 (GND, Y)")
        figure = self.one(result_marks.Relation)
        self.assertCountEqual(self.values(figure), ["GND", "Y"])
        self.named_metal(figure)
        self.assertTrue(figure.frames)
        for shape in figure.frames:
            self.sees(shape.bbox())
        self.shot("short")
        # The next row with the keyboard replaces the marks.
        self.click("M1 幅")
        self.assertTrue(figure._destroyed())
        self.one(dimension.Figure)
        self.key(found.drc.tree, qt.Key_Down)
        self.assertEqual(found.chosen, 2)
        self.one(dimension.Figure)
        self.click("短絡 (GND, Y)")
        self.one(result_marks.Relation)
        # Esc in the list and on the canvas. The same row can be shown again.
        for widget in (found.lvs.tree, dimension.canvas(self.ed.view)):
            self.key(widget, qt.Key_Escape)
            self.assertFalse(self.dock.focus or self.dimmed())
            self.assertTrue(found.dialog.isVisible())
            self.click("短絡 (GND, Y)")
            self.assertTrue(self.dock.focus and self.dimmed())
        # The explanation is still there, on request only.
        self.assertFalse(found.about.isVisible())
        found.more.click()
        self.assertTrue(found.about.isVisible() and found.summary.isVisible())
        self.assertIn("別々の配線", found.about.toPlainText())
        self.assertIn("一致していません", found.summary.text)
        self.shot("details")
        self.ed.view.transaction("edit")
        self.shapes("M1").insert(B(60000, 0, 63000, 3000))
        self.ed.view.commit()
        self.assertFalse(self.dock.focus or self.dimmed(), "An edit ends the marks at once")
        found.more.click()

    def test_each_place_has_a_row_and_a_long_kind_folds(self):
        for k in range(5):
            self.shapes("M1").insert(B(60000 + 20000 * k, 0, 61200 + 20000 * k, 12000))
        # The deck checks this gap under two rules.
        self.shapes("M1").insert(B(60000, 40000, 63000, 52000))
        self.shapes("M1").insert(B(64100, 40000, 67100, 52000))
        found = self.verify()
        head, row = "M1 幅 5", "M1 幅 (最小 1.8、実際 1.2)"
        self.assertEqual([r for r in self.rows() if "幅" in r], [head] + [row] * 5)
        self.assertEqual(sum("M1 間隔" in r for r in self.rows()), 1)
        # A click folds the kind and shows nothing. The arrow keys do the same.
        above = self.click(head)
        self.assertFalse(above.isExpanded() or self.dock.focus)
        self.click(head)
        self.assertTrue(above.isExpanded())
        self.click(row)
        self.assertTrue(self.dock.focus)
        tree = found.drc.tree
        self.key(tree, qt.Key_Left)
        self.assertEqual(self.current(), [head])
        self.assertFalse(self.dock.focus)
        self.key(tree, qt.Key_Left)
        self.assertFalse(above.isExpanded())
        self.key(tree, qt.Key_Right)
        self.assertTrue(above.isExpanded())
        self.key(tree, qt.Key_Down)
        self.assertEqual(self.current(), [row])
        self.one(dimension.Figure)
        # The official numbers stay in the details.
        self.click("M1 間隔")
        found.more.click()
        self.addCleanup(setattr, found.more, "checked", False)
        self.assertIn("公式はこの場所を 2 件に数えています (M1.S", found.about.toPlainText())
        self.assertIn(f"公式 DRC の件数は {self.dock.report['drc_count']}、この一覧では 6 行", found.summary.text)

    def official(self):
        """Read the report and the deck here, without the code under test."""
        db = pya.ReportDatabase("check")
        db.load(self.dock.report["drc_report"])
        names = [db.category_by_id(item.category_id()).name() for item in db.each_item()]
        lines = [line for path in self.dock.report["input_sha256"] if path.endswith(".drc")
                 for line in Path(path).read_text().splitlines() if not line.lstrip().startswith("#")]
        return names, {name: next(line.split(".output(")[0].strip() for line in lines
                                  if f".output('{name}'" in line or f'.output("{name}"' in line) for name in set(names)}

    def test_both_tables_show_the_official_text_and_the_formula_of_the_deck(self):
        self.drawn_rules()
        self.cut(self.points["port.GND"])
        found = self.verify()
        self.assertTrue(found.lvs.tree.isVisible() and found.drc.tree.isVisible())
        self.assertIn("✕ LVS 2", found.lvs.head.text)
        # The dock tells the official number. Both have to be recognizable as the same result.
        official = self.dock.report["drc_count"]
        self.assertGreater(official, 3)
        self.assertIn(f"✕ DRC 3（公式 {official}）", found.drc.head.text)
        self.assertIn(f"DRC {official} ", self.dock.results.text)
        self.assertIn("同じ場所を別の規則でも数え", found.drc.head.toolTip)
        names, formulas = self.official()
        shown = Counter()
        for item in result_rows.items(found.drc):
            cells = [item.toolTip(k) for k in range(5)]
            _, rules, texts, formula, place = cells
            behind = [n for n in formulas if n.partition(":")[0] in rules.split(" / ")]
            self.assertEqual({n.partition(":")[2].strip() for n in behind}, set(texts.split(" / ")))
            self.assertEqual({formulas[n] for n in behind}, set(formula.split(" / ")))
            self.assertRegex(place, r"^-?[\d.]+, -?[\d.]+$")
            self.assertEqual([" ".join(text.split()) for text in cells], result_rows.cells(item))
            shown.update(behind)
        self.assertEqual(set(shown), set(names), "Every official rule has to be readable in the list")
        # Nothing is lost: each official marker is behind one row.
        self.assertEqual(sum(len(p.places[0].items) for p in found.entries if p.places), self.dock.report["drc_count"])
        self.assertEqual(len(names), self.dock.report["drc_count"])
        width = next(result_rows.cells(i) for i in result_rows.items(found.drc) if i.text(0).startswith("M1 幅"))
        self.assertEqual((width[1], width[4]), ("M1.W1", "80.6, 6"))
        gap = next(result_rows.cells(i) for i in result_rows.items(found.drc) if i.text(0).startswith("M1 間隔"))
        self.assertEqual(set(gap[1].split(" / ")), {n.partition(":")[0] for n in names if "1.4" in n}, gap)
        # The list says that it is a pin, the layout shows only the name.
        self.assertTrue(any("ピン GND" in i.text(1) for i in result_rows.items(found.lvs)))
        self.assertFalse(any("端子" in text for i in result_rows.items(found.lvs) for text in result_rows.cells(i)))
        # One selection for both tables.
        self.click("分離 (GND)")
        self.one(result_marks.Relation)
        self.click("M1 幅")
        self.one(dimension.Figure)
        self.shot("both")
        # A click on a header sorts, and a row still shows its own place.
        tree = found.drc.tree
        tree.sortByColumn(1, qt.DescendingOrder)
        order = [i.text(1) for i in result_rows.items(found.drc)]
        self.assertEqual(order, sorted(order, reverse=True))
        self.click("V1 の M1 包囲")
        self.sees(B(102400, 1200, 103000, 2200))

    def test_a_clean_check_leaves_its_place_to_the_other_one(self):
        self.shapes("M1").insert(B(80000, 0, 81200, 12000))
        found = self.verify()
        self.assertIn("✓ LVS", found.lvs.head.text)
        self.assertFalse(found.lvs.tree.isVisible())
        self.assertLess(found.lvs.panel.width, 150)
        self.assertGreater(found.drc.tree.width, 1000)
        self.shot("drc-only")

    def test_nothing_to_repair_shows_two_passes(self):
        found = self.verify(clean=True)
        self.assertIn("✓ LVS", found.lvs.head.text)
        self.assertIn("✓ DRC", found.drc.head.text)
        self.assertFalse(found.lvs.tree.isVisible() or found.drc.tree.isVisible())
        self.shot("clean")

    def test_a_deck_that_did_not_run_gives_no_formula(self):
        self.shapes("M1").insert(B(80000, 0, 81200, 12000))
        self.verify()
        db = pya.ReportDatabase("check")
        db.load(self.dock.report["drc_report"])
        self.assertTrue(deck_rules.expressions(db, self.dock.report["input_sha256"]))
        self.assertEqual(deck_rules.expressions(db, {}), {})

    def test_rows_in_english(self):
        wording.language = "en"
        text = reports.schematic.process.wording.brief
        self.assertEqual(text("M1.S1", "M1 Smin < 1.4"), ("M1 clearance", ("≥", 1.4, "space", "<")))
        self.assertEqual(text("X", "V1-M1 Emin < 1.0"), ("M1 enclosure of V1", ("≥", 1.0, "enclosure", "<")))
        self.assertEqual(explain.unknown("", "").brief, "cause unknown")


class RulePlaces(unittest.TestCase):
    def test_index_preserves_first_match_and_every_marker(self):
        """Against the report-order scan, including duplicate, nested and changing measured boxes."""
        rng = random.Random(91)

        def place(i):
            x, y = (rng.randrange(12) * 3 for _ in "xy")
            box = B(x, y, x + rng.randrange(10), y + rng.randrange(10))
            return reports.Finding(str(i), "", "top", box, measure=None if i % 2 else .7, items=frozenset([i]))

        for _ in range(30):
            before = [place(i) for i in range(40)]
            more = [place(i) for i in range(40, 130)]
            expected = before.copy()
            for new in more:
                if any(p.box.enlarged(1).touches(new.box) for p in before):
                    for i, old in enumerate(expected):
                        if explain._same_place(old.box, new.box):
                            first, other = (new, old) if old.measure is None else (old, new)
                            expected[i] = first._replace(items=old.items | new.items,
                                                         also=(*first.also, other._replace(also=()), *other.also))
                            break
                    else:
                        expected.append(new)
                else:
                    expected.append(new)
            explain._combine(before, more)
            self.assertEqual(before, expected)

    def test_repeated_gaps_only_compare_nearby_markers(self):
        def gaps(code, start):
            return [reports.Finding(code, "", "top", B(x * 20, 0, x * 20 + 4, 9), items=frozenset([start + x]))
                    for x in range(1000)]

        known = gaps("M1.S1", 0)
        with patch.object(explain, "_same_place", wraps=explain._same_place) as compare:
            explain._combine(known, gaps("ER0045", 1000)[::-1])
        self.assertEqual(compare.call_count, 1000)
        self.assertEqual([p.items for p in known], [{i, 1000 + i} for i in range(1000)])
        self.assertTrue(all(len(p.also) == 1 for p in known))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Result marks failed")
