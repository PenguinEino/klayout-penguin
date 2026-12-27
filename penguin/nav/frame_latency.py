# SPDX-License-Identifier: GPL-3.0-or-later
"""One pointer motion until the canvas is painted again, run only via frame_latency.sh.

With FRAME_PLAIN=1 the same script runs in KLayout without Penguin, on the file
that the other run has written.
"""
import csv
import math
import os
from pathlib import Path
import random
import sys
import time

import pya

app, qt, event = pya.QApplication, pya.Qt, pya.QEvent
plain, out = os.environ["FRAME_PLAIN"] == "1", Path(os.environ["FRAME_OUT"])
scene, tool = os.environ["FRAME_SCENE"], os.environ["FRAME_TOOL"]
count, profile = int(os.environ["FRAME_COUNT"]), os.environ.get("FRAME_PROFILE", "")
assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
window = pya.MainWindow.instance()
file = out / f"{scene}-{tool}.gds"
GRID = "0.05"
UNIT = {"inverter": "M2", "nand": "M2", "hundred": "M55", "shared": "M110", "chain": "M110"}[scene]
columns = 10 if scene == "hundred" else 20
# KLayout keeps these for the application.
for key, value in (("edit-grid", GRID), ("edit-connect-angle-mode", "ortho"), ("edit-move-angle-mode", "any"),
                   ("edit-path-width", "1.8")):
    pya.Dispatcher.instance().set_config(key, value)


def settle():
    for _ in range(5):
        app.processEvents()


def sheet():
    here = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(here / "tests"), str(here / "xschem")]
    import examples
    if scene in ("inverter", "nand"):
        return examples.make(out / f"sch-{tool}-{os.getpid()}")["inv" if scene == "inverter" else "nand"]
    drawing = examples._Sheet({"IN": "ipin", "GND": "iopin"})
    for i in range(10 * columns):
        before = "IN" if scene == "shared" or not i else f"N{i}"
        drawing.nmos(260 * (i % columns), 200 * (i // columns), f"M{i + 1}", f"N{i + 1}", before, "GND")
    return drawing.write(out / f"{scene}_{tool}.sch")


def build():
    """The scene as in the editor, with bare PCells. Returns the view and where the device is."""
    global panel
    from penguin import schematic, ui
    panel = ui.panel
    project = schematic.read(sheet())
    import plain_circuits as circuits
    cv = window.create_layout("TR-1um", 1)
    view, top = window.current_view(), cv.layout().create_cell(project["cell"])
    cv.cell = top
    units = {label: uid for uid, _, label in schematic._devices(project)}
    if scene in ("inverter", "nand"):
        circuits.place(top, project)
        if tool == "device":
            circuits.finish(top, project)
    else:
        schematic.apply(top, project, plain=True)
        for uid, inst in schematic._instances(top, project).items():
            i = next(int(k[1:]) - 1 for k, v in units.items() if v == uid)
            inst.dtrans = pya.DTrans(0, False, 12. * (i % columns), 24. * (i // columns))
    options = pya.SaveLayoutOptions()
    options.write_context_info = False
    cv.layout().write(str(file), options)
    unit = schematic._instances(top, project)[units[UNIT]]
    (out / f"{scene}-{tool}.at").write_text(f"{unit.dtrans.disp.x} {unit.dtrans.disp.y}")
    panel.add_editor(view, top, project)
    if os.environ.get("FRAME_DETAILS") == "1":
        panel.details.checked = True
    return view, top, unit


def load():
    window.load_layout(str(file), "TR-1um", 1)
    view = window.current_view()
    top = view.active_cellview().cell
    x, y = map(float, (out / f"{scene}-{tool}.at").read_text().split())
    unit = min(top.each_inst(), key=lambda i: (i.dtrans.disp - pya.DVector(x, y)).length())
    return view, top, unit


class Paints(pya.QObject):
    """Counts the paint events of the canvas."""
    seen = 0

    def eventFilter(self, _, e):
        if e.type() == event.Paint:
            self.seen += 1
        return False


window.resize(int(os.environ["FRAME_WIDTH"]), int(os.environ["FRAME_HEIGHT"]))
window.show()
view, top, unit = load() if plain else build()
view.max_hier()
home = unit.dtrans.disp
box = pya.DBox(-34, -30, 46, 52) if scene in ("inverter", "nand") else pya.DBox(-60, -40, 60, 40).moved(home.x, home.y)
view.zoom_box(box)
settle()
time.sleep(.3)
settle()
canvas, = (w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
canvas.setFocus()
paints = Paints()
canvas.installEventFilter(paints)


def mouse(x, y, kind=event.MouseMove):
    pixel, scale = view.viewport_trans() * pya.DPoint(x, y), view.viewport_width() / canvas.width
    pos = pya.QPointF(pixel.x / scale, canvas.height - 1 - pixel.y / scale)
    button = qt.NoButton if kind == event.MouseMove else qt.LeftButton
    buttons = qt.LeftButton if kind == event.MouseButtonPress else qt.NoButton
    app.sendEvent(canvas, pya.QMouseEvent(kind, pos, button, buttons, qt.NoModifier))


def click(x, y):
    for kind in (event.MouseMove, event.MouseButtonPress, event.MouseButtonRelease):
        mouse(x, y, kind)
        settle()


def track(n):
    """A hand that wanders around the start: about two pixels per motion, never still."""
    rng = random.Random(185)
    for i in range(n):
        t = 2 * math.pi * i / 240
        yield (home.x + 13 * math.sin(t) + 3 * math.sin(5 * t) + rng.uniform(-.05, .05),
               home.y + (8 if tool == "device" else 13) * math.sin(2 * t) + 2 * math.cos(3 * t) - 2 + rng.uniform(-.05, .05))


def begin():
    if tool == "device":
        path = pya.ObjectInstPath()
        path.top, path.cv_index = top.cell_index(), view.active_cellview_index
        path.append_path(pya.InstElement(unit))
        view.object_selection = [path]
        view.switch_mode("move")
        click(home.x, home.y)
        return
    node = view.begin_layers()
    while (node.current().source_layer, node.current().source_datatype) != M1:
        node.next()
    view.current_layer = node
    view.switch_mode("path")
    settle()
    click(home.x + 2, home.y)  # The drain of the device.


def end():
    view.cancel()
    window.cm_unselect_all()
    settle()


M1 = (13, 0)
if not plain:
    from penguin import editor
    M1 = editor.LAYERS["M1"]
    (out / "m1").write_text(" ".join(map(str, M1)))
else:
    M1 = tuple(map(int, (out / "m1").read_text().split()))


def trace():
    """What the user sees after every motion, as hashes of the canvas, and the state behind it. No times."""
    import hashlib
    hooks = panel.stock_preview
    with (out / f"{scene}-{tool}.trace").open("x") as stream:
        begin()
        for i, (x, y) in enumerate(track(count)):
            mouse(x, y)
            settle()
            image = canvas.grab().toImage()
            image.save(str(out / "frame.bmp"))
            seen = hashlib.sha256((out / "frame.bmp").read_bytes()).hexdigest()[:16]
            place = hooks.steer.end() if tool == "path" else next(iter(hooks.move.final[1].values())).applied
            links = hashlib.sha256(repr(sorted(hooks.flight.lines)).encode()).hexdigest()[:16] if tool == "device" else ""
            print(i, seen, place, [(f.rule, str(f.box)) for f in hooks.faults], links, panel.status.text, file=stream)
        end()


if os.environ.get("FRAME_TRACE") == "1":
    trace()
    os._exit(0)
rows = []
if profile:
    import cProfile
    import pstats
    profiler = cProfile.Profile()
for turn in range(2):
    begin()
    for i, (x, y) in enumerate(track(count)):
        seen = paints.seen
        if profile == "first" and not i or profile == "1" and turn:
            profiler.enable()
        wall, cpu = time.perf_counter(), time.process_time()
        mouse(x, y)
        handled = time.perf_counter()
        app.processEvents()
        app.processEvents()
        done = time.perf_counter()
        spent = time.process_time() - cpu
        if profile:
            profiler.disable()
        rows.append((turn, i, (done - wall) * 1e3, (handled - wall) * 1e3, (done - handled) * 1e3, spent * 1e3, paints.seen - seen))
    end()
# As fast as a screen of 120 Hz asks. Motions that come while the last one is still handled are merged, as macOS does.
begin()
points = list(track(count))
start, seen, last = time.perf_counter(), paints.seen, -1
while (now := time.perf_counter() - start) < count / 120:
    i = min(int(now * 120), count - 1)
    if i != last:
        mouse(*points[i])
        last = i
    app.processEvents()
rate = (paints.seen - seen) / (time.perf_counter() - start)
end()
name = f"{scene}-{tool}-{'plain' if plain else 'penguin'}"
with (out / (name + ".csv")).open("x") as stream:
    log = csv.writer(stream, lineterminator="\n")
    log.writerow(["turn", "motion", "wall_ms", "event_ms", "paint_ms", "cpu_ms", "paints"])
    log.writerows(rows)
(out / (name + ".rate")).write_text(f"{rate:.1f} {view.viewport_width()}x{view.viewport_height()}")
if not plain:
    assert "unavailable" not in panel.status.text, panel.status.text
if profile:
    pstats.Stats(profiler).strip_dirs().sort_stats("tottime").print_stats(30)
    pstats.Stats(profiler).strip_dirs().sort_stats("cumtime").print_stats(60)
sys.stdout.flush()
os._exit(0)
