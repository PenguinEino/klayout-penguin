# SPDX-License-Identifier: GPL-3.0-or-later
"""A guide through what Penguin adds to KLayout, in a drawing of its own (#550).

It opens once by itself, at the first start without a file, and from Assist at any time. It only
looks: each step is over when the user has done it, seen in the state that the tools leave anyway.
It never ends a drawing, changes a tool or takes the keyboard. While it is closed nothing of it runs.
"""
import itertools
import json
from pathlib import Path
import shutil
import subprocess
import traceback

from . import dimension, editor, placement, programs, schematic, tour_card, wording
from .tech import pya

# Everything that the guide says, Japanese and English.
TEXTS = {
    "place": ("Placeで回路図の素子を置きます。\nつなぐ相手への線が出ています。",
              "Click Place to add schematic devices.\nFlight lines show where they connect."),
    "stop": ("PathでM1を別の配線に向けて引くと、\n最小間隔で止まります。",
             "Draw M1 with Path toward another wire.\nIt stops at minimum spacing."),
    "via": ("配線中にVを押してクリックすると、\nM2に移ります。Enterで確定します。",
            "While routing, press V and click.\nPlaces a via to M2. Enter finishes."),
    "mark": ("右の素子を選んで左へ寄せすぎると、\n赤枠が出て「…」で違反が分かります。",
             "Select and drag the right MOS too close.\nA red box appears; click … to see why."),
    "check": ("DRCを押すとPDKの公式検査が走り、\n結果の行から違反の場所へ移れます。",
              "Click DRC for the official PDK check.\nSelect a row to jump to the violation."),
    "skip": ("スキップ",
             "Skip"),
    "close.tip": ("閉じても、ツールバーのAssistからまた開けます。",
                  "Close. Reopen from Assist on the toolbar."),
    "done": ("案内はここまでです。\nAssistからまた開けます。",
             "That's the tour.\nYou can reopen it from Assist."),
    "menu": ("機能案内を開く",
             "Open feature tour"),
    "tab": ("練習用",
            "Practice"),
}
SEEN = "penguin-tour-seen"  # A file beside the settings. Those are written only when KLayout ends in order.
FOLDER = Path(__file__).with_name("practice")
CELL = "CurrentMirror"
DWELL = 5  # Beats for which a finished step stays, so that it can be seen what has ended it.

# The places in the practice drawing, in micron.
DEVICES = {"M1": (0, 0), "M2": (12, 0)}
WAITING = {"M1": (-18, 9), "M2": (-18, -1)}
PORTS = {"REF": (0, 18), "OUT": (12, 18), "GND": (0, -8)}
WIRE = (0, 18), (0, 7.5), (18, 7.5)  # REF, across the way from OUT to its transistor.
WIDTH = 1.8
START, ACROSS, CUT = (12, 18), (12, 7.5), (12, 12.5)
SHOWN = pya.DBox(-25, -12, 27, 21.5)


def words(key):
    return wording.pick(*TEXTS[key])


def _home():
    return Path(pya.Application.instance().application_data_path())


def seen():
    return (_home() / SEEN).exists()


def remember():
    try:
        (_home() / SEEN).touch()
    except OSError:
        pass  # A folder that cannot be written. The guide opens again.


def scripted(arguments):
    """Runs of a script, and those that keep no settings, are no first use."""
    return any(a in ("-r", "-rr", "-z", "-zz", "-b", "-nc") for a in arguments)


def _own(root):
    """A folder with the schematic as it came. One that the user has edited stays, and the next one is used."""
    given = (FOLDER / f"{CELL}.sch").read_bytes()
    for folder in itertools.chain([root], (root / str(k) for k in itertools.count(2))):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{CELL}.sch"
        if not path.exists():
            shutil.copyfile(FOLDER / path.name, path)
        if path.read_bytes() == given:
            return folder.resolve()


def practice(folder):
    """The schematic in a folder of its own. Without Xschem, what it would export comes with it."""
    source = _own(Path(folder)) / f"{CELL}.sch"
    if not programs.packaged() or programs.find_xschem():
        try:
            return schematic.read(source)
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            traceback.print_exc()  # Xschem does not run here. The guide does not need it before LVS.
    project = json.loads((FOLDER / f"{CELL}.json").read_text(encoding="utf-8"))
    project.update(source=str(source), revision=schematic._hash(source), symbols={},
                   header_symbol=str(source.with_suffix(".sym")))
    schematic._validate(project)
    return project


def arrange(top, project):
    """The devices wait on the left. The terminals and one wire are where the steps need them."""
    dbu = top.layout().dbu
    vector = lambda at: pya.Vector(*(round(v / dbu) for v in at))
    for _, name, inst in placement.entries(top, project):
        inst.trans = pya.Trans(inst.trans.angle, inst.trans.is_mirror(), vector(WAITING[name]))
    nets = {schematic._uid(p["name"], "port"): p["net"] for p in project["ports"]}
    for pair in (editor.LAYERS["M1"], editor.LABELS["M1"]):
        for shape in list(top.shapes(top.layout().layer(*pair)).each()):
            net = nets.get(shape.property(schematic._ID))
            if net:
                at = shape.text.trans.disp if shape.is_text() else shape.bbox().center() - pya.Point()
                shape.transform(pya.Trans(vector(PORTS[net]) - at))
    path = pya.DPath([pya.DPoint(*p) for p in WIRE], WIDTH, WIDTH / 2, WIDTH / 2)
    wire = top.shapes(top.layout().layer(*editor.LAYERS["M1"])).insert(path.to_itype(dbu))
    wire.set_property(editor.NET, editor.PREFIX + "REF")


def schematic_units(ed):
    """The devices by name. None if the user has made copies, so that it is open which one is meant."""
    try:
        return [(name, inst) for _, name, inst in placement.entries(ed.top, ed.project)]
    except ValueError:
        return []


def set_layer(view, pair):
    it = view.begin_layers()
    while not it.at_end():
        if (it.current().source_layer, it.current().source_datatype) == pair:
            view.current_layer = it
            return
        it.next()


class Tour:
    """One run through the steps."""
    def __init__(self, panel):
        self.panel, self.window = panel, panel.window
        self.step, self.left, self.over = 0, 0, False
        self.vias = 0
        self.folder = _home() / "practice"  # A saved practice drawing still finds its schematic there.
        self.ed = panel.open_project(practice(self.folder), arrange)
        self.view = self.ed.view
        self.view.title = words("tab")
        set_layer(self.view, editor.LAYERS["M1"])
        self.view.zoom_box(SHOWN)
        panel.verify_folders[self.ed] = self.folder  # The first check would ask for a folder.
        self.mark = tour_card.Mark()
        self.card = None
        self.view.on_viewport_changed += self._moved
        self.tick()

    @property
    def name(self):
        return tour_card.STEPS[self.step]

    @property
    def alive(self):
        return not self.over and not self.view._destroyed() and not self.ed.top._destroyed()

    def show(self):
        """Back to the drawing of the guide."""
        for k in range(self.window.views()):
            if self.window.view(k) == self.view:
                self.window.select_view(k)

    def tick(self):
        """At each beat of the panel, never within a motion of the pointer."""
        if not self.alive:
            return self.close()
        canvas = dimension.canvas(self.view)
        if canvas is None:  # Another tab is in front.
            return self.mark.hide()
        if self.card is None:
            self.card = tour_card.Card(self.view, canvas, lambda: self._guard(self.skip), lambda: self._guard(self.close), words)
        self.vias = min(self.vias, self._vias())  # Undo can take one of an earlier step away.
        if self.left:
            self.left -= 1
            if not self.left:
                return self._next()
        elif getattr(self, "did_" + self.name)():
            self.left = DWELL
        self._draw()

    @staticmethod
    def _guard(run):
        """For the handlers of Qt. An exception that leaves one of them ends KLayout."""
        try:
            run()
        except Exception:
            traceback.print_exc()

    def skip(self):
        if self.alive:
            self._next()

    def _next(self):
        self.left = 0
        if self.step + 1 == len(tour_card.STEPS):
            self.close()
            return self.panel.say(words("done").replace("\n", " "))  # The bottom line has one line.
        self.step += 1
        self.vias = self._vias()
        self._draw()

    def close(self):
        """Take the card away. The drawing stays as it is, also a wire that is not finished."""
        if self.over:
            return
        self.over = True
        self.mark.hide()
        if self.card is not None:
            self.card.destroy()
        if not self.view._destroyed():
            self.view.on_viewport_changed -= self._moved
            self.view.title = ""  # The tab can get a file of the user next.
        if self.panel.tour is self:
            self.panel.tour = None

    # What ends a step

    def did_place(self):
        units = dict(schematic_units(self.ed))
        return (not self.panel.placement.pickup.active and units.keys() >= DEVICES.keys()
                and not any(placement.staged(inst) for inst in units.values()))

    def did_stop(self):
        """The wire on the pointer ends at the border around metal of another net."""
        steer = self.panel.stock_preview.steer
        if not self.drawing() or steer.result is None or steer.border() is None:
            return False
        points = list(steer.result.path.each_point())
        return points[0] != points[-1] and bool(steer.border().hits(points[-1]))

    def did_via(self):
        """Not before the wire has ended: the next step needs the pointer."""
        return self._vias() > self.vias and not self.drawing()

    def did_mark(self):
        return bool(self.panel.passing.notes)

    def did_check(self):
        found = self._findings()
        return found is not None and (found.chosen >= 0 or not found.entries and not self._more())

    def _vias(self):
        return sum(inst.is_pcell() and inst.cell.library() is not None
                   and inst.cell.library().name().startswith("Penguin ") for inst in self.ed.top.each_inst())

    def _findings(self):
        """The list of results of this drawing, or None."""
        found = getattr(self.panel, "findings", None)
        if found is not None and found.report is not None and found.ed is self.ed and found.dialog.isVisible():
            return found

    def _more(self):
        """The other check can still find something. LVS needs Xschem."""
        report = self.panel.report
        return bool(report) and report["lvs_match"] is None and (not programs.packaged() or programs.find_xschem())

    def drawing(self):
        """A wire is on the pointer."""
        hooks = self.panel.stock_preview
        return self.view.mode_name() == "path" and hooks.ed is not None and hooks.ed.view == self.view

    # What to touch next

    def target(self):
        """A widget, a (view of a list, rectangle), a point in micron, or None while the hand is at work."""
        return None if self.left else getattr(self, "next_" + self.name)()

    def next_place(self):
        placing = self.panel.placement
        if placing.pickup.active:
            names = [placing.pickup.names[uid] for uid in placing.pickup.queue[placing.pickup.index]]
            return next((pya.DPoint(*DEVICES[n]) for n in names if n in DEVICES), None)
        return placing.pick if placing.dialog.isVisible() else self.button("Place")

    def next_stop(self):
        if self.view.mode_name() != "path":
            return self.button("Path")
        return pya.DPoint(*(ACROSS if self.drawing() else START))

    def next_via(self):
        if self._vias() > self.vias:
            return None  # Only Enter is left.
        if self.view.mode_name() != "path":
            return self.button("Path")
        return pya.DPoint(*(CUT if self.drawing() else START))

    def next_mark(self):
        passing = self.panel.passing
        if passing.frames and passing.tabs is not None:
            place = next((p for p in passing.tabs.places if p), None)
            return pya.QRect(*place, tour_card.MARK // 2, 8) if place else None
        if self.drawing():
            return None
        if self.view.mode_name() not in ("select", "move"):
            return self.button("Select")
        units = dict(schematic_units(self.ed))
        held = units.get("M2")
        if held is None:
            return None
        at = held.dbbox().center()
        picked = [path.inst() for path in self.view.each_object_selected() if path.is_cell_inst()]
        if "M1" not in units or not any(inst == held for inst in picked):
            return at
        # Once it is selected: the near side of the other one, where it goes to.
        goal = units["M1"].dbbox()
        return pya.DPoint(min(max(at.x, goal.left), goal.right), min(max(at.y, goal.bottom), goal.top))

    def next_check(self):
        if self.panel.job:
            return None
        found = self._findings()
        if found is not None and found.entries:
            for table in found.tables:
                item = self._row(table.tree)
                if item is not None:
                    return table.tree, table.tree.visualItemRect(item)
        report = self.panel.report
        return self.button("LVS" if report and report["lvs_match"] is None and self._more() else "DRC")

    @staticmethod
    def _row(tree):
        """The first whole row on the screen that stands for one place."""
        for k in range(tree.topLevelItemCount):
            item = tree.topLevelItem(k)
            while item.childCount():
                item = item.child(0)
            rect = tree.visualItemRect(item)
            if not rect.isEmpty() and rect.y >= 0:  # The list can be scrolled.
                return item

    def button(self, title):
        try:
            return self.panel.toolbar.button(title)
        except StopIteration:  # The user can hide each of them.
            return None

    # The picture

    def _moved(self, *_):
        if self.alive and self.card is not None and dimension.canvas(self.view) is not None:
            self._guard(self._draw)

    def _draw(self):
        target, canvas, light = self.target(), self.card.canvas, dimension.light(self.view)
        avoid, side = [], tour_card.MARK
        if target is None:
            self.mark.hide()
        elif isinstance(target, pya.DPoint):
            pixel, scale = self.view.viewport_trans() * target, self.view.viewport_width() / canvas.width
            x, y = round(pixel.x / scale) - side // 2, canvas.height - round(pixel.y / scale) - side // 2
            avoid = [pya.QRect(x - side, y - side, 3 * side, 3 * side)]
            self.mark.show(canvas, x, y, side, side, light, halo=True)
        elif isinstance(target, pya.QRect):
            avoid = [target]
            self.mark.show(canvas, target.x - 6, target.y - 6, target.width + 12, target.height + 12, light, halo=True)
        elif isinstance(target, tuple):
            tree, row = target
            self.mark.show(tree.viewport, 0, row.y, tree.viewport.width, row.height, True)
        elif target.isVisible():
            self.mark.show(target.parentWidget(), target.x, target.y, target.width, target.height, True)
        else:
            self.mark.hide()
        avoid += [note.geometry for shown in self.panel.passing.notes for note in shown.parts if not note._destroyed()]
        self.card.show(self.name, self.step + 1, avoid, self._devices(canvas))

    def _devices(self, canvas):
        """The placed devices and the terminals, in pixels."""
        trans, scale = self.view.viewport_trans(), self.view.viewport_width() / canvas.width
        boxes = [inst.dbbox() for _, inst in schematic_units(self.ed)]
        boxes += [pya.DBox(x - 2, y - 2, x + 2, y + 2) for x, y in PORTS.values()]
        for box in boxes:
            box = trans * box
            yield pya.QRect(round(box.left / scale), canvas.height - round(box.top / scale),
                            round(box.width() / scale), round(box.height() / scale))


class First:
    """Opens the guide at the first start, after KLayout's own dialogs. Then, or in the way of a file, it is gone."""
    def __init__(self, panel):
        self.panel = panel
        self.waiting = not scripted(pya.QApplication.arguments()) and not seen()

    def tick(self):
        window, app = self.panel.window, pya.QApplication
        if not self.waiting or not window.isVisible() or self.panel.starting:
            return
        if app.activeModalWidget() is not None or app.activePopupWidget() is not None:
            return  # Each beat of the dialog comes here as well.
        self.waiting = False
        if window.views() or self.panel.recovery.dialog.isVisible():
            return  # The user has something to do. The next start asks again.
        self.panel.call(self.panel.guide)
