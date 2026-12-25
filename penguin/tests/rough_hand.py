# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw like a person who sees KLayout for the first time.

Every point is missed by up to 3 pixels, the pointer wanders on its way, and all input goes through
Qt's own path for the mouse and the keys. The settings are those of a fresh start. A step that was
refused, or that broke a rule, is done once more with a careful hand, and only then it has to work.
The hand is random with a fixed seed, so a run can be repeated. The input is synthetic and offscreen.
"""
from collections import Counter
import os
import random

import pya
from penguin import editor, landmarks, overlap, placement, schematic
import real_keys
from circuit_drawing import Drawing, app, panel, qt, window

D = pya.DPoint


class RoughHand(Drawing):
    settings = ()  # Nothing is set for the user.
    seed = int(os.environ.get("PENGUIN_SEED", 1))
    miss = 3  # Pixels
    # What a device has until its gate is wired says nothing about the drawing.
    UNFINISHED = ("OPEN", "GA.CO", "GC.ANT", "GA.BG")

    def setUp(self):
        self.random, self.last = random.Random(self.seed), None
        self.count = Counter()
        super().setUp()
        self.assertEqual(panel.mode.currentText, "While drawing")
        window.activateWindow()
        self.pause()
        self.canvas.setFocus()
        self.addCleanup(lambda: print("Hand", self.example, "seed", self.seed, dict(self.count), flush=True))

    # Pointer and keys

    def aim(self, x, y, miss=None):
        miss = self.miss if miss is None else miss
        pixel = landmarks.pixel_size(panel.require())
        return tuple(v + self.random.randint(-miss, miss) * pixel for v in (x, y))

    def wander(self, x, y, held=qt.NoButton):
        pixel = landmarks.pixel_size(panel.require())
        a = self.last or D(x + 60 * pixel, y - 40 * pixel)
        for i in range(1, 7):
            p = [u + (v - u) * i / 7 + self.random.uniform(-2, 2) * pixel for u, v in ((a.x, x), (a.y, y))]
            try:
                self.send(pya.QEvent.MouseMove, *p, held=held)
            except AssertionError:
                pass  # The way may leave the canvas.
        self.send(pya.QEvent.MouseMove, x, y, held=held)
        self.last = D(x, y)

    def tap(self, p, miss=None):
        """Click near this point. False if the click was refused."""
        x, y = self.aim(*((p.x, p.y) if isinstance(p, D) else p), miss)
        self.wander(x, y)
        self.pause(.03)
        panel.require().guard.vetoed = False
        self.count["clicks"] += 1
        self.send(pya.QEvent.MouseButtonPress, x, y, qt.LeftButton, qt.LeftButton)
        self.send(pya.QEvent.MouseButtonRelease, x, y, qt.LeftButton)
        return self.accepted(tap=[round(x, 3), round(y, 3)])

    def accepted(self, **fields):
        refused = panel.ed is not None and panel.ed.guard.vetoed
        self.record(**fields, refused=refused)
        if refused:
            self.count["refused"] += 1
            print("Refused", fields, panel.status.text.replace("\n", " ")[:200], flush=True)
            self.shot("refused")
        return not refused

    def press_key(self, key, mods=0):
        real_keys.press(key, mods)
        self.pause()

    def escape(self):
        self.press_key(qt.Key_Escape)

    def tool(self, name, layer=None, width=None):
        self.last = None
        super().tool(name, layer, width)
        self.pause(.05)

    # Drawing

    def attempt(self, draw):
        """Draw with the rough hand. If that failed or broke a rule, take it back and be careful."""
        history, revision = window.manager().transaction_for_undo(), self.revision
        rules = Counter(v.rule for v in panel.require().issues)
        done = draw(None)
        new = {v.rule for v in panel.require().issues if v.rule not in self.UNFINISHED}
        worse = [r for r in new if sum(v.rule == r for v in panel.require().issues) > rules[r]]
        self.count["steps"] += 1
        if done and not worse:
            return done
        self.count["again"] += 1
        print("Again", worse, history, flush=True)
        if self.revision != revision:
            self.undo()
            self.assertEqual(self.revision, revision)
        done = draw(0)
        self.assertTrue(done, panel.status.text)
        return done

    def wire(self, *points, layer="M1"):
        """Points are clicked, and Enter ends the wire. "V" is the key for a via at the next point."""
        def draw(miss):
            self.tool("path", layer)
            before = self.revision
            for p in points:
                if isinstance(p, str):
                    self.press_key(p)
                elif not self.tap(p, miss):
                    self.escape()
                    self.ready()
                    return False
            panel.require().guard.vetoed = False
            self.press_key(qt.Key_Return)
            done = self.accepted(key="Enter")
            self.ready()
            if self.revision == before:
                self.escape()
                return False
            return done
        return self.attempt(draw)

    def rect(self, a, b, layer="M1"):
        def draw(miss):
            self.tool("box", layer)
            before = self.revision
            done = self.tap(a, miss) and self.tap(b, miss)
            self.ready()
            if self.revision == before:
                self.escape()
                return False
            return done
        return self.attempt(draw)

    def cell(self, kind, x, y):
        """Type the name of the cell into Tool Options and click. Returns where the cell is."""
        def draw(miss):
            self.tool("instance")
            field = lambda name: next(w for w in app.allWidgets() if w.isVisible() and w.objectName == name)
            library = field("lib_cbx")
            library.currentIndex = next(i for i in range(library.count)
                                        if library.itemText(i).startswith(editor.PROCESS.name))
            self.pause()
            name = field("cell_le")
            name.setFocus()
            name.selectAll()
            name.insert(kind)
            self.pause()
            self.press_key(qt.Key_Return)
            self.canvas.setFocus()
            before, had = self.revision, self.cells()
            self.tap((x, y), miss)
            self.escape()
            self.ready()
            if self.revision == before:
                return None
            (_, place), = (self.cells() - had).elements()
            return D(*place)
        return self.attempt(draw)

    def cells(self):
        return Counter((i.cell.name, (i.dtrans.disp.x, i.dtrans.disp.y)) for i in self.top.each_inst())

    # Devices

    def unit(self, name):
        ed = panel.require()
        uid = next(u for u, n, _ in placement.entries(ed.top, ed.project) if n == name)
        return schematic._instances(ed.top, ed.project)[uid]

    def carry(self, **targets):
        """Place > Pick up, then a click for each unit. A target is x, y and the keys R and F."""
        panel.buttons["Place"].click()
        self.pause()
        dialog = panel.placement
        for i, name in enumerate(targets):
            item = dialog.units.item(next(i for i, row in enumerate(dialog.rows) if row[1] == name))
            row = dialog.units.visualItemRect(item).center()
            self.press(dialog.units.viewport, row.x, row.y, qt.ControlModifier if i else qt.NoModifier)
        dialog.pick.click()
        self.pause()
        window.activateWindow()  # Offscreen no window manager does it.
        self.pause(.05)
        pick = dialog.pickup
        for name, (x, y, *keys) in targets.items():
            self.assertTrue(pick.active, panel.status.text)
            self.assertEqual(pick.names[pick.queue[pick.index][0]], name)
            # KLayout grips the unit at the point of its box nearest to the pointer.
            inst, pointer = self.unit(name), panel.tracking.pointer
            box, origin = inst.dbbox(), inst.dtrans.disp
            offset = pya.DVector(origin.x - min(max(pointer.x, box.left), box.right),
                                 origin.y - min(max(pointer.y, box.bottom), box.top))
            for key in keys:
                self.press_key(key)
                offset = (pya.DTrans.R90 if key == "R" else pya.DTrans.M90) * offset
            self.assertTrue(self.tap((x - offset.x, y - offset.y)), panel.status.text)
        self.assertFalse(pick.active, panel.status.text)
        self.ready()

    def drag(self, p, dx, dy, miss=None):
        """Click with Select, then drag what is under the pointer."""
        before = self.revision
        self.tool("select")
        self.escape()
        self.tap(p, 0)
        self.send(pya.QEvent.MouseButtonPress, p.x, p.y, qt.LeftButton, qt.LeftButton)
        x, y = self.aim(p.x + dx, p.y + dy, miss)
        self.wander(x, y, held=qt.LeftButton)
        self.pause(.05)
        self.send(pya.QEvent.MouseButtonRelease, x, y, qt.LeftButton)
        self.ready()
        self.assertNotEqual(self.revision, before, panel.status.text)

    def shift(self, name, dx, dy, grab=None, miss=None):
        """Drag a unit. KLayout starts a drag after five pixels, so nobody would do a shorter one."""
        if max(abs(dx), abs(dy)) > 6 * landmarks.pixel_size(panel.require()):
            self.drag(grab or self.unit(name).dbbox().center(), dx, dy, miss)

    def beside(self, name, left):
        """Bring this unit next to the other one, at the same height."""
        a, b = self.unit(left), self.unit(name)
        self.shift(name, a.dbbox().right + 1.4 - b.dbbox().left, a.dtrans.disp.y - b.dtrans.disp.y)

    def ports(self, **targets):
        for name, (x, y) in targets.items():
            old = self.at("port." + name)
            self.drag(old, x - old.x, y - old.y)

    # Rework

    def wipe(self, *points):
        """Click each old wire and press Delete."""
        for p in points:
            before = self.revision
            self.tool("select")
            self.escape()
            self.tap(p, 1)
            self.choose_wire()
            self.assertEqual([o.is_cell_inst() for o in self.view.each_object_selected()], [False], p)
            self.press_key(qt.Key_Delete)
            self.ready()
            self.assertNotEqual(self.revision, before, panel.status.text)

    def choose_wire(self):
        """The list of what overlaps at the click takes the next input. Take the first wire in it."""
        self.pause(.6)
        menu = overlap.picker.menu
        if menu is None or not menu.isVisible():
            return
        actions = overlap.picker.actions
        names = [a.text for a in actions]
        print("List", names, flush=True)
        actions[next(i for i, n in enumerate(names) if not any(s in n for s in ("fet", "cont", "素子")))].trigger()
        menu.close()
        self.pause()

    def undo(self, times=1):
        for _ in range(times):
            self.press_key("Z", real_keys.CONTROL)
            self.ready()

    def redo(self, times=1):
        for _ in range(times):
            self.press_key("Z", real_keys.CONTROL | real_keys.SHIFT)
            self.ready()
