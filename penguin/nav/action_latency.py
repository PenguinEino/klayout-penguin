# SPDX-License-Identifier: GPL-3.0-or-later
"""How long the application is busy with each action of the user, run only via action_latency.sh.

With ACTION_PLAIN=1 the same script runs in KLayout without Penguin, on the file
that the other run has written. An action counts from its event until the
canvas is painted. After an edit it goes on until the dock has read the layout,
which is when the red frames and the lines appear.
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
plain, out = os.environ["ACTION_PLAIN"] == "1", Path(os.environ["ACTION_OUT"])
scene, rounds = os.environ["ACTION_SCENE"], int(os.environ["ACTION_ROUNDS"])
groups = os.environ["ACTION_GROUPS"].split()
profile, traced = os.environ.get("ACTION_PROFILE", ""), os.environ.get("ACTION_TRACE") == "1"
LIMIT = 60 if scene == "shapes50000" else 15  # Seconds until an action counts as stuck.
assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
window = pya.MainWindow.instance()
file = out / f"{scene}.gds"
hands = random.Random(185)
for key, value in (("edit-grid", "0.05"), ("edit-connect-angle-mode", "ortho"), ("edit-move-angle-mode", "any"),
                   ("edit-path-width", "1.8"), ("edit-hier-copy-mode", "0")):
    pya.Dispatcher.instance().set_config(key, value)
panel = None
if not plain:
    from penguin import editor, schematic, ui, wording
    sys.path[:0] = [str(Path(__file__).resolve().parents[1] / k) for k in ("tests", "xschem")]
    panel, wording.language = ui.panel, "ja"
M1, GC = (13, 0), (7, 0)
if not plain:
    M1, GC = editor.LAYERS["M1"], editor.LAYERS["GC"]
    (out / f"{scene}.layers").write_text(" ".join(map(str, (*M1, *GC))))
else:
    numbers = list(map(int, (out / f"{scene}.layers").read_text().split()))
    M1, GC = tuple(numbers[:2]), tuple(numbers[2:])


# The scenes. The hand works in a free corridor beside a device.

class Place:
    """In µm: a device, the start and end of a wire that no rule refuses, metal of another net, the view."""
    def __init__(self, unit, start, end, foreign, box):
        self.unit, self.start, self.end, self.foreign = unit, pya.DPoint(*start), pya.DPoint(*end), pya.DPoint(*foreign)
        self.box = pya.DBox(*box)


INVERTER = Place((0, 0), (10, 9), (30, 9), (-5, 9), (-34, -30, 46, 52))
PLACES = {
    "inverter": INVERTER,
    "nand": Place((12, 0), (20, 9), (36, 9), (7, 9), (-34, -30, 46, 52)),
    "dffs": Place(None, (82.5, 34), (100, 34), (77, 34), (0, -20, 120, 75)),
    "hierarchy": Place((60, 0), (10, 9), (30, 9), (-5, 9), (-40, -40, 110, 70)),
    "child": INVERTER,
}
PLACES["chain"] = PLACES["shared"] = Place((108, 120), (110, 120), (110, 131), (118, 120), (48, 80, 168, 160))
where = PLACES.get(scene, INVERTER)


def sheet():
    import examples
    made = {"nand": "nand", "hierarchy": "hierarchy", "child": "hierarchy"}
    if scene not in ("chain", "shared"):
        return examples.make(out / f"sch-{scene}")[made.get(scene, "inv")]
    drawing = examples._Sheet({"IN": "ipin", "GND": "iopin"})
    for i in range(200):
        before = "IN" if scene == "shared" or not i else f"N{i}"
        drawing.nmos(260 * (i % 20), 200 * (i // 20), f"M{i + 1}", f"N{i + 1}", before, "GND")
    return drawing.write(out / f"{scene}.sch")


def crossings(top, size):
    """Loose metal beside the circuit until the cell has this many shapes, as in hover_latency.py."""
    layout, n = top.layout(), 0
    done = sum(1 for i in layout.layer_indexes() for _ in top.begin_shapes_rec(i).each())
    index = {k: layout.layer(*editor.LAYERS[k]) for k in ("M1", "V1", "M2")}
    while done < size:
        x, y, n, done = 60 + 12 * (n % 100), 100 + 12 * (n // 100), n + 1, done + 3
        for k, w, h in (("M1", 4, 2), ("V1", .7, .7), ("M2", 2, 4)):
            top.shapes(index[k]).insert(pya.DBox(x - w, y - h, x + w, y + h))


def blocks(top, project):
    """The inverter inside each block, drawn once, and the blocks side by side."""
    import plain_circuits as circuits
    sub = schematic.children(project)[0]
    cell = top.layout().cell(sub["cell"])
    circuits.arrange(cell, sub)
    circuits.finish(cell, sub)
    for i, inst in enumerate(sorted(schematic._instances(top, project).values(), key=schematic.instance_name)):
        inst.trans = circuits.at(60 * i, 0, top.layout().dbu)


def build():
    """Draw the scene, save it for the plain KLayout and attach the dock to it."""
    import plain_circuits as circuits
    if scene == "dffs":
        source = Path(os.environ["PDK_ROOT"]) / "TR-1um/STDLIB/LogicCells/gds/DFFS.gds"
        file.write_bytes(source.read_bytes())
        window.load_layout(str(file), "TR-1um", 1)
        panel.attach()
        return
    project = schematic.read(sheet())
    cv = window.create_layout("TR-1um", 1)
    view, top = window.current_view(), cv.layout().create_cell(project["cell"])
    cv.cell = top
    schematic.apply(top, project, plain=True)
    if scene in ("hierarchy", "child"):
        blocks(top, project)
    elif scene in ("chain", "shared"):
        labels = {uid: int(label[1:]) - 1 for uid, _, label in schematic._devices(project)}
        for uid, inst in schematic._instances(top, project).items():
            inst.dtrans = pya.DTrans(0, False, 12. * (labels[uid] % 20), 24. * (labels[uid] // 20))
    else:
        circuits.arrange(top, project)
        circuits.finish(top, project)
        if scene.startswith("shapes"):
            crossings(top, int(scene[6:]))
    if scene in ("hierarchy", "chain", "shared"):
        # The top cell has no wire yet, but some actions need one.
        along = where.end - where.start
        top.shapes(top.layout().layer(*M1)).insert(
            pya.DPath([where.start, where.start + along * (6 / along.length())], 1.8, .9, .9))
    options = pya.SaveLayoutOptions()
    options.write_context_info = False
    cv.layout().write(str(file), options)
    panel.add_editor(view, top, project)
    if scene == "child":
        panel.scope.currentText = schematic.children(project)[0]["cell"]
        panel.switch_cell()
    (out / f"{scene}.cell").write_text(view.active_cellview().cell.name)


# Input and time

def step(longest=0.):
    """One turn of the event loop. Returns the longest one so far."""
    start = time.perf_counter()
    app.processEvents()
    return max(longest, time.perf_counter() - start)


def pause(seconds=.25):
    """Let the timers run, and start the next action at any time of the dock timer."""
    end = time.perf_counter() + seconds + hands.uniform(0, .16) * (not traced)
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(.002)


def read():
    """The dock has read the last edit and shows what it left."""
    return plain or panel.ed is None or not panel.ed.dirty or view.is_transacting()


rows, step_no, reads = [], 0, [0]
if panel:
    from penguin import physical
    extract = physical.Physical._extract

    def counted(self):
        reads[0] += 1
        extract(self)
    physical.Physical._extract = counted
if profile:
    import cProfile
    profiler = cProfile.Profile()


def timed(name, action, done=None):
    """Do this and take the time until it is on the canvas, and until ``done``."""
    seen, reads[0], paints.times = paints.seen, 0, ()
    if name == profile:
        profiler.enable()
    start, cpu = time.perf_counter(), time.process_time()
    action()
    app.processEvents()
    app.processEvents()
    shown = longest = time.perf_counter() - start
    while done is not None and not done():
        longest = step(longest)
        time.sleep(.0005)
        assert time.perf_counter() - start < LIMIT, f"{name} did not end"
    if done is not None:
        longest = step(longest)
    settled = time.perf_counter() - start
    spent = time.process_time() - cpu
    if name == profile:
        profiler.disable()
    if os.environ.get("ACTION_PAINTS"):
        print(name, *(round((t - start) * 1e3, 1) for t in paints.times), "| end", round(settled * 1e3, 1), flush=True)
    if traced:
        trace(name)
    else:
        rows.append((name, shown * 1e3, longest * 1e3, settled * 1e3, spent * 1e3, paints.seen - seen, reads[0]))


class Paints(pya.QObject):
    """Counts the paint events of the canvas."""
    seen, times = 0, ()

    def eventFilter(self, _, e):
        if e.type() == event.Paint:
            self.seen += 1
            self.times += time.perf_counter(),
        return False


def at(x, y):
    pixel, scale = view.viewport_trans() * pya.DPoint(x, y), view.viewport_width() / canvas.width
    return pya.QPointF(pixel.x / scale, canvas.height - 1 - pixel.y / scale)


pressed = qt.NoModifier


def mouse(p, kind=event.MouseMove, held=qt.NoButton, button=None, pos=None):
    button = button or (qt.NoButton if kind == event.MouseMove else qt.LeftButton)
    if kind == event.MouseButtonPress:
        held = button
    app.sendEvent(canvas, pya.QMouseEvent(kind, pos or at(p.x, p.y), button, held, pressed))


def press(p):
    mouse(p, event.MouseButtonPress)


def release(p):
    mouse(p, event.MouseButtonRelease)


def click(p):
    press(p)
    release(p)


def double(p):
    click(p)
    mouse(p, event.MouseButtonDblClick, qt.LeftButton)
    release(p)


def key(code, mods=qt.NoModifier, up=True):
    for kind in (event.KeyPress, event.KeyRelease)[:1 + up]:
        app.sendEvent(canvas, pya.QKeyEvent(kind, int(code), mods))


def around(p, n, w=6, h=5):
    """A hand that wanders: about two pixels for each motion, never still."""
    for i in range(n):
        t = 2 * math.pi * i / 120
        yield pya.DPoint(p.x + w * math.sin(t) + hands.uniform(-.05, .05), p.y + h * math.sin(2 * t) + hands.uniform(-.05, .05))


def motions(name, points, **held):
    """The first motion after something else is a case of its own."""
    for i, p in enumerate(points):
        timed(name + (" first" if not i else ""), lambda: mouse(p, **held))


def layer(pair):
    node = view.begin_layers()
    while (node.current().source_layer, node.current().source_datatype) != pair:
        node.next()
    view.current_layer = node


def shapes():
    """A number that every edit here changes, and Undo brings back."""
    return str(sorted((str(top.layout().get_info(i)), str(s)) for i in top.layout().layer_indexes()
                      for s in top.shapes(i).each_touching(NEAR))) + str(sorted(str(i) for i in top.each_touching_inst(NEAR)))


def back(before):
    """Undo until the layout is as it was."""
    view.cancel()
    window.cm_unselect_all()
    for _ in range(9):
        if shapes() == before:
            break
        window.cm_undo()
        pause(.02)
    assert shapes() == before
    until(read)
    pause()


def until(done):
    end = time.perf_counter() + LIMIT
    while not done():
        assert time.perf_counter() < end, "The dock did not read the edit"
        app.processEvents()
        time.sleep(.002)


def select(*paths):
    view.object_selection = list(paths)
    if panel:
        panel.selection_changed()


def device():
    path = pya.ObjectInstPath()
    path.top, path.cv_index = top.cell_index(), view.active_cellview_index
    path.append_path(pya.InstElement(unit()))
    return path


def unit():
    return min(top.each_inst(), key=lambda i: (i.dtrans.disp - pya.DVector(*where.unit)).length())


def wire():
    """The wire that the hand has drawn, else any metal at its start."""
    path = pya.ObjectInstPath()
    path.top, path.cv_index = top.cell_index(), view.active_cellview_index
    path.layer = top.layout().find_layer(*M1)
    box = pya.DBox(where.start, where.start).enlarged(.1).to_itype(top.layout().dbu)
    path.shape = min(top.shapes(path.layer).each_touching(box), key=lambda s: s.area())
    return path


# What the user does

def tool(name):
    """The button in the toolbar."""
    timed("tool " + name, lambda: view.switch_mode(name))


def path():
    before = shapes()
    layer(M1)
    a, b = where.start, where.end
    middle = a + (b - a) * .6
    tool("path")
    motions("path hover", around(a, 24))
    mouse(a)
    pause()
    timed("path start", lambda: click(a))
    motions("path drag", around(middle, 60))
    timed("path esc", lambda: key(qt.Key_Escape))
    back(before)
    view.switch_mode("path")
    mouse(a)
    click(a)
    mouse(middle)
    timed("path bend", lambda: click(middle))
    motions("path drag", around(b, 20, 1.5, 1.5))
    mouse(b)
    timed("path finish", lambda: double(b), read)
    pause()
    history("path")
    back(before)


def history(name):
    """⌘Z and ⌘⇧Z of the last edit. It is undone at the end."""
    timed(name + " undo", window.cm_undo, read)
    pause()
    timed(name + " redo", window.cm_redo, read)
    pause()
    timed(name + " undo", window.cm_undo, read)
    pause()


def refuse():
    """A click on another net while Ctrl holds the snap off."""
    if plain:
        return
    before = shapes()
    layer(M1)
    view.switch_mode("path")
    mouse(where.start)
    click(where.start)
    mouse(where.end)
    global pressed
    pressed = qt.ControlModifier
    key(qt.Key_Control, pressed, up=False)
    for i in range(3):
        mouse(where.end)
        pause(.05)
        mouse(where.foreign)
        timed("path refused", lambda: click(where.foreign))
        assert panel.passing.refused, panel.status.text
    pressed = qt.NoModifier
    app.sendEvent(canvas, pya.QKeyEvent(event.KeyRelease, int(qt.Key_Control), pressed))
    back(before)


def via():
    before = shapes()
    layer(M1)
    view.switch_mode("path")
    middle = where.start + (where.end - where.start) * .8
    mouse(where.start)
    click(where.start)
    mouse(middle)
    pause()
    timed("via key", lambda: window.menu().action("@secrets.via_up").trigger())
    motions("via drag", [middle, middle])
    timed("via click", lambda: click(middle), read)
    motions("via next", around(where.end, 6, .5, .5))
    pause()
    back(before)


def box():
    before = shapes()
    layer(M1)
    a, b = where.start + pya.DVector(6, 0), where.start + pya.DVector(14, 3)
    tool("box")
    motions("box hover", around(a, 8))
    mouse(a)
    timed("box start", lambda: click(a))
    motions("box drag", around(b, 40, 4, 3))
    mouse(b)
    timed("box finish", lambda: click(b), read)
    back(before)


def boolean():
    """Erase a piece of a wire with a box, and unite two wires."""
    before = shapes()
    layer(M1)
    a, b = where.start - pya.DVector(4, 1.5), where.start + pya.DVector(4, .6)
    view.set_config("combine-mode", "erase")
    try:
        tool("box")
        mouse(a)
        click(a)
        motions("erase drag", around(b, 40, 2, 1))
        mouse(b)
        timed("erase finish", lambda: click(b), read)
        back(before)
    finally:
        view.set_config("combine-mode", "add")
    first = wire()
    others = [s for s in top.shapes(first.layer).each_touching(NEAR) if s != first.shape]
    if others:
        center, second = first.shape.bbox().center(), first.dup()
        second.shape = min(others, key=lambda s: s.bbox().center().sq_distance(center))
        view.switch_mode("select")
        select(first, second)
        pause()
        timed("unite", lambda: window.call_menu("edt::sel_union"), read)
        back(before)


def grab(name, path, start, drop):
    """Select, Move with two clicks, look at the result, Undo."""
    before = shapes()
    view.switch_mode("select")
    motions(name + " select hover", around(start, 8, 1, 1))
    mouse(start)
    timed(name + " select", lambda: click(start))
    pause()
    app.activePopupWidget() and app.activePopupWidget().close()
    select(path())
    tool("move")
    mouse(start)
    pause()
    timed(name + " grab", lambda: click(start))
    motions(name + " drag", around(start, 60))
    mouse(drop)
    if not plain:
        hooks = panel.stock_preview
        timed(name + " rest", lambda: mouse(drop), lambda: not hooks._rest.isActive())
    timed(name + " drop", lambda: click(drop), read)
    pause()
    if name == "device":
        views("marks")
    history(name)
    back(before)


def move():
    if where.unit is not None:
        # Down on its neighbor, so that something is wrong afterwards.
        x, y = where.unit
        grab("device", device, pya.DPoint(x, y), pya.DPoint(x + 2.3, y + 4.6))
    grab("wire", wire, where.start, where.start + pya.DVector(1.2, -2.6))


def drag():
    """Press a selected device in Select, drag and release."""
    if where.unit is None:
        return
    before, p = shapes(), pya.DPoint(*where.unit)
    view.switch_mode("select")
    select(device())
    mouse(p)
    pause()
    timed("press", lambda: press(p))
    motions("pressed drag", around(p, 30), held=qt.LeftButton)
    drop = p + pya.DVector(2.3, 4.6)
    mouse(drop, held=qt.LeftButton)
    timed("release", lambda: release(drop), read)
    pause()
    back(before)


def partial():
    before = shapes()
    shape = wire().shape
    bounds = shape.dbbox()
    edge = pya.DPoint(bounds.center().x, bounds.top) if scene != "dffs" else pya.DPoint(83.8, 35)
    if shape.is_path() and shape.path.end_ext:
        # The handle is the end of the center line, not the end of the metal.
        edge = list(shape.dpath.each_point())[-1]
    tool("partial")
    motions("partial hover", around(edge, 8, .3, .1))
    mouse(edge)
    pause()
    timed("partial grab", lambda: click(edge))
    drop = edge + pya.DVector(1.5, 1.5)
    motions("partial drag", around(drop, 40, 1.5, 1.5))
    mouse(drop)
    timed("partial drop", lambda: click(drop), read)
    pause()
    back(before)


def delete():
    before = shapes()
    for name, path in (("wire", wire),) + (("device", device),) * (where.unit is not None):
        view.switch_mode("select")
        select(path())
        pause()
        timed("delete " + name, lambda: window.call_menu("cm_delete"), read)
        pause()
        history("delete " + name)
        back(before)


def paste():
    before = shapes()
    for name, path in (("wire", wire),) + (("device", device),) * (where.unit is not None):
        view.switch_mode("select")
        select(path())
        window.call_menu("cm_copy")
        window.cm_unselect_all()
        mouse(where.end)
        pause()
        timed("paste " + name, lambda: window.call_menu("cm_paste_interactive"), read)
        motions("paste drag", around(where.end + pya.DVector(4, 0), 20, 3, 3))
        mouse(where.end + pya.DVector(4, 0))
        timed("paste drop", lambda: click(where.end + pya.DVector(4, 0)), read)
        pause()
        back(before)


def look():
    """The list of overlapping objects, and the highlight of a net."""
    if plain:
        return
    from penguin import overlap
    view.switch_mode("select")
    p = where.start
    mouse(p)
    pause()
    timed("overlap list", lambda: overlap.picker.action.trigger())
    overlap.picker.close()
    mouse(p)
    pause()
    timed("highlight net", lambda: key(ord("H"), qt.ShiftModifier))
    views("highlight")
    mouse(p)
    timed("highlight off", lambda: key(ord("H"), qt.ShiftModifier))
    pause()


def painted():
    """KLayout draws the shapes in the background and paints when they are there."""
    seen = paints.seen
    return lambda: paints.seen > seen


def wheel(pos, angle):
    # A mouse wheel on macOS. KLayout without Penguin only reads the angle.
    app.sendEvent(canvas, pya.QWheelEvent(pos, pos, pya.QPoint(0, 8 if angle > 0 else -8), pya.QPoint(0, angle),
                                          qt.NoButton, qt.NoModifier, qt.NoScrollPhase, False))


def views(name):
    """Zoom with the wheel and pan with the right button, with these marks on the canvas."""
    old = view.box()
    center = at(old.center().x, old.center().y)
    for angle in (120, 120, 120, -120, -120, -120):
        timed(f"zoom {name}", lambda: wheel(center, angle), painted())
    mouse(None, event.MouseButtonPress, button=qt.RightButton, pos=center)
    for i in range(1, 13):
        pos = pya.QPointF(center.x + 40 * math.sin(i / 2), center.y + 30 * math.sin(i))
        timed(f"pan {name}", lambda: mouse(None, held=qt.RightButton, pos=pos), painted())
    mouse(None, event.MouseButtonRelease, button=qt.RightButton, pos=center)
    view.zoom_box(old)
    pause()


def navigate():
    views("idle")
    layer(M1)
    view.switch_mode("path")
    mouse(where.start)
    click(where.start)
    mouse(where.end)
    views("path")
    view.cancel()
    view.switch_mode("select")
    pause()


def place():
    """Open the schematic and place its devices from the list."""
    global view, top, canvas
    if plain or scene in ("dffs", "child"):
        return
    main = view, top, canvas
    source = sheet_file
    timed("open sch", lambda: panel.generate(source), read)
    attend(window.current_view())
    view.zoom_box(view.box().enlarged(60, 60))
    pause()
    timed("place open", lambda: panel.buttons["Place"].click())
    mouse(view.box().center())
    pick = panel.placement.pickup
    timed("pick up", lambda: panel.placement.pick.click())
    for i in range(min(4, len(pick.queue))):
        spot = pya.DPoint(-60 + 30 * i, 80)
        motions("pick up drag", around(spot, 20))
        mouse(spot)
        index = pick.index
        timed("pick up drop", lambda: click(spot), lambda: not pick.active or pick.index != index)
        pause()
    if pick.active:
        timed("pick up esc", lambda: key(qt.Key_Escape), lambda: not pick.active)
    pause()
    view.cancel()
    timed("close tab", window.close_current_view, read)
    view, top, canvas = main
    attend(view)


def save():
    """Export, and the time that the window stands still while a verification starts and ends."""
    if plain or scene == "child":
        return
    timed("export", lambda: panel.save(str(out / f"{scene}-saved.gds")))
    if panel.ed.project and not scene.startswith("shapes"):
        folder = out / f"{scene}-verify{len(rows)}"
        folder.mkdir()
        timed("verify start", lambda: panel.run_verify(str(folder)))
        timed("verify run", lambda: None, lambda: panel.job is None)
        pause()


def spin(seconds):
    """The real event loop. Polling would count as work."""
    loop, timer = pya.QEventLoop(), pya.QTimer()
    timer.singleShot = True
    timer.timeout += loop.quit
    timer.start(round(seconds * 1000))
    cpu, start = time.process_time(), time.perf_counter()
    loop.exec_()
    return 100 * (time.process_time() - cpu) / (time.perf_counter() - start)


def idle():
    """CPU in percent of one core while the hand rests. The other columns are empty."""
    if traced:
        return
    layer(M1)
    for name in ("select", "path"):
        view.switch_mode(name)
        mouse(where.start)
        if name == "path":
            click(where.start)
            mouse(where.end)
        pause(.5)
        rows.append((f"idle {name} (% CPU)", 0, 0, 0, spin(3), 0, 0))
    view.cancel()
    view.switch_mode("select")


def attend(new):
    """Work in this view from now on."""
    global view, top, canvas
    view = new
    pause(.05)
    top = view.active_cellview().cell
    canvas, = (w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
    canvas.setFocus()
    canvas.installEventFilter(paints)


# State instead of times

def trace(name):
    """What the user sees after this action and the state behind it, to compare two versions with diff."""
    import hashlib
    global step_no
    step_no += 1
    image, same, end = None, 0, time.perf_counter() + 30
    while not canvas._destroyed() and same < 4 and time.perf_counter() < end:
        for _ in range(12):
            app.processEvents()
            time.sleep(.002)
        canvas.grab().toImage().save(str(out / f"{scene}-frame.bmp"))
        last, image = image, hashlib.sha256((out / f"{scene}-frame.bmp").read_bytes()).hexdigest()[:16]
        same = same + 1 if image == last else 0
    ed, hooks = panel.ed, panel.stock_preview
    layout = "" if top._destroyed() else hashlib.sha256(shapes().encode()).hexdigest()[:12]
    state = dict(step=step_no, name=name, image=image, layout=layout,
                 faults=[(f.rule, str(f.box)) for f in hooks.faults], text=panel.status.text, short=panel.notice.text,
                 frames=sorted(str(b) for b, _ in panel.passing.marked), lines=sorted((n, str(e)) for n, e, _ in panel.flights),
                 issues=[] if ed is None or ed.dirty else [(*v[:3], str(v.box), v.nets) for v in ed.issues], results=panel.results.text)
    print(*(f"{k}={v}" for k, v in state.items()), sep=" | ", file=stream, flush=True)


window.resize(int(os.environ["ACTION_WIDTH"]), int(os.environ["ACTION_HEIGHT"]))
window.show()
paints, step_no = Paints(), 0
if plain:
    timed("open gds", lambda: window.load_layout(str(file), "TR-1um", 1))
    if scene == "child":
        window.current_view().active_cellview().cell_name = (out / "child.cell").read_text()
else:
    build()
    sheet_file = next(iter(sorted(out.glob(f"sch-{scene}/*.sch"))), out / f"{scene}.sch")
    if scene not in ("dffs", "chain", "shared"):
        sheet_file = (panel.ed.parent or panel.ed).project["source"]
attend(window.current_view())
view.max_hier()
view.zoom_box(where.box)
NEAR = where.box.enlarged(60)
pause(.6)
GROUPS = dict(path=path, refuse=refuse, via=via, box=box, boolean=boolean, move=move, drag=drag, partial=partial,
              delete=delete, paste=paste, look=look, navigate=navigate, place=place, save=save, idle=idle)
kind = "plain" if plain else "penguin"
if traced:
    stream = (out / f"{scene}.trace").open("x")
failed = False
for turn in range(rounds):
    for group in groups:
        try:
            GROUPS[group]()
        except Exception:
            import traceback
            print("FAILED", group, flush=True)
            traceback.print_exc()
            if panel:
                print(panel.status.text)
            failed = True
            view.cancel()
            pause()
if traced:
    os._exit(int(failed))
with (out / f"{scene}-{kind}.csv").open("x") as stream:
    log = csv.writer(stream, lineterminator="\n")
    log.writerow(["action", "shown_ms", "longest_ms", "done_ms", "cpu_ms", "paints", "extractions"])
    log.writerows(rows)
if profile:
    import pstats
    pstats.Stats(profiler).strip_dirs().sort_stats("tottime").print_stats(35)
    pstats.Stats(profiler).strip_dirs().sort_stats("cumtime").print_stats(90)
sys.stdout.flush()
os._exit(int(failed))
