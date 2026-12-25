# SPDX-License-Identifier: GPL-3.0-or-later
"""Mistakes that look like others in the official netlist, or like each other.

The official deck merges parallel and series devices, and one wrong net changes
what it merges. Equal shapes in different places can also be separate mistakes.
Each layout is synthetic and each verdict comes from the unmodified decks.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, explain, explain_nets, schematic, trace, ui, verify, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples
sys.path.insert(0, str(Path(__file__).resolve().parent))
import static_link
from inverter_fixture import route_inverter
from static_mos_fixture import hand_mos
from test_explained_results import JAPANESE, B, P, Layout, analyse, verify_all


class Sheet(examples._Sheet):
    def mos(self, x, name, drain, gate, source, body, *, kind="NMOS", w="3.4u", m=1):
        symbol, up = ("MN", -30) if kind == "NMOS" else ("MP", 30)
        self.lines.append(f"C {{{symbol}.sym}} {x} 0 0 0 {{name={name} model={kind} w={w} l=1u nf=1 m={m} "
                          "spiceprefix=X}\n")
        self._terminal(x, 0, gate)
        self._terminal(x + 40, up, drain)
        self._terminal(x + 40, -up, source)
        self._terminal(x + 40, 0, body)


def _pins(*names):
    return dict.fromkeys(names, "iopin")


def _series(s):
    s.part("RS", 0, "R1", "model=F_RS w=4u l=20u", "IN", "MID")
    s.part("RS", 240, "R2", "model=F_RS w=4u l=20u", "MID", "OUT")


def _parallel(s):
    for i in (1, 2):
        s.part("RS", 240 * i, f"R{i}", "model=F_RS w=4u l=20u", "IN", "OUT")


def _parallel_mos(s):
    for i in (1, 2):
        s.mos(260 * i, f"M{i}", "D", "G", "GND", "GND")


def _separate(count, kind="NMOS", bodies=None):
    def build(s):
        for i in range(1, count + 1):
            s.mos(400 * i, f"M{i}", f"D{i}", f"G{i}", f"S{i}", bodies[i - 1] if bodies else "GND", kind=kind)
    return build


def _multiplied(s):
    s.mos(0, "M1", "D", "G", "S", "GND", m=2)


CIRCUITS = {
    "series": (_pins("IN", "OUT"), _series),
    "parallel": (_pins("IN", "OUT"), _parallel),
    "parallel_mos": (_pins("D", "G", "GND"), _parallel_mos),
    "four": (_pins("GND", *(f"{p}{i}" for i in range(1, 5) for p in "DGS")), _separate(4)),
    "pair": (_pins("GND", *(f"{p}{i}" for i in (1, 2) for p in "DGS")), _separate(2)),
    "wells": (_pins("VA", "VB", *(f"{p}{i}" for i in (1, 2) for p in "DGS")), _separate(2, "PMOS", ("VA", "VB"))),
    "multiplied": (_pins("D", "G", "S", "GND"), _multiplied),
}


def _free(d, name="M1"):
    return [s for s in d.layer(name).each() if s.property(schematic._ID) is None]


def _box(d, name, layer="AN"):
    return d.device(name).bbox(d.layout.layer(*editor.LAYERS[layer]))


def _cut(label):
    def damage(d):
        for s in [s for s in _free(d) if s.polygon.inside(d.points[label])]:
            s.delete()
    return damage


def _join(first, second):
    return lambda d: d.layer("M1").insert(pya.Path([d.points[first], d.points[second]], 1800))


def _strip(d):
    for name in ("M1", "M2", "V1"):
        for s in _free(d, name):
            s.delete()


def _taller(name, height):
    def damage(d):
        box = _box(d, name)
        d.layer("AN").insert(B(box.left, box.top - 100, box.right, box.top + height))
    return damage


def _longer(d):
    d.layer("GC").insert(B(-1100, -3000, 1100, 3000))


def _place(**places):
    def damage(d):
        for name, trans in places.items():
            d.device(name).trans = trans
    return damage


def _well(d):
    d.layer("WN").insert(_box(d, "M2").enlarged(3000))


def _stray(d):
    y = d.points["M2.D"]
    d.layer("M1").insert(pya.Path([y, P(y.x, -5000), P(-23000, -5000), P(-23000, -1200)], 1800))


def _strays(*wires):
    """Extra M1 wires as x1, y1, x2, y2 and width, in nm."""
    def damage(d):
        d.strays = [pya.Path([P(*w[:2]), P(*w[2:4])], w[4]) for w in wires]
        for path in d.strays:
            d.layer("M1").insert(path)
    return damage


def _beside_two_vias(d):
    """Extra wires around the M2 wire of OUT. Its two vias hide each other when both are cut."""
    d.strays = [pya.Path([P(8500, 24800), P(44900, 24800)], 1800, 900, 900)]
    d.layer("M1").insert(d.strays[0])
    for a, b in ((P(700, 50), P(54350, 50)), (P(85200, 27750), P(85200, 6050))):
        d.layer("M2").insert(pya.Path([a, b], 3000, 1500, 1500))
        for p in (a, b):
            d.layer("V1").insert(B(p, p).enlarged(700))
            d.layer("M1").insert(B(p, p).enlarged(1700))


def _partial_well(d):
    box = _box(d, "M2")
    d.layer("WN").insert(B(box.left - 3000, box.center().y, box.right + 3000, box.top + 3000))


def _extra(d, cell=None, x=-60000, y=0):
    d.layer("AN", cell).insert(B(0, 0, 7000, 3400).moved(x, y))
    d.layer("GC", cell).insert(B(3000, -1500, 4000, 5000).moved(x, y))


def _extra_in_a_block(d):
    # Within the bounding box of the block, clear of its devices.
    child, _ = _child(d)
    box = child.bbox()
    _extra(d, child, box.left + 1000, box.bottom + 2000)


def _long_wire(d):
    """The wire that M7 needs for Y also runs into the pad of M2.S."""
    source, wire = d.points["M2.S"], next(s for s in d.wires(d.points["M7.D"]) if s.is_path())
    points = list(wire.path.each_point())
    wire.delete()
    d.layer("M1").insert(pya.Path([source, d.points["M2.D"], *points], 1800))


def _ties(d):
    for x in (20000, 30000):
        d.layer("AP").insert(B(x, -20000, x + 4000, -16000))
        d.layer("CO").insert(B(x + 1500, -18500, x + 2500, -17500))
    d.layer("M1").insert(pya.Path([P(32000, -18000), P(22000, -18000), P(22000, 0), d.points["M2.D"]], 2600))


def _over_a_block(d):
    source = d.points["x1/M2.S"]
    d.layer("AN").insert(B(source.x - 1300, source.y + 1000, source.x + 5300, source.y + 2500))


def _child(d):
    child = d.layout.cell("INV_X1")
    return child, {label: p for _, _, p, label, _ in
                   schematic.anchors(child, schematic.child_project(d.project, child.name))}


def _inside_a_block(d):
    child, _ = _child(d)
    box = d.device("M2", child).bbox(d.layout.layer(*editor.LAYERS["AN"]))
    d.layer("AN", child).insert(B(box.left, box.top - 100, box.right, box.top + 1000))


def _cut_a_block(d):
    child, points = _child(d)
    for s in [s for s in d.layer("M1", child).each()
              if s.property(schematic._ID) is None and s.polygon.inside(points["M7.G"])]:
        s.delete()


def _wells(d):
    # Only the wells overlap, by 2 µm. Everything else stays clear.
    width = _box(d, "M1", "WN").width()
    _place(M1=pya.Trans(500000, 0), M2=pya.Trans(500000 + width - 2000, 0))(d)


def _units(d):
    first, second = (i for i in d.top.each_inst() if schematic.instance_name(i) == "M1")
    first.trans, second.trans = pya.Trans(500000, 0), pya.Trans(505500, 0)


def _notch(d):
    box = _box(d, "R1", "GR")
    center = box.center().x
    d.layer("GR").insert(B(center - 2000, box.top, center + 2000, box.top + 2000))


def _wider_diode(d):
    name = next(i["name"] for i in d.project["devices"] if i["model"] == "DN")
    box = d.device(name).bbox(d.layout.layer(*editor.LAYERS["AN"]))
    d.layer("AN").insert(B(box.left, box.top - 100, box.right, box.top + 1000))


def _opens(*nets):
    return [("open", (net,)) for net in nets]


# name -> (circuit, routed, damage, expected (kind, words in the title))
CASES = {
    # Devices that the deck has merged, or no longer merges
    "nand_inputs": ("nand", True, _join("port.A", "port.B"), [("short", ("A と B",))]),
    "mirror_output": ("mirror", True, _join("M1.D", "M2.D"), [("short", ("OUT", "REF"))]),
    "series_open": ("series", True, _cut("R2.PLUS"), _opens("MID")),
    "parallel_open": ("parallel", True, _cut("R2.PLUS"), [("open", ("R2", "IN"))]),
    "parallel_width": ("parallel_mos", True, _taller("M2", 1000), [("size", ("M2", "4.4", "3.4"))]),
    # One damaged transistor is not a missing one and an extra one
    "longer": ("inv", True, _longer, [("size", ("M2", "長さ L", "2.2", "1 µm"))]),
    "tall": ("inv", True, _taller("M2", 4000), [("size", ("M2", "形が崩れている"))]),
    "wrong_well": ("inv", True, _well, [("broken", ("M2",))]),
    "partial_well": ("inv", True, _partial_well, [("size", ("M2", "幅 W"))]),
    # Resistors and diodes, which only the official netlist can show
    "resistor_shape": ("series", True, _notch, [("broken", ("R1",))]),
    "wider_diode": ("passive", True, _wider_diode, [("size", ("D1", "面積"))]),
    "diode": ("inv", True, lambda d: d.layer("AN").insert(B(40000, 0, 44000, 4000)), [("extra", ("N+ ダイオード",))]),
    # Equal shapes, separate mistakes
    "upper_level": ("hierarchy", True, _strip, _opens("GND", "VDD", "A", "MID", "Y")),
    "array": ("array", True, _strip, _opens("GND", "VDD", "A[0]", "A[1]", "Y[0]", "Y[1]")),
    "two_overlaps": ("four", False, _place(
        M1=pya.Trans(400000, 0), M2=pya.Trans(405500, 0), M3=pya.Trans(500000, 0), M4=pya.Trans(505500, 0)),
        [("short", nets) for nets in (("GND", "S1", "S3"), ("D1", "S2"), ("D3", "S4"), ("G1", "G2"), ("G3", "G4"))]),
    "extra_beside_blocks": ("hierarchy", True, _extra, [("extra", ("NMOS",))]),
    "extra_in_a_block": ("hierarchy", True, _extra_in_a_block, [("extra", ("NMOS",))]),
    "over_a_block": ("hierarchy", True, _over_a_block, [("size", ("x1/M2",))]),
    # Mistakes inside a block
    "inside_a_block": ("hierarchy", True, _inside_a_block, [("size", ("M2", "4.4", "3.4"))]),
    "cut_a_block": ("hierarchy", True, _cut_a_block, [("open", ("M7", "A"))]),
    # The shape to blame
    "wells": ("wells", False, _wells, [("short", ("VA", "VB"))]),
    "diffusions": ("pair", False, _place(M1=pya.Trans(500000, 0), M2=pya.Trans(2, False, 504000, -3000)),
                   [("short", ("D1", "D2"))]),
    # The overlapping terminals can share a net, with either unit the other way round (#420).
    "units": ("multiplied", False, _units, [("short", ("GND", "S"))]),
    "crossing": ("mirror", True, _strays((12400, 8000, 36750, 8000, 1800)), [("short", ("GND と OUT",))]),
    "two_crossings": ("mirror", True,
        _strays((43600, 9000, 53400, 9000, 1800), (43600, 12000, 53400, 12000, 1800)), [("short", ("GND と REF",))]),
    "two_long": ("mirror", True,
        _strays((41950, 4500, 80300, 5400, 3000), (41750, 7700, 73400, 8300, 1800)), [("short", ("GND と REF",))]),
    "two_vias": ("mirror", True, _beside_two_vias, [("short", ("GND と OUT と REF",))]),
    "stray": ("inv", True, _stray, [("short", ("GND と Y",))]),
    "long_wire": ("inv", True, _long_wire, [("short", ("GND と Y",))]),
    "ties": ("inv", True, _ties, [("short", ("GND と Y",))]),
    "strange_name": ("inv", True, lambda d: d.write("foo", d.points["M7.D"]), [("label", ("Y", "foo"))]),
}


def build(root):
    paths = examples.make(root / "examples")
    projects = {name: schematic.read(paths[name])
                for name in ("inv", "hierarchy", "mirror", "nand", "array", "passive")}
    for name, (ports, draw) in CIRCUITS.items():
        sheet = Sheet(ports)
        draw(sheet)
        projects[name] = schematic.read(sheet.write(root / f"{name.upper()}.sch"))
    layouts = {}
    for name, (circuit, routed, damage, _) in CASES.items():
        d = layouts[name] = Layout(projects[circuit])
        if circuit == "inv":
            route_inverter(d.top, d.project)
        elif routed:
            d.route()
        damage(d)
    return layouts


class Lookalikes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="penguin-lookalikes-", dir=os.environ.get("PENGUIN_RESULTS"))
        cls.addClassCleanup(folder.cleanup)
        root = Path(folder.name)
        cls.layouts = build(root)
        cls.reports = verify_all(cls.layouts, root)

    def setUp(self):
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)

    def found(self, name):
        _, found, _ = analyse(self.layouts[name], self.reports[name])
        # An unrouted fixture has many open nets that do not matter here.
        return found if CASES[name][1] else [p for p in found if p.kind != "open"]

    def red(self, problem):
        return [m.shape if isinstance(m.shape, pya.Polygon) else pya.Polygon(m.shape)
                for m in problem.marks if m.color == explain.RED]

    def test_only_the_real_mistakes_are_named(self):
        for name, (*_, expected) in CASES.items():
            with self.subTest(name):
                self.assertFalse(self.reports[name]["lvs_match"])
                found = self.found(name)
                titles = [p.title for p in found]
                self.assertEqual(sorted(p.kind for p in found), sorted(kind for kind, _ in expected), titles)
                for kind, words in expected:
                    self.assertTrue(any(p.kind == kind and all(w in p.title for w in words) for p in found),
                                    (words, titles))

    def test_one_repair_is_promised_only_inside_a_block(self):
        for name in CASES:
            with self.subTest(name):
                shared = name in ("inside_a_block", "cut_a_block", "extra_in_a_block")
                for p in self.found(name):
                    self.assertEqual(set(p.scopes), {"x1", "x2"} if shared else set(), p.title)
                    self.assertEqual("2 か所" in " ".join(p.body), shared, p.body)

    def test_the_drawn_wire_is_blamed_and_not_what_it_touches(self):
        problem, = self.found("stray")
        shape, = self.red(problem)
        self.assertEqual(shape.bbox().left, -23900)
        self.assertIn("消すか", problem.repair)
        problem, = self.found("long_wire")
        self.assertEqual(len(self.red(problem)), 1)
        self.assertIn("消さないで", problem.repair)
        self.assertIn("Y の配線", problem.repair)

    def test_a_needed_wire_is_never_blamed_for_a_stray_one(self):
        """Without the needed wire, a stray one or the substrate can still connect its ends."""
        for name in ("crossing", "two_crossings", "two_long"):
            with self.subTest(name):
                problems = self.found(name)
                self.assertEqual({str(p) for problem in problems for p in self.red(problem)},
                                 {str(path.polygon()) for path in self.layouts[name].strays})
                for problem in problems:
                    self.assertIn("消すか", problem.repair)

    def test_two_ends_of_a_needed_wire_are_not_blamed_together(self):
        problem, = self.found("two_vias")
        correct = {"(12100,28800;13500,30200)", "(82400,28800;83800,30200)"}  # The vias of OUT.
        self.assertTrue(correct <= {str(s.bbox()) for s in self.layouts["two_vias"].layer("V1").each()})
        self.assertFalse(correct & {str(p.bbox()) for p in self.red(problem)}, problem.repair)

    def test_a_shape_of_a_net_in_pieces_is_not_simply_deleted(self):
        contact = trace.Contact((trace.Node("M1", pya.Polygon(B(0, 0, 1, 1))),), ("A", "B"), unsure=("A",))
        _, repair = explain_nets.Nets._describe([contact])
        self.assertIn("A に必要な配線なら、消さずに", repair)

    def test_devices_that_touch_are_moved_apart(self):
        for name, layer, devices in (("wells", "N ウェル (WN)", ("M1", "M2")),
                                     ("diffusions", "N+ 拡散 (AN)", ("M1", "M2")),
                                     ("units", "1層目の金属 (M1)", ("M1[0]", "M1[1]"))):
            with self.subTest(name):
                problem = self.found(name)[0]
                for text in (layer, *devices):
                    self.assertIn(text, problem.body[0])
                self.assertIn("動かして", problem.repair)
                self.assertNotIn("消", problem.repair)
        first, second = self.red(self.found("diffusions")[0])
        self.assertTrue(first.touches(second))
        self.assertEqual({str(p.bbox()) for p in (first, second)},
                         {str(_box(self.layouts["diffusions"], name)) for name in ("M1", "M2")})

    def test_every_wrong_substrate_tie_is_marked(self):
        problem, = self.found("ties")
        boxes = [p.bbox() for p in self.red(problem)]
        for x in (20000, 30000):
            self.assertIn(B(x, -20000, x + 4000, -16000), boxes)

    def test_advice_names_only_nets_and_layers_that_exist(self):
        problem, = self.found("strange_name")
        self.assertNotIn("動かして", problem.repair)
        problem, = self.found("cut_a_block")
        self.assertIn("M1", problem.repair)
        for name in ("wrong_well", "partial_well"):
            self.assertIn("N ウェル", self.found(name)[0].repair)

    def test_english_has_no_japanese(self):
        wording.language = "en"
        for name in CASES:
            for p in self.found(name):
                text = " ".join((p.title, *p.body, p.repair, *(t for _, t in p.legend)))
                self.assertIsNone(JAPANESE.search(text), text)


class HandDrawn(unittest.TestCase):
    """Reviewed macros have no generated shape. Only their wiring can be explained."""
    def bind(self, folder):
        sheet = Sheet(_pins("A", "B", "Y", "VDD", "GND"))
        sheet.mos(0, "MP1", "Y", "A", "VDD", "VDD", kind="PMOS")
        sheet.mos(260, "MP2", "Y", "B", "VDD", "VDD", kind="PMOS")
        sheet.mos(520, "MN1", "Y", "A", "MID", "GND")
        sheet.mos(780, "MN2", "MID", "B", "GND", "GND")
        project = schematic.read(sheet.write(folder / "HANDNAND.sch"))
        dock = ui.panel
        cv = dock.window.create_layout(project["pdk"], 1)
        layout, d = cv.layout(), Layout.__new__(Layout)
        d.project, d.layout, d.top = project, layout, layout.create_cell(project["cell"])
        cv.cell = d.top
        schematic.apply(d.top, project)
        d.route()
        models = {uid: spec["model"] for uid, spec, _ in schematic._devices(project)}
        masters, mapping = {m: hand_mos(layout, m) for m in ("NMOS", "PMOS")}, {}
        for uid, inst in schematic._instances(d.top, project).items():
            master = masters[models[uid]]
            inst.cell_index = master.cell_index()
            mapping[uid] = master.name, str(inst.cplx_trans)
            inst.clear_properties()
        for index in layout.layer_indexes():
            for shape in list(d.top.shapes(index).each()):
                shape.clear_properties()
        ed = dock.add_editor(dock.window.current_view(), d.top)
        pya.QApplication.processEvents()
        revision, options = verify.revision(d.top), dict(confirm_ports=True)
        try:
            static_link.apply(ed, project, mapping, revision, **options)
        except static_link.ReviewMetal as review:
            static_link.apply(ed, project, mapping, revision, metal_approval=review.approval, **options)
        d.project = dock.ed.project
        self.assertIn("fixed_masters", d.project)
        return d

    def test_a_correct_transistor_is_never_called_extra(self):
        wording.language = "ja"
        self.addCleanup(setattr, wording, "language", None)
        with tempfile.TemporaryDirectory(prefix="penguin-hand-", dir=os.environ.get("PENGUIN_RESULTS")) as name:
            d = self.bind(Path(name))
            _join("port.A", "port.B")(d)
            report = verify_all({"hand": d}, Path(name))["hand"]
            self.assertFalse(report["lvs_match"])
            _, found, _ = analyse(d, report)
            # The wire crosses the ports of other nets as well.
            self.assertEqual([p.kind for p in found], ["short"], [p.title for p in found])
            self.assertIn("A、B", found[0].title)


if __name__ == "__main__":
    suite = unittest.TestSuite(map(unittest.defaultTestLoader.loadTestsFromTestCase, (Lookalikes, HandDrawn)))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Lookalike mistakes failed")
