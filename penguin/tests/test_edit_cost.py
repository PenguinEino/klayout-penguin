# SPDX-License-Identifier: GPL-3.0-or-later
"""How much is read again after an edit, counted and not timed, so that a busy computer changes nothing.

A row of equal devices with a common gate net. Every edit is a mouse event or a menu command.
The other half of each test: what is reused equals what a fresh extraction gives.
"""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import math
import sys

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
from circuit_drawing import Drawing, main, panel, pya, schematic, window
from penguin import air_lines, editor, open_edits, physical, stock_move, stock_preview, tr1um, ui

COUNT = 12


class Counted:
    """Count the calls of a function while the block runs."""
    def __init__(self, owner, name):
        self.owner, self.name, self.calls = owner, name, []

    def __enter__(self):
        self.real = getattr(self.owner, self.name)

        def call(*args, **kwargs):
            self.calls.append(args)
            return self.real(*args, **kwargs)
        setattr(self.owner, self.name, call)
        return self

    def __exit__(self, *_):
        setattr(self.owner, self.name, self.real)

    def __len__(self):
        return len(self.calls)


class EditCost(Drawing):
    example = "row"

    def setUp(self):
        self.shots = 0
        sheet = examples._Sheet({"IN": "ipin", "GND": "iopin"})
        for i in range(COUNT):
            sheet.nmos(260 * i, 0, f"M{i + 1}", f"N{i + 1}", "IN", "GND")
        path = self.folder / f"{self._testMethodName}.sch"
        self.addCleanup(self.close)
        project = schematic.read(sheet.write(path))
        cv = window.create_layout("TR-1um", 1)
        self.view, top = window.current_view(), cv.layout().create_cell(project["cell"])
        cv.cell = top
        schematic.apply(top, project, plain=True)
        labels = {uid: int(label[1:]) for uid, _, label in schematic._devices(project)}
        for uid, inst in schematic._instances(top, project).items():
            inst.dtrans = pya.DTrans(0, False, 12. * labels[uid], 0)
        self.ed = panel.add_editor(self.view, top, project)
        self.pause()
        self.canvas = next(w for w in pya.QApplication.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.zoom(30, -20, 90, 20)
        self.drain = self.at("M5.D")

    def wires(self):
        found = self.ed.top.shapes(self.ed.top.layout().layer(*editor.LAYERS["M1"])).each()
        return sorted((s for s in found if s.is_path()), key=lambda s: s.bbox().left)

    def wire(self):
        """From a drain to free space beside it."""
        self.tool("path", "M1", 1.8)
        self.click(self.drain.x, self.drain.y)
        self.click(self.drain.x, self.drain.y + 10, double=True)

    def like_new(self):
        """The dock shows exactly what an extraction without any memory finds."""
        air_lines._drawn.clear()
        fresh = self.ed.read()
        self.assertEqual(self.ed.base.anchors, fresh.anchors)
        self.assertEqual(self.ed.base.report(True), fresh.report(True))
        self.assertEqual([(net, str(p), str(q), str(shape)) for net, p, q, shape in self.ed.base.flights()],
                         [(net, str(p), str(q), str(shape)) for net, p, q, shape in fresh.flights()])
        self.assertEqual(sorted((net, str(edge)) for net, edge, _ in panel.flights),
                         sorted((net, str(pya.Edge(p, q))) for net, p, q, _ in fresh.flights()))

    def step(self, name, extractions, checks, action):
        """An edit until the dock has read it. ``checks`` counts how often the rules judge a whole layout."""
        before = self.revision
        with Counted(physical.Physical, "_extract") as found, Counted(tr1um.Rules, "drc") as judged:
            action()
            self.assertNotEqual(self.revision, before, panel.status.text)
            self.ready()
        self.assertLessEqual(len(found), extractions, name)
        self.assertLessEqual(sum(layers is rules.layers for rules, layers, _ in judged.calls), checks, name)
        self.like_new()

    def test_a_motion_judges_a_shape_once(self):
        # The snap, the bends and the preview ask for the same metal. One answer serves all of them.
        hooks, judged, shown = panel.stock_preview, [], []
        check, follow = stock_preview._check, hooks._follow_area

        def counted(ed, work, layer, region, **options):
            judged.append((layer, str(region)))
            return check(ed, work, layer, region, **options)

        def drawn(shape):
            shown[:] = [pya.Region(shape.polygon)]
            return follow(shape)

        def motions(name):
            snapped = 0
            for i in range(48):
                p = self.drain + pya.DVector(1.3 + 14 * i / 48, 2 + 9 * math.sin(i / 5))
                judged.clear()
                shown.clear()
                self.hover(p.x, p.y)
                asked = list(judged)
                self.assertEqual(len(asked), len(set(asked)), f"{name} at {p}")
                self.assertTrue(asked, name)
                snapped += len(asked) > 1 or " snapped" in panel.status.text
                hooks._prepare()
                fresh, _ = check(self.ed, hooks.work, "M1", shown[0])
                self.assertEqual([(f.rule, f.message, f.box) for f in hooks.faults],
                                 [(f.rule, f.message, f.box) for f in fresh], f"{name} at {p}")
            self.assertGreater(snapped, 5, name)

        self.addCleanup(setattr, stock_preview, "_check", check)
        self.addCleanup(delattr, hooks, "_follow_area")
        stock_preview._check, hooks._follow_area = counted, drawn
        for name in ("box", "path"):
            self.tool(name, "M1", 1.8)
            self.click(self.drain.x, self.drain.y)
            motions(name)
            self.key(pya.Qt.Key_Escape)

    def test_each_edit_is_read_once(self):
        # A new wire is judged on a copy before the click, and once more in the layout.
        self.step("Path", 3, 2, self.wire)
        self.step("Undo", 1, 1, lambda: self.menu("cm_undo"))
        self.step("Redo", 1, 1, lambda: self.menu("cm_redo"))
        self.pick(self.drain.x, self.drain.y + 8)
        self.step("Delete", 1, 1, lambda: self.menu("cm_delete"))
        self.tool("select")
        self.tool("move")
        body = self.body("M5")
        self.hover(body.x, body.y)
        self.click(body.x, body.y)
        self.hover(body.x, body.y - 9)
        self.pause(.3)  # The check at rest is not part of the click.
        self.step("Move", 1, 1, lambda: self.click(body.x, body.y - 9))

    def test_the_dock_reads_an_edit_at_once(self):
        self.pause(.3)
        self.assertEqual(panel.timer.interval, ui.BEAT)
        with self.ed.change("test"):
            self.ed.top.shapes(self.ed.top.layout().layer(*editor.LAYERS["M1"])).insert(pya.DBox(40, 15, 45, 18))
        self.assertLess(panel.timer.interval, ui.SOON + 1)
        self.ready()
        self.pause()
        self.assertEqual(panel.timer.interval, ui.BEAT)
        # Tests and dialogs can stop the timer. An edit does not start it again.
        panel.timer.stop()
        self.addCleanup(panel.timer.start, ui.BEAT)
        self.ed.view.cancel()
        self.menu("cm_undo")
        self.assertFalse(panel.timer.isActive())

    def test_a_proposed_place_is_judged_once(self):
        """The pointer passes the border of another net again and again."""
        for x in (50, 60):  # Two wires above the devices, each on a net of its own.
            self.tool("path", "M1", 1.8)
            self.click(x, 10)
            self.click(x, 16, double=True)
        for shape, net in zip(self.wires(), ("N5", "N6")):
            shape.set_property(editor.NET, editor.PREFIX + net)
        self.ready()
        self.tool("select")
        self.tool("move")
        x, y = 50, 13
        self.hover(x, y)
        self.click(x, y)
        border = 10 - 1.8 - 1.4  # Their width and the space between them.
        self.hover(x + border / 2, y)
        with Counted(stock_move.MoveSession, "_legal") as proposed, Counted(stock_move.MoveSession, "_evaluate") as judged:
            for i in range(8):
                self.hover(x + border + .1 + .05 * (i // 2), y + 1 + i % 2)
                self.assertIn("M1.S1 · snapped", panel.status.text)
        places = {tuple(trial.items()) for _, _, trial, _ in proposed.calls}
        self.assertEqual(len(places), 2)
        self.assertGreaterEqual(len(proposed), 8)
        found = [tuple(changes.items()) for _, changes in judged.calls]
        self.assertEqual([found.count(place) for place in places], [1, 1])
        self.view.cancel()

    def test_equal_devices_are_compared_once(self):
        with Counted(schematic, "matches_plain") as compared:
            self.ed.anchors()
        self.assertEqual(len(compared), 1)

    def test_equal_devices_are_compared_once_beside_a_gap(self):
        body = self.body("M5")
        self.pick(body.x, body.y)
        self.menu("cm_delete")
        self.ready()
        self.assertIn("M5", self.ed.base.device_fault.message)
        with Counted(schematic, "matches_plain") as compared:
            state = open_edits.survey(self.ed.top, self.ed.project)
        self.assertLessEqual(len(compared), 2)  # Once until the gap stops the strict reader, and once in the survey.
        self.assertEqual(state.report(True), self.ed.base.report(True))

    def test_a_wire_only_repeats_the_rules_that_read_its_layer(self):
        with Counted(tr1um.Rules, "_layer_deck") as routing, Counted(tr1um.Rules, "_device_deck") as devices:
            self.wire()
            self.ready()
        whole = {layer for rules, r, layer in routing.calls if getattr(r, "layers", None) is rules.layers}
        self.assertEqual(whole, {"M1"})
        self.assertFalse([1 for rules, r, _ in devices.calls if getattr(r, "layers", None) is rules.layers])
        self.like_new()

    def test_a_wire_leaves_the_other_nets_and_devices_alone(self):
        self.ed.base.flights()
        with Counted(air_lines, "tree") as trees, Counted(tr1um.Rules, "_contact_rules") as devices:
            self.wire()
            self.ready()
        nets = [{part.key for field in fields for part in field.parts} for fields, *_ in trees.calls]
        self.assertLessEqual(len(nets), 1, "Only N5 has new metal, and it is one piece")
        # The rules of the devices are still evaluated for the wire itself, but not for the whole layout.
        whole = [rules for rules, layers in devices.calls if layers is rules.layers]
        self.assertFalse(whole)
        self.like_new()


main(EditCost)
