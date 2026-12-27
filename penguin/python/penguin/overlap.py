# SPDX-License-Identifier: GPL-3.0-or-later
"""Choose among the objects that overlap under the pointer.

An ordinary click takes what click_choice leaves of the stack, and lists it
only if that is still unclear. W always lists everything. What can be selected
follows a native click: visible layers, enabled object types, hierarchy levels.
"""
from typing import NamedTuple

import pya

from . import click_choice, keys, landmarks, schematic
from .tech import current
from .wording import pick, reason

SLACK = 3  # Logical pixels. KLayout itself starts a drag after five.
LIMIT = 60  # A longer menu does not fit on the screen.
COLOR = 0xFFFFFF
DEVICE, WIRE, CUT, SHAPE, LABEL = range(5)
_TYPES = {"Polygons": "polygon", "Boxes": "box", "Texts": "text", "Paths": "path", "Instances": "instance"}


class Candidate(NamedTuple):
    path: object  # pya.ObjectInstPath
    kind: int
    text: str
    outline: object  # DPolygon in the view
    key: tuple  # Content, to recognize a reused database slot
    net: str = ""  # Of a wire, once it is known


def _enabled():
    """The object types checked in Edit > Select."""
    menu, found = pya.MainWindow.instance().menu(), set()
    for item in menu.items("edit_menu.select_menu"):
        action = menu.action(item)
        if action.is_checkable() and action.is_checked():
            found.add(_TYPES.get(action.title))
    return found


def _kind_of(shape):
    if shape.is_text():
        return "text"
    return "box" if shape.is_box() else "path" if shape.is_path() else "polygon" if shape.is_polygon() else None


def _on(view, name):
    return view.get_config(name) not in ("false", "0")


def visible_layers(view, index):
    if hasattr(view, "visible_layer_indices"):
        return set(view.visible_layer_indices(index))
    return {node.layer_index() for node in view.each_layer()
            if not node.has_children() and landmarks.visible(view, node) and node.valid
            and node.cellview() == index and node.layer_index() >= 0}


def describe(path):
    top = path.path
    steps = tuple((str(s.inst()), s.inst().prop_id, s.ia(), s.ib()) for s in top)
    return steps if path.is_cell_inst() else (*steps, path.layer, str(path.shape), path.shape.prop_id)


def _text_box(view, text, dpix, dbu):
    """Roughly the drawn text. The native box is not available to scripts."""
    height = (float(view.get_config("default-text-size") or 0) or 10 * dpix) / dbu
    lines = text.string.split("\n")
    width = 0.8 * height * max(map(len, lines))
    at = text.trans.disp
    left = {pya.Text.HAlignCenter: -width / 2, pya.Text.HAlignRight: -width}.get(text.halign, 0)
    low = {pya.Text.VAlignCenter: -height / 2, pya.Text.VAlignTop: -height}.get(text.valign, 0)
    return pya.DBox(at.x + left, at.y + low, at.x + left + width, at.y + low + height * len(lines)).to_itype()


def pixel(view):
    """Microns per logical screen pixel, including Retina displays."""
    window = pya.MainWindow.instance().windowHandle()
    return (window.devicePixelRatio() if window is not None else 1) / view.viewport_trans().mag


def find(view, point):
    """Everything a click at this point could select, as (path, outline)."""
    cv = view.active_cellview()
    if not cv.is_valid():
        return []
    layout, cell, index = cv.layout(), cv.cell, cv.index()
    reach = pixel(view) * float(view.get_config("search-range") or 5)
    context, scale = cv.context_dtrans(), pya.CplxTrans(layout.dbu)
    back = pya.VCplxTrans(scale.inverted() * context.inverted())
    area = back * pya.DBox(point, point).enlarged(reach)
    # Levels count from the context cell, like the hierarchy selection.
    deep = len(cv.context_path)
    low, high = max(0, view.min_hier_levels - deep), view.max_hier_levels - deep
    if view.get_config("edit-top-level-selection") == "true":
        high = min(high, 1)
    if high <= 0:
        return []
    inside = view.get_config("sel-inside-pcells-mode") == "true"
    types, layers = _enabled(), visible_layers(view, index)
    closed = {}

    def opened(path):
        """Can a click reach the contents of every cell on this path?"""
        for step in path:
            i = step.inst().cell_index
            if i not in closed:
                child = layout.cell(i)
                closed[i] = (child.is_proxy() and not inside or view.is_cell_hidden(i, index)
                             or child.is_ghost_cell() and child.is_empty())
            if closed[i]:
                return False
        return True

    def result(steps, item=None, layer=None):
        path = pya.ObjectInstPath()
        path.cv_index, path.top = index, cell.cell_index()
        path.path = steps
        if item is not None:
            path.layer, path.shape = layer, item
        return path

    found = []
    if types & {"polygon", "box", "path", "text"}:
        texts = "text" in types and _on(view, "text-visible")
        for layer in layers:
            it = cell.begin_shapes_rec_touching(layer, area.enlarged(1) if not texts else
                                                area.enlarged(round(50 * reach / layout.dbu)))
            it.min_depth, it.max_depth = low, high - 1
            while not it.at_end():
                shape, trans = it.shape(), it.trans()
                kind = _kind_of(shape)
                if kind in types and (kind != "text" or texts) and opened(steps := it.path()):
                    if kind == "text":
                        box = _text_box(view, shape.text, pixel(view), layout.dbu)
                        outline = pya.Polygon(box).transformed(trans)
                    else:
                        outline = shape.polygon.transformed(trans)
                    if outline.touches(area):
                        found.append((result(steps, shape, layer), context * scale * outline))
                it.next()
    if "instance" in types:
        normal, ghosts = _on(view, "inst-visible"), _on(view, "ghost-cells-visible")
        drawn = layers | {layout.error_layer()}
        if _on(view, "guiding-shape-visible"):
            drawn.add(layout.guiding_shape_layer())
        arrays = set()
        it = cell.begin_instances_rec_touching(area)
        it.min_depth, it.max_depth = low, high - 1
        while not it.at_end():
            steps, inst = it.path(), it.current_inst_element().inst()
            child = inst.cell
            ghost = child.is_ghost_cell() and child.is_empty()
            if (ghosts if ghost else normal) and opened(steps):
                whole = (ghost or len(steps) == high - 1 and high == view.max_hier_levels - deep
                         or view.is_cell_hidden(child.cell_index(), index) or child.bbox().empty())
                box = child.bbox() if whole else pya.Box()
                if not whole:
                    for layer in drawn:
                        box += child.bbox(layer)
                full = it.trans() * it.inst_trans()
                hit = area.contains(full * pya.Point()) if box.empty() and whole else (
                    not box.empty() and pya.Polygon(box).transformed(full).touches(area))
                # An editable array is selected as a whole.
                path = result([*steps, pya.InstElement.new_i(inst)])
                if hit and (key := describe(path)) not in arrays:
                    arrays.add(key)
                    bounds = inst.bbox() if whole else pya.Box()
                    if not whole:
                        for layer in drawn:
                            bounds += inst.bbox(layer)
                    outline = pya.Polygon(bounds).transformed(it.trans())
                    found.append((path, context * scale * outline))
            it.next()
    return found


def _size(box):
    return f"{box.width():.6g} × {box.height():.6g} µm"


def _is_device(inst):
    uid = inst.property(schematic._ID)
    return inst.cell.is_proxy() or schematic.instance_name(inst) is not None and not uid.endswith(":block")


def _place(steps):
    """The schematic path where there is one, else the cell names."""
    return "/".join(schematic.instance_name(s.inst()) or s.inst().cell.basic_name() for s in steps)


def _instance_text(path):
    inst = path.path[-1].inst()
    master = inst.cell.pcell_declaration() and inst.cell.basic_name() or inst.cell.name
    array = f" · {inst.na} × {inst.nb}" if inst.is_regular_array() else ""
    name = _place(path.path)
    return (f"{name} · {master}" if schematic.instance_name(inst) else name) + array


def _technology(cv):
    """The displayed process is independent of whether we can probe nets."""
    try:
        tech = current(cv.cell)
    except ValueError:
        return None
    return tech if not cv.technology or cv.technology == tech.name else None


def _layer_name(layout, tech, layer):
    info = layout.get_info(layer)
    if tech is not None:
        pair = info.layer, info.datatype
        for table in (tech.layers, tech.labels):
            for name, spec in table.items():
                if spec == pair:
                    return name, table is tech.layers
    return info.name or str(info), False


def candidates(view, point, ed=None):
    """Rows for the menu. The net comes from the extraction of an attached layout."""
    cv = view.active_cellview()
    if not cv.is_valid() or not cv.cell:
        return []
    layout, tech = cv.layout(), _technology(cv)
    linked = (ed is not None and ed.view == view and not ed.dirty and not view.is_transacting()
              and cv.cell == ed.top and not cv.context_path and ed.base.tech is tech)
    rows = []
    for path, outline in find(view, point):
        size = _size(outline.bbox())
        if path.is_cell_inst():
            text = pick("素子", "Device") if _is_device(path.path[-1].inst()) else pick("セル", "Cell")
            rows.append((Candidate(path, DEVICE, f"{text}   {_instance_text(path)} · {size}", outline,
                                   describe(path)), 0))
            continue
        shape, net = path.shape, ""
        name, known = _layer_name(layout, tech, path.layer)
        routing = known and name in tech.routing
        if shape.is_text():
            kind, word, note = LABEL, pick("ラベル", "Label"), f" · {shape.text_string}"
        else:
            note = ""
            if routing:
                kind, word = WIRE, pick("配線", "Wire")
            elif known and name in tech.cut_metals:
                kind, word = CUT, pick("ビア", "Via")
            else:
                kind, word = SHAPE, pick("図形", "Shape")
            if linked and known and name in ed.base._conductors:
                nets = ed.base.probe(name, shape.polygon.transformed(path.trans()).point_hull(0))
                net = next(iter(nets)) if len(nets) == 1 else ""
                note = " · " + (", ".join(sorted(nets)) or pick("ネット不明", "no net"))
            note += " · " + size
        if path.path:
            inside = _place(path.path)
            note += pick(f" · {inside} の中", f" · in {inside}")
        rows.append((Candidate(path, kind, f"{word}   {name}{note}", outline, describe(path), net),
                     -tech.routing.index(name) if routing else 0))
    rows.sort(key=lambda row: (row[0].kind, len(row[0].path.path), row[1], row[0].outline.area(), row[0].text))
    return [row for row, _ in rows]


class Picker(pya.QObject):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.menu = self.view = None
        self.rows, self.marks, self.hint = [], [], []
        self.canvas = self.press = self.watched = None
        self.generation = 0
        self.add = False
        self.timer = pya.QTimer(panel.widget)
        self.timer.singleShot = True
        self.timer.timeout += self._clicked
        self.action = pya.Action()
        self.action.title = pick("重なった候補から選ぶ", "Select From Overlapping")
        self.action.on_triggered = self._trigger
        keys.insert("edit_menu.selection_menu.end", "penguin_overlap", self.action, "W")
        panel.window.on_current_view_changed += self._switched
        panel.timer.timeout += self.watch

    # Opening

    def watch(self):
        """Follow the canvas of the current view, once it is on screen."""
        view = self.panel.window.current_view()
        if view is None or view == self.watched:
            return
        canvas = self.panel.tracking._canvas()
        if canvas is not None:
            self.canvas, self.watched = canvas, view
            canvas.installEventFilter(self)
            view.on_transient_selection_changed += self._hover
            # A selection observer can hide an object between the native
            # release and _clicked. Discard the saved selection even when
            # the overlap menu has not opened yet.
            for event in self._changes(view):
                event += self.forget

    @staticmethod
    def _changes(view):
        return (view.on_geometry_changed, view.on_cellview_changed, view.on_active_cellview_changed,
                view.on_cell_visibility_changed, view.on_layer_list_changed, view.on_current_layer_list_changed)

    def forget(self, *_):
        """A click in progress or a menu must never restore an object we just hid."""
        self.generation += 1
        self.timer.stop()
        self._unmark(self.hint)
        self.press = None
        self.close()

    def _switched(self, *_):
        self.forget()
        view, self.watched = self.watched, None
        if view is not None and not view._destroyed():
            view.on_transient_selection_changed -= self._hover
            for event in self._changes(view):
                event -= self.forget
        if self.canvas is not None and not self.canvas._destroyed():
            self.canvas.removeEventFilter(self)
        self.canvas = None

    def _ready(self, view):
        return (view is not None and not view._destroyed() and view.active_cellview().is_valid()
                and view.mode_name() == "select" and not view.is_transacting())

    def _current(self, view, generation):
        return (self.generation == generation and self._ready(view)
                and view == self.watched == self.panel.window.current_view())

    def _trigger(self, *_):
        # Like a click, W can select a port directly. Leave the panel free
        # to complete the selection of its pad and label synchronously.
        if not self.panel.busy:
            try:
                self.key()
            except Exception as exc:
                self.panel.say(reason(exc), True)

    def key(self):
        self.watch()  # W may precede the first timer tick in this view.
        view = self.panel.window.current_view()
        if not self._ready(view):
            raise ValueError(pick("Select ツールに切り替えてから、W を押してください", "Switch to Select, then press W"))
        point = self.panel.tracking.pointer
        if point is None or self.panel.tracking.pointer_view != view or not view.box().contains(point):
            raise ValueError(pick("図形の上にポインターを置いてから、W を押してください",
                                  "Point at the objects, then press W"))
        rows = candidates(view, point, self.panel.ed)
        if len(rows) > 1:
            self.open(view, point, rows)
        elif rows:
            self.accept(rows[0], view, point)
        else:
            self.panel.say(pick("ここに選べる図形はありません", "Nothing to select here"))

    def _clicked(self):
        """After the native click: correct what it took, or ask."""
        click, self.press = self.press, None
        view = self.panel.window.current_view()
        if click is None or click[0] != view or not self._ready(view):
            return
        _, _, point, before, add = click
        taken = view.object_selection
        if view.selection_size() != len(taken):
            return  # A ruler or image is closer.
        try:
            rows = click_choice.guess(view, point, candidates(view, point, self.panel.ed), pixel(view))
        except (RuntimeError, ValueError):
            return
        before = [p for p in before if p.is_valid(view)]
        generation = self.generation
        if len(rows) == 1:
            if not add and len(taken) == 1 and describe(taken[0]) == rows[0].key:
                return
            if add:
                view.object_selection = before
            if self._current(view, generation):
                self.accept(rows[0], view, point, add)
        elif rows:
            view.object_selection = before  # Esc leaves it like this.
            self.panel.selection_changed()
            if self._current(view, generation):
                self.panel.call(self.open, view, point, rows, add)

    def _hover(self, *_):
        """Highlight what a click would take, not what KLayout would."""
        self._unmark(self.hint)
        view, point = self.watched, self.panel.tracking.pointer
        if (view is None or view != self.panel.window.current_view() or not self._ready(view) or point is None
                or not view.has_transient_object_selection()):
            return
        try:
            rows = click_choice.guess(view, point, candidates(view, point, self.panel.ed), pixel(view))
        except (RuntimeError, ValueError):
            return
        shown = [describe(p) for p in view.each_object_selected_transient()]
        if len(rows) == 1 and shown != [rows[0].key]:
            generation = self.generation
            view.clear_transient_selection()
            if self._current(view, generation):
                self.hinted = rows[0]
                self._mark(rows[0], self.hint, 1)

    def open(self, view, point, rows, add=False):
        generation = self.generation
        self.close()
        if not self._current(view, generation):
            return
        view.clear_transient_selection()
        if not self._current(view, generation):
            return
        self.view, self.point, self.rows, self.add = view, point, rows, add
        self.adding = add  # Shift was held for the click already.
        self.menu = menu = pya.QMenu(self.panel.window)
        menu.objectName = "penguin_overlap_menu"
        menu.installEventFilter(self)
        self.actions = []
        for row in rows[:LIMIT]:
            action = pya.QAction(row.text.replace("&", "&&"), menu)
            action.hovered += lambda *_, row=row: self.show(row)
            action.triggered += lambda *_, row=row: self.accept(row)
            self.actions.append(action)
        if len(rows) > LIMIT:
            rest = pya.QAction(pick(f"ほか {len(rows) - LIMIT} 個 · 拡大してください",
                                    f"{len(rows) - LIMIT} more · zoom in"), menu)
            rest.enabled = False
            self.actions.append(rest)
        menu.addActions(self.actions)
        menu.aboutToHide += self._hidden
        self.panel.say(pick(f"候補 {len(rows)} 個 · クリックで選択 · Shift で追加 · Esc で閉じる",
                            f"{len(rows)} objects · Click selects · Shift adds · Esc closes"))
        spot = view.viewport_trans() * point
        scale = view.viewport_width() / self.canvas.width if self.canvas else 1
        at = pya.QPoint(round(spot.x / scale) + 12,
                        (self.canvas.height if self.canvas else view.viewport_height()) - round(spot.y / scale) + 12)
        menu.popup(self.canvas.mapToGlobal(at) if self.canvas else at)

    # While open

    def show(self, row):
        if self.view is None or self.view._destroyed() or not any(r is row for r in self.rows):
            return
        self._unmark()
        self._mark(row, self.marks, 3)

    def _mark(self, row, marks, width):
        marker = pya.Marker(self.view if marks is self.marks else self.watched)
        marker.color, marker.line_width, marker.dither_pattern = COLOR, width, 3 if marks is self.marks else 1
        marker.set(row.outline)
        marks.append(marker)

    def _unmark(self, marks=None):
        marks = self.marks if marks is None else marks
        while marks:
            marker = marks.pop()
            if not marker._destroyed():
                marker._destroy()

    def _hidden(self, *_):
        # Qt hides the menu before it triggers the chosen action. Keep the rows.
        self._unmark()

    def close(self, *_):
        """Forget the objects as soon as anything they refer to can have changed."""
        self._unmark()
        self.rows = []
        self.view = None
        menu, self.menu = self.menu, None
        if menu is not None and not menu._destroyed():
            menu.hide()
            menu.deleteLater()

    def accept(self, row, view=None, point=None, add=False):
        def changed():
            self.panel.say(pick("レイアウトが変わりました。もう一度選んでください", "The layout changed. Select again"), True)

        if view is None:
            # A queued action must belong to this menu, even if the same
            # point has already opened another one.
            if not any(r is row for r in self.rows):
                return changed()
            view, point, add = self.view, self.point, self.add
        generation = self.generation
        self.close()
        if not self._current(view, generation) or not row.path.is_valid(view) or describe(row.path) != row.key:
            return changed()
        if not add:
            view.clear_selection()  # Rulers and images too, like a click.
            # Clearing a selection calls observers synchronously. They can
            # switch views, change layers, edit geometry or make a new pick.
            if not self._current(view, generation) or view.has_selection():
                return changed()
        if not any(p == row.path and describe(p) == row.key for p, _ in find(view, point)):
            return changed()
        if add:
            kept = [p for p in view.object_selection if p.is_valid(view) and describe(p) != row.key]
            view.object_selection = [*kept, row.path]
        else:
            view.object_selection = [row.path]
        self.panel.say(row.text)
        # The Python setter does not emit the native signal.
        self.panel.selection_changed()

    def eventFilter(self, obj, event):
        # No Python exception may cross the native Qt event dispatcher.
        try:
            self._handle(obj, event)
        except Exception:
            self.timer.stop()
            import traceback
            traceback.print_exc()
        return False

    def _handle(self, obj, event):
        ev, qt = pya.QEvent, pya.Qt
        kind = event.type()
        if self.menu is not None and obj == self.menu:
            if kind in (ev.MouseButtonRelease, ev.KeyPress):
                mods = event.modifiers  # A method of key events only.
                mods = mods() if callable(mods) else mods
                self.add = self.adding or bool(mods.to_i() & qt.ShiftModifier.to_i())
            return
        if kind == ev.MouseButtonPress:
            self.timer.stop()
            self.press = None
            self._unmark(self.hint)
            view, shift = self.panel.window.current_view(), event.modifiers == qt.ShiftModifier
            if (event.button() == qt.LeftButton and (shift or event.modifiers == qt.NoModifier)
                    and self._ready(view) and self.panel.passing.tab_at(event.pos()) is None):
                pos = event.pos()
                scale = view.viewport_width() / obj.width
                point = view.viewport_trans().inverted() * pya.DPoint(pos.x * scale,
                                                                      (obj.height - 1 - pos.y) * scale)
                self.press = view, pos, point, view.object_selection, shift
        elif self.press is not None and not self.timer.isActive():
            if kind == ev.MouseMove:
                delta = event.pos() - self.press[1]
                if max(abs(delta.x), abs(delta.y)) > SLACK:
                    self.press = None  # A selection box
            elif kind == ev.MouseButtonRelease and event.button() == qt.LeftButton:
                self.timer.start(0)  # KLayout takes the click first.
            elif kind in (ev.MouseButtonDblClick, ev.KeyPress, ev.FocusOut):
                self.press = None
        elif kind in (ev.MouseButtonDblClick, ev.Leave):
            self.timer.stop()
            self.press = None
            self._unmark(self.hint)


picker = None


def install(panel):
    global picker
    if picker is None:
        picker = Picker(panel)
