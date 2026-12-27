# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a finished package without a screen, the same way on every system.

    python3 smoke.py PROGRAM OUT

PROGRAM is the KLayout of the package, OUT a folder that does not exist yet. Any Python 3.8 starts the
package twice: once for the checks below, which run inside it, and once as a double click does. Both
runs get a new home folder and variables that would break a package which does not bring everything.

Without Python, these two commands do the same with a clean environment, and end with 0 if all is well:

    HOME=NEW_HOME QT_QPA_PLATFORM=offscreen PENGUIN_SMOKE=OUT PROGRAM -z -r smoke.py
    HOME=NEW_HOME QT_QPA_PLATFORM=offscreen PENGUIN_SMOKE=OUT PROGRAM -rm smoke.py
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE / "examples" / "INV_X1.gds"
NETLIST = EXAMPLE.with_suffix(".spice")


def hostile(out):
    """Another KLayout, Python, Ruby and Qt on the computer must not matter."""
    home, nowhere = out / "home", str(out / "nowhere")
    home.mkdir()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PENGUIN_", "KLAYOUT", "PYTHON", "PDK", "LD_", "DYLD_"))
           and k not in ("HOMEDRIVE", "HOMEPATH", "HOMESHARE")}
    env.update({name: nowhere for name in (
        "KLAYOUT_HOME", "KLAYOUT_PATH", "KLAYOUT_PYTHONPATH", "KLAYOUT_PYTHONHOME", "PYTHONHOME", "PYTHONPATH",
        "RUBYLIB", "GEM_HOME", "PDK_ROOT", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH")})
    env.update(HOME=str(home), USERPROFILE=str(home), PDK="sky130A", RUBYOPT="-rnowhere",
               QT_QPA_PLATFORM="offscreen", PENGUIN_SMOKE=str(out))
    if sys.platform.startswith("linux"):  # An own search path has to win over this one.
        fake = out / "fake"
        fake.mkdir()
        for name in ("libQt6Core.so.6", "libQt6Widgets.so.6", "libstdc++.so.6.0", "libklayout_db.so.0"):
            (fake / name).write_bytes(b"not a library")
        env["LD_LIBRARY_PATH"] = str(fake)
    return env


def drive(program, out):
    program, out = Path(program).resolve(strict=True), Path(out).resolve()
    out.mkdir(parents=True)
    env = hostile(out)
    good = True
    for name, args in (("checks", ["-z", "-r"]), ("start", ["-rm"])):
        log = out / f"{name}.log"
        with log.open("wb") as stream:
            try:
                code = subprocess.call([str(program), *args, str(HERE / "smoke.py")], env=env, cwd=str(out),
                                       stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, timeout=600)
            except subprocess.TimeoutExpired:
                code = "a timeout"
        try:
            result = json.loads((out / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            result = {}
        for step, (ok, note) in result.get("steps", {}).items():
            print("PASS" if ok else "FAIL", step, "-", note)
        if code or not result.get("ok"):
            good = False
            print(f"FAIL {name}: ended with {code}, see {log}")
            print(log.read_text(encoding="utf-8", errors="replace")[-2000:])
    made = sorted(p.name for p in (out / "home").iterdir())
    if ".klayout-penguin" not in made or {".klayout", "KLayout"} & set(made) or (out / "nowhere").exists():
        good = False
        print("FAIL settings: the home folder has", made)
    print("PASS" if good else "FAIL", "package", program)
    return 0 if good else 1


# From here on inside KLayout.

class Steps:
    def __init__(self, name):
        self.name, self.done = name, {}

    def run(self, step, action):
        try:
            self.done[step] = True, str(action() or "done")
        except Exception as exc:
            traceback.print_exc()
            self.done[step] = False, f"{type(exc).__name__}: {exc}"
        print("PASS" if self.done[step][0] else "FAIL", step, "-", self.done[step][1], flush=True)

    def end(self, out):
        ok = bool(self.done) and all(good for good, _ in self.done.values())
        (out / f"{self.name}.json").write_text(json.dumps(dict(ok=ok, steps=self.done), indent=1), encoding="utf-8")
        return ok


def expect(found, wanted, what):
    if found != wanted:
        raise AssertionError(f"{what}: {found!r} instead of {wanted!r}")


def started():
    """The panel, the process kit and the settings, all from the package."""
    import pya
    from penguin import programs, ui
    expect(ui.panel is not None, True, "Penguin panel")
    expect("TR-1um" in pya.Technology.technology_names(), True, "TR-1um in the technologies")
    library = pya.Library.library_by_name("TR-1um", "TR-1um") or pya.Library.library_by_name("TR-1um")
    expect(library.layout().pcell_id("fet_n") is not None, True, "Transistor of the library")
    where = "in a build tree"
    if sys.platform == "win32" and os.environ.get("PENGUIN_SMOKE"):
        expect(programs.packaged(), True, "Package bootstrap")
        expect(bool(programs.find_xschem()), False, "Test without Xschem")
    if programs.packaged():
        program = Path(os.environ["PENGUIN_KLAYOUT"])
        root = next(p for p in program.parents if p in HERE.parents)
        # Python itself, the process kit and the settings must not come from elsewhere.
        for what, path in (("Python", os.__file__), ("PDK", os.environ["PDK_ROOT"]), ("Penguin", ui.__file__)):
            expect(root in Path(path).resolve().parents, True, f"{what} in {root}, but {path}")
        if sys.platform == "win32":
            import _ctypes
            import msvcrt
            expect(root in Path(_ctypes.__file__).resolve().parents, True, "Bundled ctypes")
            expect(hasattr(msvcrt, "locking"), True, "Windows file locks")
            expect(Path(os.environ["PDK_ROOT"]).resolve(), HERE.parents[1] / "pdk", "Bundled TR-1um")
        expect(pya.MainWindow.instance().initial_technology, "TR-1um", "First technology")
        where = (HERE.parents[1] / "VERSION").read_text(encoding="utf-8").splitlines()[0]
    return f"{where}, {pya.Application.instance().version()}, Python {sys.version.split()[0]}"


class Session:
    """One layout in the window, drawn on with mouse events and judged by the official decks."""

    def __init__(self, out):
        import pya
        from penguin import ui
        self.pya, self.panel, self.out = pya, ui.panel, out
        self.window = pya.MainWindow.instance()
        self.window.resize(1500, 1000)
        self.window.show()
        self.wait()

    def wait(self, seconds=0.0):
        end = time.monotonic() + seconds
        for _ in range(5):
            self.pya.QApplication.processEvents()
        while time.monotonic() < end:
            self.pya.QApplication.processEvents()
            time.sleep(.005)

    def new_layout(self):
        """File > New Layout, a box and the DRC button. No save, Attach or schematic."""
        from penguin import editor
        pya, panel = self.pya, self.panel
        dialogs = []

        def accept():
            dialog = pya.QApplication.activeModalWidget()
            if dialog:
                dialogs.append(dialog.objectName)
                if dialogs == ["new_layout_properties_dialog"]:
                    fields = {w.objectName: w for w in pya.QApplication.allWidgets() if w.window() == dialog}
                    fields["topcell_le"].text = "FRESH"
                    fields["window_le"].text = "16"
                    dialog.accept()
                else:
                    dialog.reject()

        timer = pya.QTimer(self.window)
        timer.timeout += accept
        timer.start(20)
        try:
            self.window.call_menu("cm_new_layout")
        finally:
            timer.stop()
            timer.timeout -= accept
        expect(dialogs, ["new_layout_properties_dialog"], "New Layout dialog")
        self.view = self.window.current_view()
        cv = self.view.active_cellview()
        self.top = cv.cell
        ed = panel.require()
        expect((ed.top, ed.project, cv.technology), (self.top, None, "TR-1um"), "New layout")
        expect((ed.mode, ed.protect, panel.snap.checked), (editor.WHILE_DRAWING, True, True), "Drawing protection")
        expect((panel.buttons["DRC"].enabled, panel.buttons["LVS"].enabled), (True, False), "Verification buttons")
        self.wait()
        self.canvas = next(w for w in pya.QApplication.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        layer = self.view.begin_layers()
        while not layer.at_end() and (layer.current().source_layer, layer.current().source_datatype) != (13, 0):
            layer.next()
        expect(layer.at_end(), False, "M1 in the layer list")
        self.view.current_layer = layer
        self.view.switch_mode("box")
        self.wait()
        self.click(-4, -3)
        self.click(0, 3)
        self.view.switch_mode("select")
        self.wait(.3)
        expect(self.metal().count(), 1, "M1 box")
        # The stock editor permits edits of existing shapes and marks new violations.
        manager = self.window.manager()
        manager.transaction("too close")
        self.top.shapes(self.top.layout().layer(13, 0)).insert(pya.DBox(.5, -2, 4, 2))
        manager.commit()
        self.wait(.6)
        expect("M1.S1" in {issue.rule for issue in panel.listed}, True, "Live spacing check")
        expect(bool(panel.passing.frames), True, "Spacing marker")
        self.shot("new-spacing")
        self.window.call_menu("cm_undo")
        self.wait(.6)
        expect((self.metal().count(), bool(panel.passing.frames)), (1, False), "Undo spacing violation")
        expect("M1.S1" in {issue.rule for issue in panel.listed}, False, "Spacing issue cleared after undo")
        # Supply the answer to the folder picker, then use the same button as the user.
        panel.verify_folders[ed] = self.out / "new"
        panel.buttons["DRC"].click()
        job = panel.job
        expect(job is not None, True, "DRC started (" + panel.status.text + ")")
        end = time.monotonic() + 330
        while panel.job and time.monotonic() < end:
            self.wait(.05)
        expect(panel.job is None and bool(panel.report), True, "DRC finished (" + panel.status.text + ")")
        expect(panel.report["drc_count"], 0, "DRC on the new drawing")
        expect((bool(cv.filename()), cv.is_dirty(), ed.protect), (False, True, True), "Still unsaved and protected")
        self.shot("new")
        self.window.close_current_view()
        self.wait()
        return "TR-1um, unsaved, protected, M1.S1 marked, undo, DRC 0"

    def open(self, path=EXAMPLE):
        self.window.load_layout(str(path), 1)
        self.wait()
        self.panel.buttons["Attach"].click()
        self.wait(.5)
        self.view = self.window.current_view()
        self.top = self.view.active_cellview().cell
        expect(self.panel.ed and self.panel.ed.top.name, "INV_X1", "Cell in the panel (" + self.panel.status.text + ")")
        self.canvas = next(w for w in self.pya.QApplication.allWidgets()
                           if w.isVisible() and w.objectName == "canvas")
        self.view.zoom_fit()
        self.wait()
        return f"{sum(1 for _ in self.top.each_inst())} cells, {self.metal().count()} pieces of metal"

    def metal(self):
        return self.pya.Region(self.top.begin_shapes_rec(self.top.layout().layer(13, 0))).merged()

    def shot(self, name):
        self.wait(.1)
        self.window.grab().save(str(self.out / f"{name}.png"))

    def mouse(self, kind, x, y, pressed=False):
        pya, qt = self.pya, self.pya.Qt
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        button = qt.NoButton if kind == pya.QEvent.MouseMove else qt.LeftButton
        pya.QApplication.sendEvent(self.canvas, pya.QMouseEvent(
            kind, pos, button, qt.LeftButton if pressed else qt.NoButton, qt.NoModifier))
        self.wait()

    def click(self, x, y, double=False):
        event = self.pya.QEvent
        self.mouse(event.MouseMove, x, y)
        for kind in [event.MouseButtonPress] + [event.MouseButtonDblClick] * double:
            self.mouse(kind, x, y, True)
            self.mouse(event.MouseButtonRelease, x, y)

    def draw(self):
        """Lengthen the output wire with the Path tool, as with a mouse."""
        pya = self.pya
        shapes = self.top.shapes(self.top.layout().layer(13, 0))
        before, count = self.metal(), shapes.size()
        for name, value in (("edit-grid", "0.1"), ("edit-path-width", "1.8"), ("edit-path-ext-type", "square"),
                            ("edit-connect-angle-mode", "ortho")):
            pya.Dispatcher.instance().set_config(name, value)
        layer = self.view.begin_layers()
        while (layer.current().source_layer, layer.current().source_datatype) != (13, 0):
            layer.next()
        self.view.current_layer = layer
        self.view.switch_mode("path")
        self.wait()
        self.click(10, 9)
        self.click(10, 20, double=True)
        self.wait(1)
        self.shot("drawn")
        self.view.switch_mode("select")
        added = self.metal() - before
        expect(shapes.size(), count + 1, "Shapes after drawing (" + self.panel.status.text + ")")
        expect(self.metal().count(), before.count(), "Pieces of metal")
        expect(added.area() > 10e6, True, f"New metal {added}")
        return f"{added.area() * 1e-6:.2f} µm² of new metal"

    def judge(self, name, violations, match):
        """Run the decks as DRC + LVS of the panel does, on this drawing."""
        from penguin import verify
        from penguin.tech import current
        tech, folder = current(), self.out / name
        folder.mkdir()
        decks, gds = Path(os.environ["PDK_ROOT"]) / tech.name, folder / "layout.gds"
        verify.write_snapshot(self.top, gds)
        job = verify.Deck()
        job.tool, job.directory, job.commands, job.processes = verify.verifier_identity(), folder, [], []
        report, logs = folder / "drc.lyrdb", [folder / "drc.log", folder / "lvs.log"]
        try:
            for deck, log, params in (
                    (tech.drc_deck, logs[0], dict(report=report)),
                    (tech.lvs_deck, logs[1], dict(circuit=NETLIST, extracted=folder / "layout.extracted",
                                                  report=folder / "lvs.lvsdb", **dict(tech.lvs_options)))):
                job._launch(job._command(decks / deck, dict(input=gds, top_cell=self.top.name, **params)), log)
            codes = [p.wait(timeout=300) for p in job.processes]
        finally:
            job.cancel()
        expect(codes, [0, 0], f"Exit codes of the decks, see {folder}")
        count = verify.drc_count(report.read_bytes(), self.top.name)
        lvs = tech.compare_lvs(logs[1].read_text(encoding="utf-8", errors="replace").splitlines())
        found = f"DRC {count}, LVS {'match' if lvs else 'mismatch'}"
        if (count > 0) != violations or lvs != match:
            raise AssertionError(found)
        return found

    def damage(self):
        """A short between input and output, and metal that is too thin."""
        manager = self.window.manager()
        manager.transaction("damage")
        shapes = self.top.shapes(self.top.layout().layer(13, 0))
        shapes.insert(self.pya.DBox(-2, 8.1, 2, 9.9))
        shapes.insert(self.pya.DBox(20, 0, 20.5, 10))
        manager.commit()
        self.wait(1)
        self.shot("damaged")
        return self.judge("damaged", True, False)

    def repair(self):
        self.window.call_menu("cm_undo")
        self.wait(1)
        return self.judge("repaired", False, True)

    def save(self):
        """Save, close, open again and compare."""
        pya, path = self.pya, self.out / "saved.gds"
        before = self.metal().dup()
        options = pya.SaveLayoutOptions()
        self.view.save_as(self.view.active_cellview().index(), str(path), options)
        self.wait(.5)
        while self.window.current_view():
            self.window.close_current_view()
        self.wait()
        self.open(path)
        expect((self.metal() ^ before).is_empty(), True, "The same metal after opening again")
        self.shot("reopened")
        return f"{path.stat().st_size} bytes"

    def schematic(self):
        """With Xschem, the full way from a schematic. Without it, the reason has to be clear."""
        from penguin import programs, schematic, verify
        from penguin.tech import current
        pya, tech = self.pya, current()
        source = Path(os.environ["PDK_ROOT"], tech.name, tech.demo_schematic)
        if programs.packaged() and not programs.find_xschem():
            try:
                self.panel.generate(str(source))
            except ValueError as exc:
                expect("Xschem" in str(exc) and "sourceforge" in str(exc), True, f"Reason {exc}")
                return "no Xschem here, and Penguin says so"
            raise AssertionError("Read a schematic without Xschem")
        example = pya.Layout()
        example.read(str(EXAMPLE))
        done = example.top_cell()
        ed = self.panel.generate(str(source))
        self.wait()
        layout, top = ed.top.layout(), ed.top
        places = {"M2": (0, 0), "M7": (0, 28)}
        ports = {"A": (-10, 9), "Y": (10, 9), "VDD": (4, 45), "GND": (-2, -10)}
        devices = schematic._instances(top, ed.project)
        ed.set_protection(False)
        with ed.change("wire the example"):
            for uid, _, label in schematic._devices(ed.project):
                devices[uid].dtrans = pya.DTrans(pya.DVector(*places[label]))
            for port in ed.project["ports"]:
                for index in (layout.layer(13, 0), layout.layer(48, 0)):
                    for shape in top.shapes(index).each():
                        if shape.property(schematic._ID) == schematic._uid(port["name"], "port"):
                            here = shape.dtext.trans.disp if shape.is_text() else shape.dbbox().center() - pya.DPoint()
                            shape.transform(pya.DTrans(pya.DVector(*ports[port["net"]]) - here))
            for index in example.layer_indexes():
                for shape in done.shapes(index).each():
                    if not shape.is_text():
                        top.shapes(layout.layer(example.get_info(index))).insert(shape)
            library = schematic._library()
            for inst in done.each_inst():
                kind = inst.cell.basic_name()
                if not kind.startswith("fet_"):
                    cell = layout.add_pcell_variant(library, library.layout().pcell_id(kind),
                                                    inst.pcell_parameters_by_name())
                    top.insert(pya.CellInstArray(cell, inst.trans))
        self.wait(1)
        self.shot("schematic")
        report = verify.run(top, ed.project, self.out / "schematic")
        expect((report["drc_count"], report["lvs_match"], report["port_error"]), (0, True, ""), "DRC, LVS, ports")
        return "Xschem, DRC 0, LVS match"


def checks(out):
    steps = Steps("checks")
    steps.run("start", started)
    session = Session(out)
    steps.run("new layout", session.new_layout)
    steps.run("open the example", session.open)
    steps.run("official DRC and LVS of the example", lambda: session.judge("example", False, True))
    steps.run("draw a wire", session.draw)
    steps.run("official DRC and LVS of the drawing", lambda: session.judge("drawing", False, True))
    steps.run("official DRC and LVS find damage", session.damage)
    steps.run("undo the damage", session.repair)
    steps.run("save and open again", session.save)
    steps.run("schematic", session.schematic)
    return steps.end(out)


def pictures():
    """The buttons exist only once the window is on the screen."""
    from penguin import ui
    for title in ("Schematic", "Place", "DRC", "LVS", "Assist"):
        expect(ui.panel.toolbar.button(title).icon.pixmap(24, 24).isNull(), False, f"No picture on the button {title}")


def guided():
    """The guide opens by itself at the first start, also without Xschem."""
    import pya
    from penguin import tour, ui
    end = time.monotonic() + 20
    while ui.panel.tour is None and time.monotonic() < end:
        pya.QApplication.processEvents()
        time.sleep(.01)
    expect(ui.panel.tour is not None, True, "Guide at the first start")
    names = {name for name, _ in tour.schematic_units(ui.panel.tour.ed)}
    expect(names, set(tour.DEVICES), "Devices of its drawing")
    return ", ".join(sorted(names))


def start_only(out):
    """A start as with a double click: the window, its event loop and the settings of the first run."""
    import pya
    window = pya.MainWindow.instance()
    steps = Steps("start")

    def look():
        steps.run("second start", started)
        steps.run("window", lambda: expect(window.isVisible(), True, "Window on the screen"))
        steps.run("buttons", pictures)
        steps.run("guide", guided)
        steps.end(out)
        while window.views():
            window.close_current_view()  # Or the window asks about the drawing of the guide.
        window.exit()

    start_only.timer = timer = pya.QTimer(window)
    timer.singleShot = True
    timer.timeout = look
    timer.start(3000)


def inside():
    out = Path(os.environ["PENGUIN_SMOKE"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out / "checks.json").exists():
        start_only(out)
    elif not checks(out):
        raise RuntimeError("The package does not work")


if os.environ.get("PENGUIN_SMOKE"):
    inside()
elif __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    sys.exit(drive(*sys.argv[1:]))
