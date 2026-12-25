# SPDX-License-Identifier: GPL-3.0-or-later
"""Seeded native edits. PENGUIN_REPLAY points to a saved JSON scenario."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import mixed_restart
import test_stock_gui as gui
from test_stock_boolean import state

B, P, R = pya.Box, pya.Point, pya.Region
window, panel = gui.window, ui.panel
SEEDS = (49, 141, 93026)
RAILS = R(B(-10000, 65000, -6000, 75000)) + R(B(6000, 65000, 10000, 75000))


def generate(seed):
    rng = random.Random(seed)
    steps = [["partial", rng.randint(-6, -3)], ["paste", rng.randint(-2, 2)],
             ["erase", rng.randint(12, 13)], ["add", rng.randint(-21, -19)],
             ["child", rng.randint(3, 5)], ["slide", rng.randint(-2, 2)]]
    rng.shuffle(steps)
    steps.insert(rng.randint(2, 4), ["reload", 0])
    first = next(i for i, step in enumerate(steps) if step[0] == "slide") + 1
    steps.insert(rng.randint(first, len(steps)), ["bridge", rng.randint(-1, 1)])
    return steps + [["restore", 0], ["reload", 0]]


def shrink(steps, reproduces):
    """Delete whole user gestures, including their paired veto and history probes."""
    size = max(1, len(steps) // 2)
    while size:
        for i in range(len(steps)):
            trial = steps[:i] + steps[i + size:]
            if reproduces(trial):
                steps = trial
                break
        else:
            size //= 2
    return steps


def issues(items):
    return sorted((v.rule, v.layer, v.nets, str(v.box), v.message) for v in items)


class Mixed(unittest.TestCase):
    mouse, mode, command = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command
    select_left = gui.StockGui.select_left

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        panel.timer.stop()
        cls.addClassCleanup(panel.timer.start, 160)
        gui.results = Path(tempfile.mkdtemp(prefix="mixed-", dir=os.getenv("PENGUIN_RESULTS")))
        print("Mixed replay", gui.results, flush=True)

    def attach(self, path=None):
        cv = window.create_layout("TR-1um", 1)
        self.view = window.current_view()
        ly = cv.layout()
        if path:
            ly.read(str(path))
            self.top = ly.cell("TOP")
        else:
            self.top = ly.create_cell("TOP")
            child = ly.create_cell("LEAF")
            self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(0, 40000)))
            for name, region in self.model.items():
                if name == "LEAF[0]/C":
                    editor.put(child, "C", {"M1": region.moved(0, -40000)})
                else:
                    editor.put(self.top, name, {"M1": region})
        for name in ("V1", "M2"):
            ly.layer(*editor.LAYERS[name])
        cv.cell = self.top
        self.ed = panel.add_editor(self.view, self.top)
        panel.mode.currentText = "Enforce"
        panel.protected.checked = True
        panel.snap.checked = False
        self.view.add_missing_layers()
        self.view.zoom_box(pya.DBox(-25, -15, 25, 17))
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS["M1"]:
                self.view.current_layer = layer
                break
            layer.next()
        self.assertFalse(layer.at_end())
        self.view.set_config("edit-grid", "0.5")
        self.view.set_config("edit-snap-to-objects", "false")
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()

    def close(self):
        self.view.cancel()
        self.view.set_config("combine-mode", "add")
        window.close_current_view()
        panel.tick()

    def capture(self, stage):
        manager = window.manager()
        history = (manager.has_undo(), manager.transaction_for_undo(),
                   manager.has_redo(), manager.transaction_for_redo())
        selection = sorted((s.layer, str(s.shape), str(s.trans())) for s in self.view.object_selection)
        data = state(self.top), selection, history
        gui.record(seed=self.seed, step=self.step, stage=stage, data=data)
        return data

    def verify(self, stage):
        self.stage = stage
        self.site = None
        raw = self.capture("raw " + stage)
        panel.tick()
        self.assertFalse(self.view.is_transacting())
        self.assertFalse(self.ed.dirty)
        self.assertTrue(self.ed.protect)
        self.assertEqual(self.ed.mode, "Enforce")
        live = self.ed.base
        full = editor.snapshot(self.top, None)
        report = issues(full.report(True))
        for result in (live, full):
            self.assertEqual({a.net for a in result.anchors}, set(self.model))
        self.assertEqual(issues(self.ed.issues), report)
        self.assertEqual(issues(live.report(True)), report)
        # Independently track intended metal in top coordinates, including
        # untagged extensions, transformed child and the two rails.
        opens = []
        total = R()
        for name, metal in self.model.items():
            total += metal
            if metal.merged().count() > 1 and not (name == "GND" and self.bridge is not None):
                opens.append(name)
            for result in (live, full):
                actual = result.region(name, "M1")
                self.assertTrue((actual ^ metal).is_empty(), (name, str(metal), str(actual)))
        upper, cuts = R(), R()
        if self.bridge is not None:
            y = 70000 + self.bridge * 500
            upper = R(B(-9700, y - 3150, 9700, y + 3150))
            for x in (-8000, 8000):
                for dy in (-1450, 1450):
                    cuts.insert(B(x - 700, y + dy - 700, x + 700, y + dy + 700))
            for result in (live, full):
                self.assertTrue((result.region("GND", "M2") ^ upper).is_empty())
                self.assertEqual(result._cluster("M1", P(-8000, y)), result._cluster("M1", P(8000, y)))
        for layer, expected in (("V1", cuts), ("M2", upper)):
            index = self.top.layout().find_layer(*editor.LAYERS[layer])
            shapes = R(self.top.begin_shapes_rec(index))
            self.assertEqual(shapes.count(), expected.count())
            self.assertTrue((shapes ^ expected).is_empty())
        self.assertEqual(sorted(opens), sorted(v.nets[0] for v in full.report(True) if v.rule == "OPEN"))
        self.assertFalse([v for v in full.report(True) if v.rule != "OPEN"])
        self.assertTrue((total ^ R(self.top.begin_shapes_rec(self.layer))).is_empty())
        gui.record(seed=self.seed, step=self.step, stage=stage, report=report,
                   nets={k: str(v) for k, v in self.model.items()})
        for name in ("B", "LEAF[0]/C", "Y"):
            self.probe(live, full, name)
        self.site = None
        checked = self.capture(stage)
        self.assertEqual(checked, raw)
        return checked

    def probe(self, live, full, name):
        """Compare preview deltas with a separate DB at three changing sites."""
        target = self.model[name].bbox()
        space = live.rules["M1"].space
        for gap, rule in ((space, None), (space - 100, "M1.S1"), (-1000, "SHORT")):
            self.site = name, gap
            if name == "B":
                candidate = B(target.right + gap, -1000, target.right + 6000, 1000)
            else:
                x = target.center().x
                candidate = B(x - 1000, target.top + gap, x + 1000, target.top + 6000)
            adds = {"M1": R(candidate)}
            preview = live.check("TEST", adds, True)
            copy = editor._trial_layout(self.top)
            trial = copy.cell("TOP")
            editor.put(trial, "TEST", adds)
            fresh = editor.snapshot(trial, None)
            delta = [v for v in fresh.report(True) if v not in full.report(True)]
            gui.record(seed=self.seed, step=self.step, stage=self.stage, net=name, gap=gap,
                       incremental=issues(preview), full=issues(delta))
            self.assertEqual([v.rule for v in delta], [rule] if rule else [])
            self.assertEqual([v.rule for v in preview], [rule] if rule else [])
            if rule == "SHORT":
                # Full report spans the two anchors. Preview marks the
                # actual overlap. Check each location against its own contract.
                self.assertEqual(delta[0].nets, tuple(sorted((name, "TEST"))))
                self.assertEqual(delta[0].box, B(target.p1, candidate.p1))
                self.assertEqual(preview[0].nets, delta[0].nets)
                self.assertEqual(preview[0].box, candidate & target)
            else:
                self.assertEqual(issues(preview), issues(delta))

    @property
    def layer(self):
        return self.top.layout().find_layer(*editor.LAYERS["M1"])

    def bridge_edit(self, offset, fault):
        # Span both islands over the Y crossing. The two pairs of adjacent
        # cuts use the adapter pitch. The model above uses fixture dimensions.
        y = 70000 + 500 * offset
        live = self.ed.base
        pitch = live.rules["V1"].width + live.rules["V1"].space
        parts = {layer: R() for layer in ("M1", "M2", "V1")}
        for x in (-8000, 8000):
            for dy in (-pitch // 2, pitch // 2):
                via = live.via(P(x, y + dy))
                if fault == "spacing" and x < 0 and dy > 0:
                    via["V1"] = via["V1"].moved(0, -100)
                for layer, region in via.items():
                    parts[layer] += region
        parts["M2"] = R(parts["M2"].bbox())
        if fault == "short":
            parts["V1"] += live.via(P(self.model["Y"].bbox().center().x, y))["V1"]
        preview = live.check("GND", parts, True)
        trial = editor._trial_layout(self.top)
        clone = trial.cell("TOP")
        editor.put(clone, "GND", parts)
        fresh = editor.snapshot(clone, None)
        self.assertIn("GND", [v.nets[0] for v in live.report(True) if v.rule == "OPEN"])
        self.assertNotIn("GND", [v.nets[0] for v in fresh.report(True) if v.rule == "OPEN"])
        delta = [v for v in fresh.report(True) if v.rule != "OPEN"]
        gui.record(seed=self.seed, step=self.step, candidate=fault or "legal",
                   incremental=issues(preview), full=issues(delta))
        expected = {"short": ["SHORT"], "spacing": ["V1.S1"], None: []}[fault]
        self.assertEqual([v.rule for v in delta], expected, issues(delta))
        self.assertEqual([v.rule for v in preview], expected, issues(preview))
        if fault == "short":
            self.assertEqual(preview[0].nets, ("GND", "Y"))
            self.assertEqual(delta[0].nets, preview[0].nets)
            self.assertEqual(preview[0].layer, "V1")
            center = P(self.model["Y"].bbox().center().x, y)
            self.assertEqual(preview[0].box, B(center, center).enlarged(700))
        else:
            self.assertEqual(issues(preview), issues(delta))
        self.view.transaction("GND bridge")
        editor.put(self.top, "GND", parts)
        self.view.commit()

    def gesture(self, op, x, bad):
        self.view.cancel()
        self.view.clear_object_selection()
        self.ed.rejected = ""
        self.ed.guard.vetoed = False
        if op == "paste":
            self.select_left()
            self.command("cm_copy")
            self.mouse(-12, 0, click=False)
        before = self.capture("before")
        if op == "bridge":
            self.bridge_edit(x, bad or None)
        elif op == "partial":
            self.mode("partial")
            self.mouse(-9, 0)
            target = 10 if bad else x
            self.mouse(target, 0, click=False)
            faults = stock_preview.hooks.faults
            self.assertEqual([v.rule for v in faults], ["SHORT"] if bad else [])
            if bad:
                self.assertEqual(faults[0].nets, ("A", "B"))
                self.assertTrue(faults[0].box.touches(self.model["B"].bbox().enlarged(1)))
            self.mouse(target, 0)
        elif op == "paste":
            self.command("cm_paste_interactive")
            self.mouse(12 if bad else x, 0 if bad else 10, click=False)
            self.mouse(12 if bad else x, 0 if bad else 10)
        elif op in ("add", "erase"):
            self.view.set_config("combine-mode", "merge" if bad and op == "erase" else op)
            self.mode("box")
            if bad:
                self.mouse(-10, -1)
                self.mouse(10, 1)
            elif op == "erase":
                self.mouse(x, -3)
                self.mouse(16, 3)
            else:
                self.mouse(-14, -1)
                self.mouse(x, 1)
            self.view.set_config("combine-mode", "add")
        else:
            self.view.transaction(op)
            cell = self.top.layout().cell("LEAF") if op == "child" else self.top
            wire = next(s for s in cell.shapes(self.layer).each()
                        if editor.tag(s, editor.NET) == ("C" if op == "child" else "Y"))
            dest = 12 if bad else (-20 if op == "restore" else x)
            dy = -30000 if bad and op != "child" else 0
            wire.transform(pya.Trans(dest * 1000 - wire.bbox().center().x, dy))
            self.view.commit()
        gui.settle()
        return before

    def update_model(self, op, x):
        if op == "bridge":
            self.bridge = x
            return
        x *= 1000
        if op == "partial":
            self.model["A"] = self.model["A"] | R(B(-15000, -2000, x, 2000))
        elif op == "erase":
            self.model["B"] = R(B(9000, -2000, x, 2000))
        elif op == "paste":
            # Copy only the tagged rectangle. The mouse reference is
            # 3 um from its left side even after Partial extends the right.
            source = self.model["A"].bbox() & B(-15000, -2000, 0, 2000)
            pasted = B(x - 3000, 8000, x - 3000 + source.width(), 12000)
            self.model["A"] = self.model["A"] + R(pasted)
        elif op == "add":
            self.model["A"] = self.model["A"] | R(B(x, -1000, -14000, 1000))
        elif op == "child":
            self.model["LEAF[0]/C"] = R(B(x - 2000, 38000, x + 2000, 42000))
        else:
            if op == "restore":
                x = -20000
            self.model["Y"] = R(B(x - 1700, 60000, x + 1700, 80000))

    def run_steps(self, steps):
        self.bridge = None
        self.model = {k: R(B(*coords)) for k, coords in {
            "A": (-15000, -2000, -9000, 2000), "B": (9000, -2000, 15000, 2000),
            "LEAF[0]/C": (-14000, 38000, -10000, 42000), "D": (10000, 38000, 14000, 42000),
            "Y": (-21700, 60000, -18300, 80000)}.items()}
        self.model["GND"] = RAILS.dup()
        self.step = ["initial", 0]
        self.stage = "attach"
        self.site = None
        try:
            self.attach()
            self.verify("initial")
            for index, self.step in enumerate(steps):
                op, x = self.step
                self.assertIn(op, ("add", "erase", "paste", "partial", "child",
                                   "slide", "restore", "reload", "bridge"))
                if op == "reload":
                    self.stage = "reload"
                    self.capture("before")
                    path = gui.results / f"{self.seed}-{index}.oas"
                    self.top.layout().write(str(path))
                    self.close()
                    self.attach(path)
                    _, selected, history = self.verify("reloaded")
                    self.assertEqual((selected, history), ([], (False, "", False, "")))
                    continue
                if op == "bridge":
                    self.stage = "spacing"
                    before = self.gesture(op, x, "spacing")
                    self.assertTrue(self.ed.guard.vetoed, self.ed.rejected)
                    self.assertIn("V1.S1", self.ed.rejected)
                    self.assertEqual(self.verify("spacing rejected"), before)
                self.stage = "short"
                before = self.gesture(op, x, "short")
                reason = self.ed.rejected or panel.status.text
                gui.record(seed=self.seed, step=self.step, veto=reason)
                self.assertTrue(self.ed.guard.vetoed, reason)
                pair = {"bridge": "GND, Y", "child": "D, LEAF[0]/C", "slide": "D, Y", "restore": "D, Y"}
                self.assertIn("Short: " + pair.get(op, "A, B"), reason)
                self.assertEqual(self.verify("rejected"), before)
                self.stage = "legal"
                before = self.gesture(op, x, False)
                self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
                previous = self.model.copy(), self.bridge
                self.update_model(op, x)
                after = self.verify("accepted")
                self.assertNotEqual(before[0], after[0])
                self.assertTrue(after[2][0])
                self.assertFalse(after[2][2])
                self.assertEqual(len(after[1]), int(op == "paste"))
                if op == "paste":
                    self.assertEqual(self.view.object_selection[0].shape.bbox().center().y, 10000)
                self.view.cancel()
                self.capture("before undo")
                self.command("cm_undo")
                current = self.model, self.bridge
                self.model, self.bridge = previous
                undo = self.verify("undo")
                self.assertEqual(undo, (before[0], [], before[2][:2] + (True, after[2][1])))
                self.capture("before redo")
                self.command("cm_redo")
                self.model, self.bridge = current
                self.assertEqual(self.verify("redo"), (after[0], [], after[2]))
                if op == "bridge":
                    self.stage = "restart"
                    path = gui.results / f"{self.seed}-bridge.oas"
                    self.top.layout().write(str(path))
                    self.assertEqual(self.restart(path), mixed_restart.fingerprint(self.top))
        finally:
            if window.current_view():
                self.close()

    def restart(self, path):
        output = path.with_suffix(".restart.json")
        output.unlink(missing_ok=True)
        home = tempfile.mkdtemp(prefix="home-", dir=path.parent)
        env = dict(os.environ, PENGUIN_MIXED_INPUT=str(path), KLAYOUT_HOME=home)
        flags = ["-e", "-z", "-nc"] if path.name == "project.oas" else ["-b"]
        subprocess.run(["klayout", *flags, "-r", mixed_restart.__file__],
                       env=env, check=True, timeout=180)
        record = json.loads(output.read_text())
        self.assertNotEqual(record["pid"], os.getpid())
        return record["result"]

    def test_routed_signoff(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
        import examples
        root = gui.results / "routed"
        root.mkdir()
        spec = schematic.read(examples.make(root)["inv"])
        layout = pya.Layout()
        top = layout.create_cell(spec["cell"])
        schematic.apply(top, spec)
        channels.prepare(top, spec)
        channels.apply(top, spec, channels.plan(editor.snapshot(top, spec)))
        schematic.save(root / "project.json", spec, top)
        path = root / "project.oas"
        top.write(str(path))
        result = self.restart(path)
        self.assertEqual(result["lvs"], [True, False])
        print("Restart signoff", result, flush=True)

    def test_minimize(self):
        # A failure requiring two non-adjacent operations must keep both.
        steps = generate(93026)
        required = [step for step in steps if step[0] in ("partial", "paste")]
        self.assertEqual(shrink(steps, lambda seq: all(step in seq for step in required)), required)

    def test_mixed(self):
        replay = os.getenv("PENGUIN_REPLAY")
        seeds = map(int, os.environ["PENGUIN_SEEDS"].split(",")) if os.getenv("PENGUIN_SEEDS") else SEEDS
        cases = [json.loads(Path(replay).read_text())] if replay else [
            dict(seed=s, steps=generate(s)) for s in seeds]
        for case in cases:
            self.seed = int(case["seed"])
            path = gui.results / f"{self.seed}.json"
            path.write_text(json.dumps(case))
            try:
                self.run_steps(case["steps"])
            except Exception as error:
                def signature(exc):
                    tb = exc.__traceback__
                    while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
                        tb = tb.tb_next
                    return self.step, self.stage, self.site, type(exc), tb.tb_lineno
                target = signature(error)

                def reproduces(steps):
                    # Both actions need Y between the rails, where slide puts it.
                    names = [step[0] for step in steps]
                    if "slide" not in names and ("bridge" in names or "restore" in names):
                        return False
                    try:
                        self.run_steps(steps)
                    except Exception as exc:
                        return signature(exc) == target
                    return False
                print("Failure", target, error, flush=True)
                if not replay:
                    original = gui.results
                    gui.results = original / "minimization"
                    gui.results.mkdir(exist_ok=True)
                    try:
                        minimal = shrink(case["steps"], reproduces)
                    finally:
                        gui.results = original
                    path.with_suffix(".min.json").write_text(json.dumps(dict(seed=self.seed, steps=minimal)))
                raise
            print("Passed", case, flush=True)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Mixed)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Mixed replay failed")
