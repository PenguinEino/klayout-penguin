# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
# penguin: default devices
"""What Partial draws to keep a shifted wire on a terminal, a tap, a port or a via (#511).

One plain piece at most for each of them: nothing below the minimum width, nothing that other shapes
cover, and no violation that the shifted section alone does not make. Otherwise the wire comes off.
"""
from collections import Counter
from pathlib import Path
import subprocess
import sys

import pya

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from circuit_drawing import D, Drawing, app, panel, qt, unittest, window
from penguin import editor, schematic, verify, wire_drag, wire_follow
from submission_fixture import DECKS

B, P, R, V = pya.Box, pya.Point, pya.Region, pya.Vector
WIDTH, SPACE, HALF = 1800, 1400, 900
TURNS = 0, 1, 2, 3  # Quarters
SHIFTS = 200, 500, 900, 1000, 1800, 2000, 2200, 2600, 3000, 3500, 4000, 6000, 9000
# The wire around a contact at the origin. The section from the second to the third point moves.
WIRES = {
    "corner": [(-9000, -14000), (-9000, 0), (0, 0), (0, 14000)],
    "beside": [(-9000, -14000), (-9000, 0), (300, 0), (300, 14000)],
    "through": [(-9000, -14000), (-9000, 0), (9000, 0), (9000, 14000)],
    "end": [(-9000, 14000), (-9000, 0), (0, 0)],
    "straight": [(-14000, 0), (-7000, 0), (0, 0), (9000, 0)],
}
FORMS = "path", "boxes", "polygon"
CONTACTS = {"terminal": "Y", "tap": "VDD", "port": "A", "via": "A"}


def polygon(value):
    return wire_follow._polygon(value)


def metal(values):
    return R([polygon(v) for v in values])


def bad(region):
    region = region.merged()
    return (region.space_check(SPACE).polygons() + region.notch_check(SPACE).polygons()
            + region.width_check(WIDTH).polygons()).merged()


class Links(Drawing):
    example = "inv"
    settings = (("edit-grid", "0.05"), ("edit-connect-angle-mode", "any"), ("edit-move-angle-mode", "any"))

    def setUp(self):
        self.addCleanup(setattr, self, "folder", self.folder)
        self.folder = self.folder / self._testMethodName
        self.folder.mkdir()
        super().setUp()
        self.index = {k: self.top.layout().layer(*editor.LAYERS[k]) for k in ("M1", "V1", "M2")}
        layout, library = self.top.layout(), schematic._library()
        tap = layout.add_pcell_variant(library, library.layout().pcell_id("cont_n"), {})
        units = {n: i for i, (_, n, i) in enumerate(schematic_units(self.ed))}
        self.assertIn("M7", units)
        with self.ed.change("contacts"):
            for i, (_, _, inst) in enumerate(schematic_units(self.ed)):
                inst.trans = pya.Trans(i * 100000, -200000)
            self.top.insert(pya.CellInstArray(tap, pya.Trans(0, 200000)))
            for k, half in (("V1", 700), ("M1", 1700), ("M2", 1700)):
                shape = self.top.shapes(self.index[k]).insert(B(-half, -half, half, half).moved(100000, 200000))
                shape.set_property(editor.NET, editor.PREFIX + "A")
        self.ed.refresh()
        self.places = {"terminal": self.at("M7.D").to_itype(.001), "tap": P(0, 200000),
                       "port": self.at("port.A").to_itype(.001), "via": P(100000, 200000)}
        self.other = self.at("M7.S").to_itype(.001)

    def draw(self, contact, wire, form, turn):
        """The wire at this contact as (kind, value), the index of its section, and its frame."""
        points = [P(*p) for p in WIRES[wire]]
        trans = pya.Trans(turn, False, self.places[contact] - P())
        legs = [B(a, b).enlarged(HALF, HALF) for a, b in zip(points, points[1:])]
        if form == "path":
            values = [("path", pya.Path(points, WIDTH, HALF, HALF))]
        elif form == "boxes":
            values = [("box", b) for b in legs]
        else:
            hull, = R([pya.Polygon(b) for b in legs]).merged().each()
            values = [("polygon", hull)]
        return [(k, v.transformed(trans)) for k, v in values], 1 if form == "boxes" else 0, trans

    def put(self, values, contact):
        with self.ed.change("wire"):
            shapes = self.top.shapes(self.index["M1"])
            for s in self.wire():
                s.delete()
            for _, value in values:
                shapes.insert(value).set_property(editor.NET, editor.PREFIX + CONTACTS[contact])
        self.ed.refresh()

    def pad(self):
        """The metal around the via."""
        return B(-1700, -1700, 1700, 1700).moved(self.places["via"] - P())

    def wire(self):
        """The drawn shapes, not the port pads and the metal of the via."""
        return [s for s in self.top.shapes(self.index["M1"]).each()
                if not s.is_text() and s.property(schematic._ID) is None and s.polygon != pya.Polygon(self.pad())]

    def fixed(self):
        """All other M1."""
        mine = {hash(s) for s in self.wire()}
        found = R(self.top.begin_shapes_rec(self.index["M1"])).merged()
        own = R([s.polygon for s in self.wire()])
        rest = R([s.polygon for s in self.top.shapes(self.index["M1"]).each() if not s.is_text() and hash(s) not in mine])
        for inst in self.top.each_inst():
            rest += R(inst.cell.begin_shapes_rec(self.index["M1"])).transformed(inst.cplx_trans)
        self.assertTrue((found - own - rest).is_empty())
        return rest.merged()

    @staticmethod
    def shifted(kind, value, section, d):
        """What KLayout makes of the section alone."""
        if kind == "box":
            return value.moved(d)
        if kind == "path":
            points = list(value.each_point())
            points[1], points[2] = points[1] + d, points[2] + d
            value = value.dup()
            value.points = points
            return value
        inside = section.enlarged(1, 1)
        return pya.Polygon([p + d if inside.contains(p) else p for p in value.each_point_hull()])

    def propose(self, values, i, trans, wire, shift):
        """(native shapes, shapes with the links or None)."""
        kind, value = values[i]
        points = [P(*p) for p in WIRES[wire]]
        section = trans * B(points[1], points[2]).enlarged(HALF, HALF)
        d = trans * V(0, shift)
        new = self.shifted(kind, value, section, d)
        native = [v if j != i else new for j, (_, v) in enumerate(values)]
        shape = next(s for s in self.wire() if s.polygon == polygon(value))
        key = "M1", shape.polygon, shape.prop_id, hash(shape)
        wires = wire_drag.Dragger(self.ed).propose({key: polygon(new)}, {key: ((kind, value), None, (kind, new))}, fresh=True)
        if wires is None or wires.plan.faults:
            return native, None
        self.assertTrue(wires.replaces)
        around = [s for s in self.top.shapes(self.index["M1"]).each() if not s.is_text() and s.property(schematic._ID) is None]
        before = [(s.box if s.is_box() else s.path if s.is_path() else s.polygon, s.prop_id, "") for s in around]
        return native, [v for v, _, _ in wire_follow.redrawn({"M1": before}, wires.plan)["M1"]
                        if str(v) != str(self.pad())]

    @staticmethod
    def nets(fixed, values):
        """The separate metal that this wire touches."""
        return [p for p in fixed.interacting(metal(values)).each()]

    def blocked(self, contact, value, trans, wire, shift):
        """Does the sweep of the section reach metal of another net? Then no piece can join it."""
        points = [P(*p) for p in WIRES[wire]]
        section = trans * B(points[1], points[2]).enlarged(HALF, HALF)
        sweep = section + section.moved(trans * V(0, shift))
        near = R(sweep).sized(SPACE)
        return self.fixed().interacting(near).count() > 1

    def cases(self, contacts):
        for contact in contacts:
            for wire in WIRES:
                for form in FORMS:
                    if (form, wire) == ("polygon", "straight"):
                        continue  # It has no section of its own.
                    for turn in TURNS:
                        values, i, trans = self.draw(contact, wire, form, turn)
                        self.put(values, contact)
                        yield contact, wire, form, turn, values, i, trans

    def test_devices(self):
        """Each wire, form and direction, at many distances. The deck judges a part of them."""
        self.links("terminal", "tap")

    def test_pads(self):
        self.links("port", "via")

    def links(self, *contacts):
        count, off, stamps, wrong = Counter(), Counter(), [], []
        for contact, wire, form, turn, values, i, trans in self.cases(contacts):
            fixed = self.fixed()
            before = [v for _, v in values]
            if len(self.nets(fixed, before)) > 1:
                continue  # The wire already lies on the other terminal of the device.
            for shift in [s * way for s in SHIFTS for way in (1, -1)]:
                case = contact, wire, form, turn, shift
                native, result = self.propose(values, i, trans, wire, shift)
                count["all"] += 1
                if result is None:
                    off[case[:3]] += 1
                    if not self.blocked(contact, values[i][1], trans, wire, shift):
                        wrong.append((case, "came off for no reason"))
                    continue
                drawn = metal(result)
                old, known = [polygon(v) for v in before], [polygon(v) for v in before + native]
                new = [v for v in result if polygon(v) not in known]
                thin = [str(v) for v in result if polygon(v) not in old and not R(polygon(v)).width_check(WIDTH).is_empty()]
                over = [str(v) for v in new if (R(polygon(v)) - fixed - metal([o for o in result if o is not v])).is_empty()]
                local, alone = bad(drawn + fixed), bad(metal(native) + fixed)
                center = R(B(-10, -10, 10, 10).moved(self.places[contact] - P()))
                joined = (drawn + fixed).merged().interacting(center).interacting(metal(result)).count() == 1 and \
                    (drawn + fixed.interacting(center)).merged().interacting(drawn).count() == 1
                if thin or over or not joined or local.area() > alone.area() or len(result) > len(before) + 1:
                    wrong.append((case, "thin", thin, "covered", over, "joined", joined, "bad", local.area(), alone.area(),
                                  [str(v) for v in result]))
                count["kept"] += 1
                count["links"] += len(result) > len(before)
                count["clean"] += local.is_empty()
                if count["kept"] % 9 == 0:
                    stamps.append((case, contact, native, result))
        print("Links", dict(count), "came off", dict(off), flush=True)
        for line in wrong[:12]:
            print("WRONG", line, flush=True)
        self.assertFalse(wrong, len(wrong))
        self.assertGreater(count["kept"], .8 * count["all"])
        self.official(stamps)

    def by_hand(self, contact, values, trans, grab, drop):
        """Partial with two clicks. The drawn polygons before and after, and after one Undo."""
        self.put(values, contact)
        center = pya.CplxTrans(.001) * self.places[contact]
        self.view.zoom_box(pya.DBox(-25, -25, 25, 25).moved(center - pya.DPoint()))
        self.pause()
        polygons = lambda: sorted(str(s.polygon) for s in self.wire())
        before = polygons()
        self.partial(*((p.x, p.y) for p in (trans.to_dtype(.001) * pya.DPoint(*q) for q in (grab, drop))))
        after = [s.polygon.dup() for s in self.wire()]
        lines = len(self.ed.base.flightlines())
        self.assertNotEqual(sorted(map(str, after)), before, panel.status.text)
        self.view.cancel()
        self.menu("cm_undo")
        self.ready()
        self.assertEqual(polygons(), before, "One Undo")
        return after, lines

    def test_clicks(self):
        """While drawing never holds the wire, and one Undo takes everything back."""
        for contact in CONTACTS:
            for wire, turn in ("corner", 2), ("beside", 3), ("through", 1), ("end", 2):
                for shift in 1, -1, 2, -3, 6:
                    with self.subTest(contact=contact, wire=wire, turn=turn, shift=shift):
                        values, _, trans = self.draw(contact, wire, "path", turn)
                        self.put(values, contact)
                        open_, fixed = len(self.ed.base.flightlines()), self.fixed()
                        after, lines = self.by_hand(contact, values, trans, (-5, 0), (-5, shift))
                        self.assertLessEqual(len(after), 2)
                        for p in after:
                            self.assertTrue(R(p).width_check(WIDTH).is_empty(), str(p))
                            rest = fixed + R([q for q in after if q is not p])
                            self.assertFalse((R(p) - rest).is_empty(), str(p))
                        spot = R(B(-10, -10, 10, 10).moved(self.places[contact] - P()))
                        joined = bool(fixed.interacting(spot).interacting(metal(after)).count())
                        # It came off, but lies on the other terminal of the MOS. That turns source and drain, and nothing is open.
                        other = R(B(-10, -10, 10, 10).moved(self.other - P()))
                        turned = not joined and contact == "terminal" and bool(
                            fixed.interacting(other).interacting(metal(after)).count())
                        if turned:
                            print("TURNED", wire, turn, shift, flush=True)
                        self.assertEqual(lines, open_ if joined or turned else open_ + 1)
                        self.assertTrue(joined or self.blocked(contact, values[0][1], trans, wire, shift * 1000))

    def test_comes_off(self):
        """Where the section lands on the other terminal nothing is added, and the way back is a flight line."""
        values, _, trans = self.draw("terminal", "end", "path", 1)
        self.put(values, "terminal")
        after, lines = self.by_hand("terminal", values, trans, (-5, 0), (-5, 9))
        self.assertEqual(len(after), 1)

    def test_slanted(self):
        """A 45° wire, and a slanted shift, are KLayout's own edits. No piece comes with them."""
        for contact in CONTACTS:
            trans = pya.Trans(2, False, self.places[contact] - P())
            for name, points, grab, drops in (
                    ("45", [(-12000, -8000), (-8000, -8000), (0, 0), (0, 14000)], (-4, -4), [(-5, -3), (-2, -6), (-7, -1)]),
                    ("shift", WIRES["corner"], (-5, 0), [(-6, 1), (-3, 2), (-8, -3)])):
                for drop in drops:
                    with self.subTest(contact=contact, wire=name, drop=drop):
                        value = pya.Path([P(*p) for p in points], WIDTH, HALF, HALF).transformed(trans)
                        after, _ = self.by_hand(contact, [("path", value)], trans, grab, drop)
                        self.assertLessEqual(len(after), 2 if name == "shift" else 1)
                        for p in after:
                            self.assertTrue(name == "45" or R(p).width_check(WIDTH).is_empty(), str(p))

    def official(self, stamps):
        """The unmodified deck finds nothing that the shifted section alone does not have."""
        out = pya.Layout()
        cell, pitch, reach = out.create_cell("LINKS"), 100000, 40000
        source, around = self.top.layout(), {}
        with self.ed.change("no wire"):
            for s in self.wire():
                s.delete()
        for contact, p in self.places.items():
            window_ = R(B(-reach, -reach, reach, reach).moved(p - P()))
            around[contact] = {k: (R(self.top.begin_shapes_rec(i)) & window_).moved(P() - p)
                               for k, i in ((source.get_info(i), i) for i in source.layer_indexes())}
        spots = []
        for case, contact, *both in stamps:
            for values in both:
                at = V(len(spots) % 40 * pitch, len(spots) // 40 * pitch)
                for info, region in around[contact].items():
                    cell.shapes(out.layer(info)).insert(region.moved(at))
                cell.shapes(out.layer(*editor.LAYERS["M1"])).insert(metal(values).moved(P() - self.places[contact] + at))
                spots.append(case)
        gds, report = self.folder / "links.gds", self.folder / "links.lyrdb"
        out.write(str(gds))
        subprocess.run(["klayout", "-b", "-r", str(DECKS / "run.drc"), "-rd", f"input={gds}", "-rd", "top_cell=LINKS",
                        "-rd", f"report={report}"], env=verify.verifier_env(), check=True, cwd=self.folder, stdout=subprocess.DEVNULL, timeout=300)
        db = pya.ReportDatabase("links")
        db.load(str(report))
        found = [Counter() for _ in spots]
        for item in db.each_item():
            for value in item.each_value():
                shape = value.edge_pair() if value.is_edge_pair() else value.polygon() if value.is_polygon() else value.box() if value.is_box() else value.edge() if value.is_edge() else None
                if shape is None:
                    continue
                c = shape.bbox().center()
                n = round(c.x * 1000 / pitch) + 40 * round(c.y * 1000 / pitch)
                found[n][db.category_by_id(item.category_id()).name()] += 1
                break
        self.assertTrue(any(found), "The deck judged nothing")
        worse = [(spots[n], dict(found[n]), dict(found[n + 1])) for n in range(0, len(spots), 2)
                 if set(found[n + 1]) - set(found[n])]
        print("Official", len(stamps), "with M1.S1 alone", sum("M1.S1" in str(list(f)) for f in found[::2]),
              "with links", sum("M1.S1" in str(list(f)) for f in found[1::2]), flush=True)
        self.assertFalse(worse[:5], len(worse))


def schematic_units(ed):
    from penguin import placement
    return sorted(placement.entries(ed.top, ed.project), key=lambda e: e[1])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Links)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Links of a shifted wire failed")
