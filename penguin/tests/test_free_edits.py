# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""Real clicks in the default mode: every edit of something that exists passes.

The selection is made with the pointer as well, and the targets are arbitrary.
Choosing an object in the program and a place known to be legal hid that almost
every edit was refused (issue #292).
"""
from collections import OrderedDict
from pathlib import Path
import os
import statistics
import sys
import time
import unittest

import pya

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import test_keep_connected as wired
from penguin import editor, explain_layout, open_edits, passing, placement, rebuild, stock_preview, streams, tech, ui, verify
from test_stock_gui import B, P, R, settle, window

dock = wired.dock


class FreeEdits(unittest.TestCase):
    mouse, mode, key, command = (getattr(wired.KeepConnected, n) for n in ("mouse", "mode", "key", "command"))
    fixture, show_all, unit, region = (getattr(wired.KeepConnected, n)
                                       for n in ("fixture", "show_all", "unit", "region"))
    setUpClass = wired.KeepConnected.__dict__["setUpClass"]

    def start(self, case="nand", route=True):
        self.fixture(case, route)
        dock.mode.currentText = editor.WHILE_DRAWING
        self.assertTrue(self.ed.free and self.ed.protect)
        dock.tick()
        self.start_revision = self.revision()

    def rest(self):
        self.view.cancel()
        settle()
        dock.tick()

    def revision(self):
        return verify.revision(self.ed.top)

    def act(self, action, x, y, dx=0, dy=0):
        """One edit from the click that selects to the click that places it."""
        self.view.clear_object_selection()
        self.rest()
        before = self.revision()
        devices = sorted(str(i) for i in self.ed.placement)
        begun = time.perf_counter()
        if action == "delete":
            self.mode("select")
            self.mouse(x, y)
            self.command("cm_delete")
        else:
            self.mode(action)
            self.mouse(x, y)
            self.mouse(x + dx, y + dy, click=False)
            self.hover = time.perf_counter()
            self.mouse(x + dx, y + dy)
        passed = self.revision() != before
        self.rest()
        self.moved = devices != sorted(str(i) for i in self.ed.placement)
        self.assertTrue(dock.ed is self.ed and not self.ed.dirty, dock.status.text)
        return passed, before, time.perf_counter() - begun

    def objects(self):
        """Every device and every shape of the metals, as the user sees them."""
        ly, top = self.ed.top.layout(), self.ed.top
        units = {name: inst.dtrans.disp for _, name, inst in placement.entries(top, self.ed.project)}
        return units, {k: [s.dbbox() for s in top.shapes(ly.find_layer(*editor.LAYERS[k])).each()]
                       for k in ("M1", "M2")}

    def travel(self, action, target, old, asked):
        """How far the grabbed object really went, or None if it is still there."""
        units, shapes = self.objects()
        if isinstance(target, str):
            others = [n for n in units if n != target and units[n] != old[0][n]]
            return None if others else units[target] - old[0][target]
        layer, box, path = target
        if box in shapes[layer]:
            return None
        upright, found = box.height() > box.width(), []
        for b in shapes[layer]:
            if b in old[1][layer]:
                continue
            if action == "move":
                if abs(b.width() - box.width()) + abs(b.height() - box.height()) < .001:
                    found.append(b.center() - box.center())
            elif upright and (path or abs(b.left - box.left) < .001):
                found.append(pya.DVector(b.right - box.right, 0))
            elif not upright and (path or abs(b.bottom - box.bottom) < .001):
                found.append(pya.DVector(0, b.top - box.top))
        return min(found, key=lambda v: (v - asked).length(), default=None)

    def undo(self, before):
        for _ in range(4):
            if self.revision() == before:
                break
            self.command("cm_undo")
            dock.tick()
        self.assertEqual(self.revision(), before, dock.status.text)

    def grip(self, name):
        """Where a click takes this device, not a wire that crosses it."""
        b = self.unit(name).bbox().to_dtype(self.ed.dbu)
        wanted = self.unit(name)
        self.mode("select")
        for i in range(1, 8):
            for j in (3, 4, 2, 5, 1, 6):
                p = pya.DPoint(b.left + b.width() * j / 7, b.bottom + b.height() * i / 8)
                self.view.clear_object_selection()
                self.mouse(p.x, p.y)
                found = list(self.view.each_object_selected())
                if len(found) == 1 and found[0].is_cell_inst() and found[0].inst() == wanted:
                    self.view.clear_object_selection()
                    return p
        self.fail(f"No click takes {name}")

    def hold(self, target):
        """Where a click takes this wire, not another object that crosses it."""
        layer, b, _ = target
        self.mode("select")
        for part in (1/2, 1/3, 2/3, 1/4, 3/4, 1/6, 5/6):
            p = b.center()
            if b.height() > b.width():
                p.y = b.bottom + b.height() * part
            else:
                p.x = b.left + b.width() * part
            self.view.clear_object_selection()
            self.mouse(p.x, p.y)
            found = [(o.layer, o.shape.dbbox()) for o in self.view.each_object_selected() if not o.is_cell_inst()]
            self.view.clear_object_selection()
            if found == [(self.ed.top.layout().find_layer(*editor.LAYERS[layer]), b)]:
                return p
            print("CLICK at", p, "aimed at", layer, b, "took", *map(str, found))
        self.fail(f"No click takes {target}")

    def clear_edge(self, target):
        """A point on the right or top edge that is no pixel away from the edge of another wire."""
        layer, b, _ = target
        others = pya.Edges()
        for k in ("M1", "M2"):
            index = self.ed.top.layout().find_layer(*editor.LAYERS[k])
            for s in self.ed.top.shapes(index).each():
                if (k, s.dbbox()) != (layer, b):
                    others += pya.Edges(s.polygon)
        for part in (1/2, 1/3, 2/3, 1/4, 3/4, 1/6, 5/6):
            p = (pya.DPoint(b.right, b.bottom + b.height() * part) if b.height() > b.width()
                 else pya.DPoint(b.left + b.width() * part, b.top))
            q = p.to_itype(self.ed.dbu)
            if others.interacting(R(pya.Box(q, q).enlarged(1000))).is_empty():
                return p
        self.fail(f"No clear edge of {target}")

    def spots(self):
        dbu = self.ed.dbu
        for _, name, _ in placement.entries(self.ed.top, self.ed.project):
            if name.startswith("M"):
                at = self.grip(name)
                for d in ((2, 0), (0, -5), (0, -20), (10, -40)):
                    yield "device", "move", at, d, name
                yield "device", "delete", at, (0, 0), name
        ly, wires = self.ed.top.layout(), []
        for layer in ("M1", "M2"):
            for s in self.ed.top.shapes(ly.find_layer(*editor.LAYERS[layer])).each():
                b = s.dbbox()
                if max(b.width(), b.height()) > 12:
                    wires.append((layer, b, s.is_path()))
        for target in wires[::3]:
            _, b, path = target
            at = self.hold(target)
            near = (2, 0) if b.height() > b.width() else (0, 2)
            far = (30, 0) if b.height() > b.width() else (0, 30)
            for d in (near, (60, -60)):
                yield "wire", "move", at, d, target
            # Partial takes the centre line of a Path, but only an edge of a Polygon.
            edge = b.center() if path else self.clear_edge(target)
            for d in (near, far):
                yield "wire", "partial", edge, d, target
            yield "wire", "delete", at, (0, 0), target

    def test_every_click_edit_passes(self):
        self.start()
        rate, refused, times, errors = OrderedDict(), [], [], []
        reach = 1  # µm: one grid step of 0.5 and a short snap.
        for kind, action, at, (dx, dy), target in list(self.spots()):
            key = kind, action, "near" if max(abs(dx), abs(dy)) <= 5 else "far"
            old, asked = self.objects(), pya.DVector(dx, dy)
            passed, before, seconds = self.act(action, at.x, at.y, dx, dy)
            if action != "delete":
                # A new revision is not enough. Picking an object up and
                # putting it down on the grid changes the layout as well.
                went = self.travel(action, target, old, asked)
                error = (went - asked).length() if went is not None else 1e9
                errors.append((error, *key, str(at), str(asked), str(went)))
                passed = passed and error <= reach
            elif kind == "wire":
                passed = passed and target[1] not in self.objects()[1][target[0]]
            count = rate.setdefault(key, [0, 0])
            passed = passed and (kind == "device") == self.moved
            count[0] += passed
            count[1] += 1
            times.append(seconds)
            if not passed:
                refused.append((key, str(at), dx, dy, dock.status.text))
            self.undo(before)
        for key, (n, total) in rate.items():
            print("PASSED", *key, f"{n}/{total}")
        print(f"SECONDS median {statistics.median(times):.3f} max {max(times):.3f}")
        print(f"FURTHEST FROM REQUEST (allowed {reach} µm)", *map(str, sorted(errors)[-4:]), sep="\n  ")
        self.assertFalse(refused)
        self.assertGreater(sum(n for n, _ in rate.values()), 60)

    def boxes(self):
        return dock.passing.frames

    def shorts(self):
        return {v.nets for v in self.ed.issues if v.rule == "SHORT"}

    def onto(self, name, other):
        """Drop one device on another. Its wires cannot follow there."""
        a, d = self.grip(name), self.unit(other).bbox().center() - self.unit(name).bbox().center()
        passed, before, _ = self.act("move", a.x, a.y, d.x * self.ed.dbu + 1, d.y * self.ed.dbu)
        self.assertTrue(passed, dock.status.text)
        return before

    def draw_box(self, layer, x, y, w=4, h=4):
        info = pya.LayerInfo(*editor.LAYERS[layer])
        it = self.view.begin_layers()
        while not it.at_end():
            if it.current().source_layer == info.layer and it.current().source_datatype == info.datatype:
                self.view.current_layer = it
                break
            it.next()
        before = self.revision()
        self.mode("box")
        self.mouse(x, y)
        self.mouse(x + w, y + h, click=False)
        self.mouse(x + w, y + h)
        passed = self.revision() != before
        self.rest()
        return passed

    def test_starts_in_this_mode_and_takes_whole_devices(self):
        self.assertEqual(editor.default_mode(), editor.WHILE_DRAWING)
        app = pya.Application.instance()
        self.assertEqual(app.get_config("edit-top-level-selection"), "true")
        # An older settings file has the KLayout default and no marker.
        app.set_config("penguin-whole-devices", "")
        app.set_config("edit-top-level-selection", "false")
        ui.select_whole_devices()
        self.assertEqual(app.get_config("edit-top-level-selection"), "true")
        # Later the choice made in KLayout's setup stays.
        app.set_config("edit-top-level-selection", "false")
        ui.select_whole_devices()
        self.assertEqual(app.get_config("edit-top-level-selection"), "false")
        app.set_config("edit-top-level-selection", "true")

    def test_marks_of_the_last_edit(self):
        """What an edit broke has one thin frame per place until the next action. The checks keep all."""
        self.start()
        self.assertFalse(self.boxes())
        a, b = self.grip("M1"), self.unit("M2").bbox().center() - self.unit("M1").bbox().center()
        to = a.x + b.x * self.ed.dbu + 1, a.y + b.y * self.ed.dbu
        before = self.revision()
        self.mode("move")
        self.mouse(a.x, a.y)
        self.mouse(*to, click=False)
        hooks = stock_preview.hooks
        self.assertFalse(self.boxes() or hooks.markers or dock.focus or dock.notice.text)
        self.mouse(*to)
        dock.tick()
        self.assertNotEqual(self.revision(), before)
        self.assertTrue(self.shorts() and self.boxes(), dock.status.text)
        self.assertEqual(dock.notice.text, "")
        self.assertGreater(len(open_edits.troubles(self.ed)), 20)
        self.assertLessEqual(len(self.boxes()), 5)
        self.view.save_image(os.path.join(os.environ.get("PENGUIN_RESULTS", self.folder), "short.png"), 1200, 900)
        # Looking around keeps them.
        frames = list(self.boxes())
        self.view.zoom_in()
        self.view.pan_left()
        self.mode("select")
        self.mouse(to[0] + 3, to[1] + 3, click=False)
        self.mouse(*to)
        dock.tick()
        self.assertEqual(self.boxes(), frames)
        self.show_all()
        after = self.revision()
        # Undo removes them, and Redo does not bring them back. The violations are there.
        self.undo(before)
        self.assertFalse(self.boxes() or self.shorts())
        self.command("cm_redo")
        dock.tick()
        self.assertEqual(self.revision(), after)
        self.assertTrue(self.shorts() and open_edits.troubles(self.ed))
        self.assertFalse(self.boxes() or dock.notice.text)
        self.assertGreater(dock.issues.count, 20)
        # The official verification reports what no mark shows any more.
        report = verify.run(self.ed.top, self.ed.project, self.folder)
        self.assertTrue(report["drc_count"])
        self.assertFalse(report["lvs_match"])

    def test_marks_end_with_esc_and_the_next_edit(self):
        self.start()
        self.onto("M1", "M2")
        # The helper ends with a cancel, which is no key.
        self.assertTrue(self.boxes())
        self.key(pya.Qt.Key_Escape)
        self.assertFalse(self.boxes())
        self.undo(self.start_revision)
        self.onto("M1", "M2")
        self.assertTrue(self.boxes())
        at = self.grip("M2")
        self.mode("move")
        self.mouse(at.x, at.y)
        self.assertFalse(self.boxes())

    def test_old_violations_are_not_new(self):
        """A device that carries its violation along breaks nothing new."""
        self.start(route=False)
        self.onto("M1", "M2")
        pair = [f for f in open_edits.troubles(self.ed) if f.rule != "SHORT"]
        self.assertTrue(pair and self.boxes())
        top = self.ed.top.bbox().to_dtype(self.ed.dbu)
        self.assertTrue(self.draw_box("M1", top.right + 5, top.bottom), dock.status.text)
        self.assertFalse(self.boxes())
        self.assertGreaterEqual(len(open_edits.troubles(self.ed)), len(pair))

    def test_what_counts_as_new(self):
        def fault(box, rule="M1.S1", nets=("A", "B"), layer="M1"):
            return tech.Violation(rule, rule, layer, B(*box), nets)
        old = fault((0, 0, 10, 100))
        for now, new in ((fault((0, 0, 10, 100)), 0),       # Untouched.
                         (fault((0, 20, 5, 300)), 0),       # Another shape and a smaller gap.
                         (fault((900, 0, 1000, 10)), 0),    # Carried along and turned.
                         (fault((900, 0, 950, 10)), 1),     # Elsewhere, and not the same.
                         (fault((0, 0, 10, 100), nets=("A", "C")), 1),
                         (fault((0, 0, 10, 100), rule="M1.W1"), 1),
                         (fault((0, 0, 10, 100), layer="M2"), 1)):
            self.assertEqual(len(passing.fresh([old], [now])), new, now)
        # One old violation accounts for one. The exact one goes first.
        twin = fault((500, 0, 510, 100))
        self.assertEqual(passing.fresh([old], [twin, old]), [twin])
        self.assertEqual(passing.fresh([], [old]), [old])

    def test_drawing_is_still_checked_next_to_old_violations(self):
        self.start()
        self.onto("M1", "M2")
        top = self.ed.top.bbox().to_dtype(self.ed.dbu)
        self.assertTrue(self.draw_box("M1", top.right + 5, top.bottom), dock.status.text)
        self.assertFalse(self.boxes())
        # Too close to the new box.
        known = len(open_edits.troubles(self.ed))
        self.draw_box("M1", top.right + 9.5, top.bottom)
        self.assertEqual(len(open_edits.troubles(self.ed)), known, dock.status.text)
        # A box across everything joins more nets than before.
        box = self.ed.top.bbox().to_dtype(self.ed.dbu)
        # With Smart snap it stops in front of the first of them (#294).
        dock.snap.checked = False
        self.addCleanup(setattr, dock.snap, "checked", True)
        self.assertFalse(self.draw_box("M1", box.left - 2, box.bottom - 2, box.width() + 4, box.height() + 4))

    def test_drawing_on_a_shorted_wire(self):
        self.start()
        ly = self.ed.top.layout()
        bars = sorted((s.dbbox() for s in self.ed.top.shapes(ly.find_layer(*editor.LAYERS["M1"])).each()
                       if s.dbbox().height() > 12), key=lambda b: b.left)
        a, b = bars[:2]
        passed, _, _ = self.act("move", a.center().x, a.center().y + 5, b.left - a.left, 0)
        self.assertTrue(passed and self.shorts(), dock.status.text)
        # The mark is where the two wires meet, not around both nets.
        self.assertLess(min(m.polygon.bbox().width() for m in self.boxes()), 2 * b.width())
        marks, shorts = len(open_edits.troubles(self.ed)), self.shorts()
        w = round(b.width() * 2) / 2
        self.assertTrue(self.draw_box("M1", b.left, b.bottom + 2, w, -8), dock.status.text)
        self.assertEqual((len(open_edits.troubles(self.ed)), self.shorts()), (marks, shorts), dock.status.text)
        # Joining a third net is a new short.
        third = bars[2]
        self.assertFalse(self.draw_box("M1", b.left, b.bottom + 10, third.right - b.left, 4), dock.status.text)

    def test_work_goes_on_without_a_device(self):
        self.start()
        at = self.grip("M1")
        passed, before, _ = self.act("delete", at.x, at.y)
        self.assertTrue(passed, dock.status.text)
        self.assertTrue(hasattr(self.ed.base, "device_fault") and self.boxes(), dock.status.text)
        at = self.grip("M2")
        self.assertTrue(self.act("move", at.x, at.y, 2, 0)[0])
        top = self.ed.top.bbox().to_dtype(self.ed.dbu)
        self.assertTrue(self.draw_box("M1", top.right + 5, top.bottom), dock.status.text)
        state = self.revision()
        self.undo(before)
        self.assertFalse(hasattr(self.ed.base, "device_fault"))
        for _ in range(6):
            if self.revision() == state:
                break
            self.command("cm_redo")
            dock.tick()
        self.assertEqual(self.revision(), state)
        report = verify.run(self.ed.top, self.ed.project, self.folder)
        self.assertFalse(report["lvs_match"])
        path = Path(self.folder) / "missing.gds"
        streams.export(self.ed, path)
        self.assertTrue(path.exists() and streams.sidecar(path).exists())
        window.load_layout(str(path), 1)
        self.addCleanup(window.close_current_view)
        dock.attach()
        dock.tick()
        self.assertIsNot(dock.ed, self.ed)
        self.assertTrue(hasattr(dock.ed.base, "device_fault"), dock.status.text)
        # The result screen can put the device back.
        fix = explain_layout.Terminals(dock.ed.top, dock.ed.project).faults[0].key
        rebuild.place(dock.ed, fix)
        dock.tick()
        self.assertFalse(hasattr(dock.ed.base, "device_fault"), dock.status.text)

    def test_paste_and_rotate(self):
        self.start()
        at, other = self.grip("M1"), self.grip("M2")
        for symbol in ("cm_sel_rot_cw", "cm_sel_flip_x"):
            self.mode("select")
            self.view.clear_object_selection()
            self.mouse(at.x, at.y)
            before = self.revision()
            self.command(symbol)
            passed = self.revision() != before
            dock.tick()
            self.assertTrue(passed, symbol + dock.status.text)
            self.undo(before)
        self.view.clear_object_selection()
        self.mode("select")
        self.mouse(at.x, at.y)
        self.view.set_config("edit-hier-copy-mode", "0")  # No question in the way
        self.command("cm_copy")
        before = self.revision()
        self.command("cm_paste")
        passed = self.revision() != before
        self.show_all()  # Paste zooms to the new object.
        dock.tick()
        self.assertTrue(passed, dock.status.text)
        self.assertTrue(self.act("move", other.x, other.y, 3, 0)[0], dock.status.text)
        self.undo(before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FreeEdits)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Free edits failed")
