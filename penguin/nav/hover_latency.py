# SPDX-License-Identifier: GPL-3.0-or-later
"""Pointer motion and refused clicks on layouts of growing size, run only via hover_latency.sh.

Reports wall time, CPU time and the shapes that every new extraction read. The
last two hardly depend on what else the Mac is doing.
"""
import csv
import os
from pathlib import Path
import sys
import time

import pya
from penguin import editor, physical, schematic, stock_preview, ui

app, qt, event = pya.QApplication, pya.Qt, pya.QEvent
B = pya.Box
window, panel, hooks = pya.MainWindow.instance(), ui.panel, stock_preview.hooks
size = int(os.environ["HOVER_SHAPES"])
linked = os.environ["HOVER_LINKED"] == "1"
devices = int(os.environ.get("HOVER_DEVICES", "0"))
rounds = int(os.environ["HOVER_ROUNDS"])
profile = os.environ.get("HOVER_PROFILE", "")
assert os.environ["QT_QPA_PLATFORM"] == "offscreen"

extracted = 0
init = physical.Physical.__init__


def counted(self, *args, **kwargs):
    global extracted
    init(self, *args, **kwargs)
    extracted += sum(region.count() for region in self.layers.values())


physical.Physical.__init__ = counted


def settle():
    for _ in range(4):
        app.processEvents()


def sheet():
    """A chain of NMOS devices, as drawn in Xschem."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
    import examples
    drawing = examples._Sheet({"IN": "ipin", "GND": "iopin"})
    for i in range(devices):
        drawing.nmos(260 * (i % 10), 200 * (i // 10), f"M{i + 1}", f"N{i + 1}", f"N{i}" if i else "IN", "GND")
    return drawing.write(Path(os.environ["PENGUIN_HOME"]) / "Devices.sch")


def fixture():
    """Metal crossings with a via, and real cells. Free space around x < 0."""
    global top, view, canvas, ed, dpr
    window.resize(1400, 960)
    window.show()
    window.synchronous = True
    cv = window.create_layout("TR-1um", 1)
    view = window.current_view()
    layout = cv.layout()
    root = Path(os.environ["PDK_ROOT"]) / "TR-1um"
    project = None
    if linked:
        project = schematic.read(sheet() if devices else root / editor.PROCESS.demo_schematic)
        top = layout.create_cell(project["cell"])
        schematic.apply(top, project)
    else:
        layout.read(str(root / "STDLIB/LogicCells/gds/DFFS.gds"))
        top = layout.create_cell("HOVER")
        child = layout.cell("DFFS")
        each = sum(1 for i in layout.layer_indices() for _ in child.begin_shapes_rec(i).each())
        for i in range(max(1, size // 4 // each)):
            top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(200000 * (i % 8), -300000 - 200000 * (i // 8))))
    cv.cell = top
    index = {k: layout.layer(*editor.LAYERS[k]) for k in ("M1", "V1", "M2")}
    done = sum(1 for i in layout.layer_indices() for _ in top.begin_shapes_rec(i).each())
    n, x0, y0 = 0, 60000, 100000
    while done < size:
        x, y = x0 + 12000 * (n % 100), y0 + 12000 * (n // 100)
        n += 1
        done += 3
        for k, box in (("M1", B(x - 4000, y - 2000, x + 4000, y + 2000)), ("V1", B(x - 700, y - 700, x + 700, y + 700)),
                       ("M2", B(x - 2000, y - 4000, x + 2000, y + 4000))):
            top.shapes(index[k]).insert(box)
    # What the pointer works on. The upper wire belongs to A, the lower to Y.
    for net, y in (("A", 6000), ("Y", -6000)):
        editor.put(top, net, {"M1": pya.Region(B(-220000, y - 1000, -180000, y + 1000))})
    editor.put(top, "A", {"M1": pya.Region(B(-210000, 16000, -204000, 20000))})
    # A wire on a via, with its M2 below. Most real wires look like this.
    editor.put(top, "A", {"M1": pya.Region(B(-222000, 34000, -214000, 38000)),
                          "V1": pya.Region(B(-218700, 35300, -217300, 36700)),
                          "M2": pya.Region(B(-220000, 34000, -216000, 46000))})
    global unit
    unit = next(i for i in top.each_inst() if not linked or schematic.instance_name(i))
    ed = panel.add_editor(view, top, project)
    panel.mode.currentText = "Enforce"
    assert ed.protect and panel.snap.checked
    view.zoom_box(pya.DBox(-235, -14, -145, 48))
    # A device is dragged where it stands.
    center = unit.bbox().center().to_dtype(layout.dbu)
    START["device"] = center.x, center.y
    END["device"] = center.x + 2, center.y + 1
    FAULT["device"] = center.x + .5, center.y + 8
    node = view.begin_layers()
    while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["M1"]:
        node.next()
    view.current_layer = node
    for key, value in (("edit-grid", "0.5"), ("edit-snap-to-objects", "false"), ("combine-mode", "add"),
                       ("edit-path-width", "2")):
        view.set_config(key, value)
    settle()
    canvas, = (w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
    canvas.setFocus()
    dpr = view.viewport_width() / canvas.width
    return done


def mouse(x, y, kind):
    pixel = view.viewport_trans() * pya.DPoint(x, y)
    pos = pya.QPointF(round(pixel.x / dpr), canvas.height - 1 - round(pixel.y / dpr))
    button = qt.NoButton if kind == event.MouseMove else qt.LeftButton
    buttons = qt.NoButton if kind in (event.MouseMove, event.MouseButtonRelease) else qt.LeftButton
    app.sendEvent(canvas, pya.QMouseEvent(kind, pos, button, buttons, qt.NoModifier))


def click(x, y):
    for kind in (event.MouseMove, event.MouseButtonPress, event.MouseButtonRelease):
        mouse(x, y, kind)


profiler = None
if profile:
    import cProfile
    profiler = cProfile.Profile()


def record(name, action):
    before = extracted
    watched = profiler is not None and name == profile
    if watched:
        profiler.enable()
    wall, cpu = time.perf_counter(), time.process_time()
    action()
    wall, cpu = time.perf_counter() - wall, time.process_time() - cpu
    if watched:
        profiler.disable()
    log.writerow([size, int(linked), name, wall * 1e3, cpu * 1e3, extracted - before, panel.status.text])
    stream.flush()


def stop():
    view.cancel()
    window.cm_unselect_all()
    settle()


def edit(i):
    """Undo is the edit after which the dock has to extract everything again."""
    if i % 2:
        window.cm_undo()
        return
    view.transaction("Benchmark")
    shape = top.shapes(top.layout().layer(*editor.LAYERS["M1"])).insert(B(-200000, 24000, -194000, 27000))
    shape.set_property(editor.NET, "penguin:A")
    view.commit()


START = dict(box=(-215, 10), path=(-215, 11), move=(-207, 18), partial=(-204, 18),
             wire=(-221, 35), two=(-207, 18))
END = dict(box=(-208, 13), path=(-208, 11), move=(-199, 18), partial=(-199, 18),
           wire=(-220, 35), two=(-199, 18))
# The minimum spacing is violated here, so every repair is tried.
FAULT = dict(box=(-205, 6.6), path=(-205, 8), move=(-199, 11), partial=(-196, 18),
             wire=(-203, 35), two=(-199, 11))


count = fixture()
print(f"shapes={count} linked={linked} baseline={sum(r.count() for r in ed.base.layers.values())}", flush=True)


# Points of one drawing from wire A. The last click of each is refused.
REFUSED = dict(short=("path", ((-215, 6), (-215, -6)), "Short: A, Y"),
               space=("path", ((-215, 6), (-215, -4.5)), "M1.S1"),
               outline=("polygon", ((-215, 6), (-212, 6), (-212, -6)), "Short: A, Y"))


def refuse(name):
    tool, points, text = REFUSED[name]
    panel.snap.checked = False  # It would move the pointer to a legal place.
    view.switch_mode(tool)
    for point in points[:-1]:
        click(*point)
        assert "Rejected" not in panel.status.text, (name, panel.status.text)
    # Real use hovers first, so that the click pays only for its own check.
    for i in range(3):
        mouse(points[-1][0] + (i % 2) / 2, points[-1][1], event.MouseMove)
        mouse(*points[-1], event.MouseMove)
        record(name + " refused", lambda: click(*points[-1]))
        assert "Rejected" in panel.status.text and text in panel.status.text, (name, panel.status.text)
    panel.snap.checked = True


def pick(tool):
    """Select what the Move tool drags. The pointer only sets the distance."""
    view.switch_mode("select")
    if tool == "device":
        x, y = START[tool]
        view.zoom_box(pya.DBox(x - 45, y - 31, x + 45, y + 31))
        settle()
    else:
        view.zoom_box(pya.DBox(-235, -14, -145, 48))
    if tool in ("move", "wire"):
        click(*START[tool])
        return
    path = pya.ObjectInstPath()
    path.top, path.cv_index = top.cell_index(), view.active_cellview_index
    if tool == "device":
        path.append_path(pya.InstElement(unit))
        view.object_selection = [path]
        return
    paths = []
    index = top.layout().layer(*editor.LAYERS["M1"])
    for box in (B(-210000, 16000, -204000, 20000), B(-222000, 34000, -214000, 38000)):
        path = pya.ObjectInstPath()
        path.top, path.cv_index, path.layer = top.cell_index(), view.active_cellview_index, index
        path.shape = next(s for s in top.shapes(index).each_touching(box) if s.bbox() == box)
        paths.append(path)
    view.object_selection = paths
panel.timer.stop()
with open(os.environ["HOVER_OUT"], "x") as stream:
    log = csv.writer(stream, lineterminator="\n")
    log.writerow(["shapes", "linked", "case", "wall_ms", "cpu_ms", "extracted", "status"])
    for i in range(rounds):
        for tool in os.environ["HOVER_TOOLS"].split():
            if tool == "device" and not linked:
                continue  # Enforce previews only devices of a schematic.
            # "early" starts before the 160 ms dock timer has seen the edit.
            for early in (False, True)[:1 + (os.environ["HOVER_EARLY"] == "1")]:
                stop()
                if tool in REFUSED:
                    refuse(tool)
                    continue
                record("commit" if not early else "undo", lambda: edit(int(early)))
                name = tool + (" early" if early else "")
                if not early:
                    record("dock refresh", panel.tick)
                    assert not ed.dirty
                if tool not in ("box", "path", "partial"):
                    pick(tool)
                view.switch_mode("move" if tool in ("wire", "two", "device") else tool)
                if tool in ("box", "path"):
                    record("idle", lambda: mouse(*START[tool], event.MouseMove))
                # The press reads the edited layout, so it carries the cost of a first hover.
                record(name + " press", lambda: click(*START[tool]))
                x, y = END[tool]
                record(name + " first", lambda: mouse(x, y, event.MouseMove))
                assert hooks.ed is ed and "unavailable" not in panel.status.text, (name, panel.status.text)
                for j in range(3):
                    record(name + " next", lambda: mouse(x + 1 + j / 2, y, event.MouseMove))
                x, y = FAULT[tool]
                for j in range(2):
                    record(name + " fault", lambda: mouse(x + j / 2, y, event.MouseMove))
                stop()
                panel.tick()
if profiler is not None:
    import pstats
    pstats.Stats(profiler).strip_dirs().sort_stats("cumtime").print_stats(45)
