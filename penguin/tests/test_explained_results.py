# SPDX-License-Identifier: GPL-3.0-or-later
"""Inject one known mistake at a time and check the explanation of the official result.

Every verdict comes from the unmodified TR-1um decks on a synthetic layout. The
explanation must name the mistake, point at it and not invent further problems.
"""
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

import pya
from penguin import editor, explain, reports, schematic, ui, verify, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
from inverter_fixture import route_inverter
import result_rows

B, P = pya.Box, pya.Point
JAPANESE = re.compile("[぀-ヿ一-鿿]")


class Layout:
    """A routed circuit and the shortest ways to damage it."""
    def __init__(self, project):
        self.project, self.layout = project, pya.Layout()
        self.top = self.layout.create_cell(project["cell"])
        schematic.apply(self.top, project)

    def route(self):
        channels.prepare(self.top, self.project)
        channels.apply(self.top, self.project, channels.plan(editor.snapshot(self.top, self.project)))
        return self

    def layer(self, name, cell=None):
        return (cell or self.top).shapes(self.layout.layer(*editor.LAYERS[name]))

    @property
    def points(self):
        return {label: p for _, _, p, label, _ in schematic.anchors(self.top, self.project)}

    def device(self, name, cell=None):
        return next(i for i in (cell or self.top).each_inst() if schematic.instance_name(i) == name)

    def wires(self, point):
        """Hand-drawn M1 that ends on this point."""
        return [s for s in self.layer("M1").each() if s.is_path()
                and any((q - point).length() < 100 for q in s.path.each_point())]

    def texts(self, name):
        shapes = self.top.shapes(self.layout.find_layer(*schematic._PIN))
        return [s for s in shapes.each() if s.is_text() and s.text_string == name]

    def write(self, name, point):
        self.top.shapes(self.layout.layer(*schematic._PIN)).insert(pya.Text(name, pya.Trans(point.x, point.y)))


def _bridge(d):
    d.layer("M1").insert(B(-2000, 0, 2000, 500))


def _two_bridges(d):
    _bridge(d)
    d.layer("M1").insert(B(-2000, -1500, 2000, -900))


def _tie(d):
    d.layer("AP").insert(B(20000, -20000, 24000, -16000))
    d.layer("CO").insert(B(21500, -18500, 22500, -17500))
    d.layer("M1").insert(pya.Path([P(22000, -18500), P(22000, 0), d.points["M2.D"]], 2600))


def _cut(d):
    for wire in d.wires(d.points["M7.G"]):
        wire.delete()
    p = d.points["M2.G"]
    d.layer("M1").insert(pya.Path([p, P(p.x, 20000)], 1800))


def _swap(d):
    drain, source, output = (d.points[k] for k in ("M2.D", "M2.S", "port.Y"))
    ground = d.points["port.GND"]
    for wire in (*d.wires(drain), *d.wires(ground)):
        wire.delete()
    top = d.points["M7.D"]
    d.layer("M1").insert(pya.Path([output, P(top.x, output.y), top], 1800))
    d.layer("M1").insert(pya.Path([ground, P(ground.x, -9000), P(drain.x, -9000), drain], 1800))
    d.layer("M2").insert(pya.Path([top, P(top.x, 8000), P(source.x, 8000), source], 3000))
    for p in (top, source):
        d.layer("V1").insert(B(p, p).enlarged(700))
        d.layer("M1").insert(B(p, p).enlarged(1700))
        d.layer("M2").insert(B(p, p).enlarged(1700))


def _source(d):
    """Both ends of M2 on Y."""
    for wire in d.wires(d.points["port.GND"]):
        wire.delete()
    _bridge(d)


def _gate(d):
    box = d.device("M2").bbox(d.layout.layer(*editor.LAYERS["AN"]))
    d.layer("GC").insert(B(box.right - 1100, box.bottom - 1500, box.right - 100, box.top + 1500))


def _wide(d, name="M2", layer="AN"):
    box = d.device(name).bbox(d.layout.layer(*editor.LAYERS[layer]))
    d.layer(layer).insert(B(box.left, box.top - 100, box.right, box.top + 1000))


def _several(d):
    _bridge(d)
    _wide(d, "M7", "AP")
    for text in d.texts("A"):
        text.delete()


def _unwired(d):
    for wire in [s for s in d.layer("M1").each() if s.is_path()]:
        wire.delete()


def _unrecognized(d):
    # Cover the channel of M2 so that its diffusion disappears from there.
    inst = d.device("M2")
    cell = d.layout.cell(inst.cell_index)
    cell.flatten(-1, True)
    shapes = cell.shapes(d.layout.layer(*editor.LAYERS["AN"]))
    shapes.clear()
    shapes.insert(B(-3300, -1700, -500, 1700))
    shapes.insert(B(500, -1700, 3300, 1700))


def _delete(name):
    return lambda d: d.device(name).delete()


def _relabel(d):
    text, = d.texts("Y")
    text.text_string = "Z"


def _names(own, extra):
    """The label of the port Y, and a further text on its wire."""
    def change(d):
        text, = d.texts("Y")
        text.text_string = own
        d.write(extra, d.points["M7.D"])
    return change


def _one_spelling(d):
    _names("y", "y")(d)
    _wide(d)


# case -> (damage, expected (kind, words in the title, terminal or instance or net))
INVERTER = {
    "clean": (lambda d: None, []),
    "short": (_bridge, [("short", ("GND", "Y"), "")]),
    "two_bridges": (_two_bridges, [("short", ("GND", "Y"), "")]),
    "substrate": (_tie, [("short", ("GND", "Y"), "")]),
    "cut": (_cut, [("open", ("M7", "A"), "M7.G")]),
    # Source and drain may trade places (#420). Only the tap of M2 has lost its wire.
    "swap": (_swap, [("open", ("M2", "GND"), "M2.BG")]),
    "source": (_source, [("miswired", ("M2", "GND", "Y"), "M2.S"), ("open", ("GND",), "port.GND")]),
    "missing": (_delete("M7"), [("missing", ("M7",), "M7")]),
    "extra": (_gate, [("extra", ("NMOS", "1 × 3.4 µm"), "")]),
    "width": (_wide, [("size", ("M2", "4.4", "3.4"), "M2")]),
    "unrecognized": (_unrecognized, [("broken", ("M2",), "M2")]),
    "no_label": (lambda d: [t.delete() for t in d.texts("Y")], [("port", ("Y",), "port.Y")]),
    "other_label": (_relabel, [("port", ("Y",), "port.Y")]),
    "second_name": (lambda d: d.write("A", d.points["M7.D"]), [("label", ("Y", "A"), "")]),
    "upper_and_lower": (_names("Y", "y"), [("label", ("Y", "「y」"), "")]),
    "lower_and_upper": (_names("y", "Y"), [("label", ("y", "「Y」"), "")]),
    "one_spelling": (_one_spelling, [("size", ("M2", "4.4", "3.4"), "M2")]),
    "several": (_several, [("port", ("A",), "port.A"), ("short", ("GND", "Y"), ""),
                           ("size", ("M7", "11.2", "10.2"), "M7")]),
    "unwired": (_unwired, [("open", (net,), net) for net in ("VDD", "Y", "A", "GND")]),
}


def _shared_bridge(d):
    child = d.layout.cell("INV_X1")
    points = {label: p for _, _, p, label, _ in
              schematic.anchors(child, schematic.child_project(d.project, child.name))}
    d.layer("M1", child).insert(B(points["M2.D"], points["M2.S"] + pya.Vector(0, 500)))


def _finger(d):
    """Lengthen one of the two fingers of M1 in the current mirror."""
    inst = d.device("M1")
    d.layer("GC").insert(inst.cplx_trans * B(-2500, -3000, -1300, 3000))


def analyse(d, report):
    # A live editor keeps its previous state when a refresh fails.
    base = SimpleNamespace(anchors=[], tech=schematic.TECH, probe=lambda *_: frozenset())
    try:
        base = editor.snapshot(d.top, d.project)
    except ValueError:
        pass
    ed = SimpleNamespace(top=d.top, project=d.project, dbu=d.layout.dbu, base=base)
    official = list(reports.findings(ed, report))
    return official, *reports.problems(ed, report, official)


def verify_all(layouts, root):
    """Run the official decks on every layout and return their reports."""
    done, pending, running = {}, dict(layouts), {}
    try:
        while pending or running:
            # The decks are independent processes. Leave cores to others.
            while pending and len(running) < 6:
                name = next(iter(pending))
                d = pending.pop(name)
                running[name] = verify.Job(d.top, d.project, root / name)
            for name, job in list(running.items()):
                if job.poll():
                    done[name] = running.pop(name).result
            time.sleep(.02)
    finally:
        for job in running.values():
            job.cancel()
    return done


class ExplainedResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="penguin-explained-", dir=os.environ.get("PENGUIN_RESULTS"))
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        paths = examples.make(cls.root)
        projects = {name: schematic.read(paths[name]) for name in ("inv", "hierarchy", "mirror", "passive", "nand")}
        cls.layouts = {}

        def add(name, d, damage):
            damage(d)
            cls.layouts[name] = d
        for name, (damage, _) in INVERTER.items():
            d = Layout(projects["inv"])
            route_inverter(d.top, d.project)
            add(name, d, damage)
        add("shared", Layout(projects["hierarchy"]).route(), _shared_bridge)
        for name in ("mirror", "passive", "nand"):
            add(name + "_unwired", Layout(projects[name]), lambda d: None)
        add("mirror_finger", Layout(projects["mirror"]).route(), _finger)
        cls.reports = verify_all(cls.layouts, cls.root)

    def setUp(self):
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)

    def explained(self, name):
        return analyse(self.layouts[name], self.reports[name])

    def test_each_mistake_is_named_once_at_its_place(self):
        for name, (_, expected) in INVERTER.items():
            with self.subTest(name):
                report = self.reports[name]
                self.assertEqual(report["lvs_match"], not expected)
                _, found, _ = self.explained(name)
                self.assertEqual([p.kind for p in found], [kind for kind, *_ in expected],
                                 [p.title for p in found])
                for problem, (_, words, target) in zip(found, expected):
                    for word in words:
                        self.assertIn(word, problem.title)
                    if target:
                        self.assertIn(target, (problem.terminal, problem.instance, problem.net))
                    self.assertTrue(problem.body and problem.repair)
                    self.assertEqual(problem.box.empty(), problem.kind == "missing", problem)
                    self.assertEqual(bool(problem.marks), problem.kind != "missing")

    def test_a_short_marks_only_the_shape_that_joins_the_nets(self):
        for name, shapes in (("short", [B(-2000, 0, 2000, 500)]),
                             ("two_bridges", [B(-2000, 0, 2000, 500), B(-2000, -1500, 2000, -900)])):
            with self.subTest(name):
                _, (problem,), _ = self.explained(name)
                red = [m.shape for m in problem.marks if m.color == explain.RED]
                self.assertCountEqual([str(s) for s in red], [str(pya.Polygon(b)) for b in shapes])
                # Both nets are drawn without the shape that joins them.
                sides = {c: pya.Region([m.shape for m in problem.marks if m.color == c])
                         for c in explain.SIDES[:2]}
                points = self.layouts[name].points
                for color, inside, outside in ((explain.GOLD, "M2.S", "M2.D"), (explain.BLUE, "M2.D", "M2.S")):
                    at = {k: pya.Region(B(points[k], points[k]).enlarged(10)) for k in (inside, outside)}
                    self.assertFalse(sides[color].interacting(at[inside]).is_empty())
                    self.assertTrue(sides[color].interacting(at[outside]).is_empty())

    def test_a_gap_is_drawn_between_the_two_pieces(self):
        _, (problem,), _ = self.explained("cut")
        gap, = [m.shape for m in problem.marks if m.color == explain.RED]
        gate = self.layouts["cut"].points["M7.G"]
        self.assertLess(min((p - gate).length() for p in (gap.p1, gap.p2)), 2000)
        self.assertIn("M2 のゲート", " ".join(problem.body))

    def test_an_extra_transistor_is_marked_at_its_channel(self):
        _, (problem,), _ = self.explained("extra")
        self.assertEqual(problem.box, B(2200, -1700, 3200, 1700))

    def test_one_mistake_in_a_shared_block_is_one_problem(self):
        official, found, _ = self.explained("shared")
        self.assertGreater(len([f for f in official if f.code.startswith("LVS")]), 2)
        self.assertEqual([p.kind for p in found], ["short"])
        self.assertIn("2 か所", found[0].body[-1])

    def test_unfinished_wiring_is_not_reported_as_broken_devices(self):
        for name in ("mirror_unwired", "passive_unwired", "nand_unwired"):
            with self.subTest(name):
                d = self.layouts[name]
                _, found, _ = self.explained(name)
                self.assertEqual({p.kind for p in found}, {"open"}, [p.title for p in found])
                wired = {n for n in schematic.nets(d.project)}
                self.assertLessEqual({p.net for p in found}, wired)

    def test_changed_finger_of_a_split_transistor(self):
        _, found, _ = self.explained("mirror_finger")
        self.assertEqual({p.kind for p in found}, {"size"}, [p.title for p in found])
        self.assertEqual({p.instance for p in found}, {"M1"})
        self.assertIn("L", found[0].title)
        # The arrow is at the finger that differs, not at the first one.
        size, = found[0].sizes
        self.assertEqual((size.now, size.wanted, len(size.goals)), ("L 実際 1.2", "L 回路図 1", 1))
        self.assertEqual(size.second.p1.x - size.first.p1.x, 1200)
        self.assertEqual(size.second.p2.x - size.first.p2.x, 1200)

    def test_official_rules_are_grouped_with_measured_places(self):
        report = self.reports["short"]
        official, _, rules = self.explained("short")
        width = next(p for p in rules if p.key[1] == "M1.W1")
        self.assertIn("1層目の金属", width.title)
        self.assertEqual(sum(len(p.places) for p in rules), report["drc_count"])
        self.assertEqual(width.limit[:2], ("≥", 1.8))
        self.assertTrue(all(0 < p.measure < 1.8 and not p.box.empty() for p in width.places))

    def test_every_official_category_has_an_explanation_in_both_languages(self):
        words = schematic.process.wording
        deck = verify.deck_sources([Path(os.environ["PDK_ROOT"]) / schematic.TECH.name / schematic.TECH.drc_deck])
        names = {name for path in deck for line in path.read_text().splitlines()
                 if not line.lstrip().startswith("#")
                 for name in re.findall(r"""\.output\(\s*['"]([^'"]+)['"]""", line)}
        self.assertGreater(len(names), 200)
        plain = []
        for name in sorted(names):
            code, _, text = name.partition(":")
            for language in ("ja", "en"):
                wording.language = language
                title, body, repair, limit = words.drc(code, text.strip())
                self.assertTrue(title and body and repair, name)
                self.assertEqual(bool(JAPANESE.search(body + repair)), language == "ja", name)
                self.assertNotIn("None", title + body + repair, name)
            if title == (text.strip() or code):
                plain.append(name)
            limited = re.search(r"[WSNEFL]min <=?\s*([\d.]+)", text)
            if limited:
                self.assertIn(limited[1].removesuffix(".0"), body, name)
                self.assertEqual(limit, None if code in words.PROJECTED else float(limited[1]), name)
        # Rare categories keep the official text as their title.
        self.assertLess(len(plain), len(names) / 5, plain)

    def test_rule_explanations_follow_the_operations_of_the_deck(self):
        words = schematic.process.wording
        deck = verify.deck_sources([Path(os.environ["PDK_ROOT"]) / schematic.TECH.name / schematic.TECH.drc_deck])
        lines = [line for path in deck for line in path.read_text().splitlines()
                 if ".output(" in line and not line.lstrip().startswith("#")]

        def codes(pattern):
            return {m[1] for line in lines if re.search(pattern, line)
                    for m in [re.search(r"""\.output\(\s*['"]([^:'"]+):""", line)] if m}
        # The marked edges of these rules do not show the measured length.
        self.assertEqual(codes(r"projecting [<>]"), words.PROJECTED)
        # Only the boundary matters. Either side of it is fine.
        self.assertEqual(codes(r"\.overlapping\(.*\.not_inside\("), words.STRADDLE)
        title, body, _, _ = words.drc("WN.AN", "WN overlap AN")
        self.assertIn("またいで", title)
        self.assertIn("全体が外", body)
        for text in ("M1C over ANC Sfix < 10.0", "M1C over ANC Sfix > 10.0"):
            self.assertIn("10 µm ちょうど", words.drc("M1.SC", text)[1])
        for line in lines:
            if "off-center/missing" in line:
                code, _, text = re.search(r"""\.output\(\s*['"]([^'"]+)""", line)[1].partition(":")
                self.assertIn("足りない", words.drc(code, text)[1], code)

    def test_english_has_no_japanese(self):
        wording.language = "en"
        for name in self.layouts:
            _, found, rules = self.explained(name)
            for p in (*found, *rules):
                text = " ".join((p.title, *p.body, p.repair, *(t for _, t in p.legend)))
                self.assertIsNone(JAPANESE.search(text), text)

    def test_unexplained_mismatch_shows_the_official_result(self):
        d = self.layouts["clean"]
        report = dict(self.reports["short"])
        # The layout has been repaired, only the old official result remains.
        _, found, _ = analyse(d, report)
        self.assertEqual([p.kind for p in found], ["unknown"])
        first = next(f for f in reports.findings(SimpleNamespace(
            top=d.top, project=d.project, dbu=d.layout.dbu, base=editor.snapshot(d.top, d.project)), report)
            if f.code.startswith("LVS"))
        self.assertIn(first.detail, found[0].body[-1])


class ResultWindow(unittest.TestCase):
    def setUp(self):
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)
        folder = tempfile.TemporaryDirectory(prefix="penguin-window-", dir=os.environ.get("PENGUIN_RESULTS"))
        self.addCleanup(folder.cleanup)
        self.dock = dock = ui.panel
        dock.window.show()
        self.folder = folder.name
        project = schematic.read(examples.make(folder.name)["inv"])
        cv = dock.window.create_layout(project["pdk"], 1)
        self.top = cv.layout().create_cell(project["cell"])
        cv.cell = self.top
        schematic.apply(self.top, project)
        route_inverter(self.top, project)
        self.metal = self.top.shapes(cv.layout().layer(*schematic._M1))

    def verify(self, *, user):
        dock = self.dock
        dock.run_verify(self.folder)
        dock.job.present = user  # Set by the buttons that start a run.
        end = time.monotonic() + 60
        while dock.job and time.monotonic() < end:
            pya.QApplication.processEvents()
            time.sleep(.02)
        self.assertTrue(dock.report, dock.status.text)
        return dock.report

    def attach(self):
        project = schematic.read(Path(self.folder) / "INV_X1.sch")
        self.ed = self.dock.add_editor(self.dock.window.current_view(), self.top, project)
        self.ed.bridge = schematic.Bridge(project)
        pya.QApplication.processEvents()

    def test_a_failed_run_opens_and_each_problem_can_be_followed(self):
        dock = self.dock
        self.metal.insert(B(-2000, 0, 2000, 500))
        self.attach()
        before = self.ed.view.box()
        self.verify(user=True)
        window = dock.findings
        self.assertTrue(window.dialog.isVisible())
        self.assertIn("一致していません", window.summary.text)
        self.assertIn("✕ LVS 1", result_rows.verdict(window))
        # Opening on its own must not move the view under the pointer.
        self.assertFalse(dock.focus)
        self.assertAlmostEqual(self.ed.view.box().center().y, before.center().y, delta=1)
        window.more.click()
        self.addCleanup(setattr, window.more, "checked", False)
        result_rows.select(window, 0)
        self.assertIn("GND と Y", window.about.toPlainText())
        self.assertGreaterEqual(len(dock.focus), 3)
        self.assertTrue(self.ed.view.box().contains(pya.DPoint(0, .25)))
        self.assertEqual((self.ed.bridge._dir / "to-xschem").read_text(), "N")
        # Each place of a design rule is a row of its own.
        rows = [i for i, p in enumerate(window.entries) if p and p.key[1:2] == ("M1.W1",)]
        self.assertEqual(len(rows), 3)
        boxes = set()
        for row in rows:
            result_rows.select(window, row)
            boxes.add(str(window.entries[row].places[0].box))
            self.assertIn("M1 幅 (最小 1.8", window.about.toPlainText())
        self.assertEqual(len(boxes), 3)
        # The official list replaces the explanation, both stay reachable.
        window.official.click()
        self.assertTrue(window.items.isVisible() and not window.about.isVisible())
        self.assertEqual(len(window.rows), len(window.results))
        window.official.click()
        self.assertTrue(window.about.isVisible())
        self.ed.view.transaction("repair")
        for shape in list(self.metal.each()):
            if shape.is_box() and shape.box == B(-2000, 0, 2000, 500):
                shape.delete()
        self.ed.view.commit()
        pya.QApplication.processEvents()
        dock.tick()
        self.assertFalse(window.dialog.isVisible())
        self.assertFalse(window.entries or window.about.toPlainText() or dock.focus)
        self.assertTrue(self.verify(user=True)["lvs_match"])
        self.assertFalse(window.dialog.isVisible(), "A clean result has nothing to explain")
        dock.buttons["Findings"].click()
        self.assertIn("一致しています", window.summary.text)
        self.assertIn("✓ LVS", result_rows.verdict(window))

    def damage(self, change):
        self.ed.view.transaction("damage")
        change()
        self.ed.view.commit()
        pya.QApplication.processEvents()
        self.dock.call(self.dock.tick)

    def restart(self):
        """The way of the Restart button, which refuses instead of raising."""
        dock = self.dock
        dock.verify_folders[self.ed] = Path(self.folder)
        dock.call(dock.restart_verify)
        self.assertTrue(dock.job, dock.status.text)
        end = time.monotonic() + 60
        while dock.job and time.monotonic() < end:
            dock.call(dock.tick)
            pya.QApplication.processEvents()
            time.sleep(.02)
        self.assertTrue(dock.report, dock.status.text)
        return [p for p in dock.findings.entries if p and p.kind != "rule"]

    def test_a_damaged_layout_can_be_verified_and_explained(self):
        def device(name):
            return next(i for i in self.top.each_inst() if schematic.instance_name(i) == name)

        def copy():
            inst = self.top.insert(pya.CellInstArray(device("M2").cell_index, pya.Trans(60000, 0)))
            inst.set_property(schematic._ID, "pg1:M2:0")
            self.metal.insert(B(-2000, 0, 2000, 500))

        self.attach()
        self.ed.set_protection(False)
        window = None
        for change, kinds in ((copy, ["extra", "short"]), (lambda: device("M7").delete(), ["missing"])):
            with self.subTest(kinds):
                self.damage(change)
                found = self.restart()
                window = self.dock.findings
                self.assertTrue(window.dialog.isVisible(), self.dock.status.text)
                self.assertEqual(sorted(p.kind for p in found), kinds, [p.title for p in found])
                # The wires and the devices that are left do not count as unconnected.
                self.assertNotRegex(self.dock.results.text, "nconnected|未接続")
                self.assertIn(f"直すところが {len(kinds)} つ", window.summary.text)
                result_rows.select(window, 0)
                self.assertTrue(window.dialog.isVisible(), self.dock.status.text)
                self.dock.window.cm_undo()
                pya.QApplication.processEvents()
        # Both repairs undone, the same path reports a match.
        self.dock.call(self.dock.tick)
        self.assertFalse(self.restart_clean())

    def restart_clean(self):
        dock = self.dock
        dock.call(dock.restart_verify)
        while dock.job:
            dock.call(dock.tick)
            pya.QApplication.processEvents()
            time.sleep(.02)
        self.assertTrue(dock.report and dock.report["lvs_match"], dock.status.text)
        return dock.findings.dialog.isVisible()

    def test_a_match_is_not_published_for_a_damaged_device(self):
        self.attach()
        self.ed.set_protection(False)
        original = self.ed.fresh
        asked = []

        def fresh(*, allow_repair=False):
            asked.append(allow_repair)
            if not allow_repair:
                raise ValueError("M2: damaged")
            original(allow_repair=True)
        self.ed.fresh = fresh
        self.dock.verify_folders[self.ed] = Path(self.folder)
        self.dock.call(self.dock.restart_verify)
        self.assertTrue(self.dock.job, self.dock.status.text)
        end = time.monotonic() + 60
        while self.dock.job and time.monotonic() < end:
            self.dock.call(self.dock.tick)
            pya.QApplication.processEvents()
            time.sleep(.02)
        self.assertIn(False, asked)
        self.assertFalse(self.dock.report)

    def test_a_failure_while_explaining_keeps_the_official_list(self):
        self.metal.insert(B(-2000, 0, 2000, 500))
        self.attach()
        self.verify(user=False)
        self.assertFalse(hasattr(self.dock, "findings") and self.dock.findings.dialog.isVisible())
        original = explain.connections
        self.addCleanup(setattr, explain, "connections", original)
        printed = reports.traceback.print_exc
        self.addCleanup(setattr, reports.traceback, "print_exc", printed)
        seen = []
        reports.traceback.print_exc = lambda: seen.append(sys.exc_info()[1])
        explain.connections = lambda *_: {}["damaged"]
        self.dock.buttons["Findings"].click()
        self.assertIsInstance(seen[0], KeyError)
        window = self.dock.findings
        self.assertTrue(window.dialog.isVisible())
        self.assertTrue(window.rows)
        self.assertIn("特定できていない", window.entries[0].title)
        # The verdict comes from the official counts, whatever fails in here.
        count = self.dock.report["drc_count"]
        self.assertGreater(count, 0)
        for text in ("一致していません", f"違反が {count} か所"):
            self.assertIn(text, window.summary.text)
        rules = explain.rules
        self.addCleanup(setattr, explain, "rules", rules)
        explain.rules = lambda *_: {}["damaged"]
        self.dock.buttons["Findings"].click()
        self.assertIn(f"違反が {count} か所", window.summary.text)
        self.assertTrue(any(p and p.kind == "rule" for p in window.entries))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Explained results failed")
