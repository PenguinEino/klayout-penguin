# SPDX-License-Identifier: GPL-3.0-or-later
"""Show where the next point of a native drawing can go. See placeable."""
import time

from . import closed_area, native_snap, path_trials, placeable, ui, wording
from .tech import pya

SLICE = 0.008  # Seconds between two turns of the event loop.
BUDGET = 1.2   # Seconds of work for one window. Then a smaller one is tried.
KEY = "A"
DIM = 60


class Placeable(pya.QObject):
    """Owned by the stock preview. Never supplies geometry or a verdict to an edit."""

    def __init__(self, hooks):
        super().__init__()
        self.hooks, self.panel = hooks, hooks.panel
        self.on = hooks.panel.details.checked
        self.veil = True  # The area of ``follow`` is faint and needs no details.
        self.marks = []
        self.lines = closed_area.Lines()
        self.canvas = self.view = None
        self.points, self.tool = [], None
        self.timer = pya.QTimer()
        self.timer.singleShot = True
        self.timer.timeout += self._tick
        self.key = self.request = self.work = self.area = self.window = None
        self.text = self.failure = ""
        self.source = self.shown = None
        self.panel.timer.timeout += self._check

    # Input from the preview

    def clicked(self, tool, shape):
        """A native click that was not refused. It is the only source of fixed points."""
        name, _, start = tool.partition("-")
        self.tool = name
        if start:
            self.points = [shape.box.p1 if shape.is_box() else next(shape.path.each_point())]
        elif shape.is_path():
            self.points = list(shape.path.each_point())

    def hover(self, ed, tool, layer, width):
        """Before the first point."""
        self._ask("start", ed, ed.base, tool, layer, [], width)

    def drawing(self, layer, shape, path):
        """After each native preview of the drawing in progress."""
        ed, tool = self.hooks.ed, self.hooks.ed.view.mode_name()
        points = self.points if self.tool == tool else []
        if tool == "path":
            points = list(path.each_point())[:-1] if path is not None else []
            placed = self.hooks.placed
            if len(placed) > 1 and points[:len(placed)] == placed:
                points = list(placed)  # The corner after them follows the pointer.
        elif tool == "box":
            box = shape.bbox()
            if not points or points[0] not in (box.p1, box.p2, pya.Point(box.left, box.top),
                                               pya.Point(box.right, box.bottom)):
                points = []  # Shift draws around a center.
        if not points or ed.view.get_config("combine-mode") not in ("", "add"):
            self.clear()
            return
        self._ask("next", ed, self.hooks.work, tool, layer, points, path if tool == "path" else None)

    def unjudged(self, ed, layer):
        """A layer without a local check of its rules."""
        self.clear()
        if self.on:
            self.text = wording.pick(f"{layer} の置ける範囲は未判定", f"Placeable area on {layer} not checked")

    def follow(self, ed, source):
        """Show an area that its owner has already computed for the net of the drawing."""
        if source.area is None:
            self.clear()
            return
        self._own(ed, source)
        if self.veil and self.shown is not source.area:
            self._erase()
            self.shown = source.area
            window, lit = source.lit()
            self.window = window
            self.panel.spotlight.show("place", ed.view, [p.to_dtype(ed.dbu) for p in lit.each()],
                                      closed_area.LOOK.veil)
            self.lines.show(ed.view, source.area, ed.dbu)

    def wait(self, ed, source):
        """Before the first point there is no area yet, but the key already works."""
        self._own(ed, source)
        if self.shown is not None:
            self._erase()

    # State

    def _own(self, ed, source):
        if self.source is None or self.view != ed.view:
            self.clear()
            self.source = source
            self._watch(ed.view)

    def _watch(self, view):
        self.view = view
        view.on_viewport_changed += self._moved
        self.canvas = self.panel.tracking._canvas()
        if self.canvas is not None:
            self.canvas.installEventFilter(self)

    def clear(self):
        self.timer.stop()
        self._erase()
        self.source = None
        self.key = self.request = self.work = self.area = self.window = None
        self.text = self.failure = ""
        if self.view is not None:
            if not self.view._destroyed():
                self.view.on_viewport_changed -= self._moved
            self.view = None
        if self.canvas is not None:
            if not self.canvas._destroyed():
                self.canvas.removeEventFilter(self)
            self.canvas = None

    def _erase(self):
        self.shown = None
        self.panel.clear(self.marks)
        self.panel.spotlight.clear("place")
        self.lines.clear()

    @property
    def busy(self):
        return self.work is not None or self.timer.isActive()

    def _ask(self, stage, ed, base, tool, layer, points, form):
        view = ed.view
        if tool == "path" and stage == "next":
            shape = form.width, form.bgn_ext, form.end_ext, form.is_round()
        else:
            shape = form
        fixed = tuple((p.x, p.y) for p in points)
        key = (stage, id(ed), id(base), tool, layer, len(points), fixed, shape, ed.mode, self.panel.snap.checked,
               path_trials.settings(view), view.get_config("edit-connect-angle-mode"))
        if key == self.key:
            return
        self.clear()
        self.key, self.request = key, (stage, ed, base, tool, layer, list(points), form)
        self._watch(view)
        if self.on:
            self.timer.start(0)

    def _moved(self, *_):
        """Panned or zoomed. The old area stays only while it covers the view."""
        if self.source is not None:
            # The next motion brings the area of the new window.
            if self.shown and not self.view.box().to_itype(self.source.hooks.work.dbu).inside(self.window):
                self._erase()
            return
        if self.request is None:
            return
        ed = self.request[1]
        if self.window is None or not ed.view.box().to_itype(ed.dbu).inside(self.window):
            self._erase()
        if self.on:
            self.work = None
            self.timer.start(120)

    def _check(self):
        if self.request is None:
            return
        try:
            stage, ed, base, tool = self.request[:4]
            alive = (self.hooks._active(ed) and ed.view.mode_name() == tool and not ed.view.is_transacting()
                     and (self.hooks.ed is ed if stage == "next" else self.hooks.ed is None and ed.base is base
                          and not ed.dirty))
        except Exception:
            alive = False
        if not alive:
            self.clear()

    def _current(self):
        stage, ed, base, *_ = self.request
        if not self.hooks._active(ed) or ed.view.is_transacting():
            return False
        return self.hooks.work is base if stage == "next" else not ed.dirty and ed.base is base

    def toggle(self):
        if self.source is not None:
            self.veil = not self.veil
            if self.veil:
                self.panel.tracking.refresh()
            else:
                self._erase()
            self.panel.say(wording.pick("入れない領域の表示: ", "Closed area: ")
                           + (wording.pick("入", "on") if self.veil else wording.pick("切", "off")) + f" · {KEY}", short="")
            return
        self.panel.details.checked = not self.on
        self.panel.say(wording.pick("詳しい表示: ", "Details: ")
                       + (wording.pick("入", "on") if self.on else wording.pick("切", "off")) + f" · {KEY}")

    def switch(self, on):
        self.on = on
        if self.on:
            if self.request is not None:
                self.timer.start(0)
        else:
            self.timer.stop()
            self.work = None
            if self.source is None:
                self._erase()
        self.text = ""

    def eventFilter(self, obj, event):
        try:
            ev = pya.QEvent
            kind = event.type()
            if kind not in (ev.ShortcutOverride, ev.KeyPress) or obj != self.canvas:
                return False
            if (kind == ev.KeyPress and event.key() == int(pya.Qt.Key_Backspace) and len(self.points) > 1):
                self.points = self.points[:-1]
                return False
            if event.key() != ord(KEY) or event.modifiers != pya.Qt.NoModifier:
                return False
            if kind == ev.ShortcutOverride:
                event.accept()
            elif not event.isAutoRepeat():
                self.toggle()
            return True
        except Exception as exc:
            pya.Logger.warn(f"Placeable area key unavailable · {exc}")
            return False

    # Calculation

    def _start(self, scale=1.0):
        stage, ed, base, tool, layer, points, form = self.request
        # Whole view and a margin, so that a short pan needs no new area.
        view = ed.view.box().to_itype(ed.dbu)
        window = view.enlarged(view.width() // 4, view.height() // 4)
        if scale < 1:
            center = points[-1] if points else view.center()
            if self.panel.tracking.pointer is not None and self.panel.tracking.pointer_view == ed.view:
                center = self.panel.tracking.pointer.to_itype(ed.dbu)
            small = pya.Box(center, center).enlarged(round(window.width() * scale / 2), round(window.height() * scale / 2))
            window = small & window
            if window.empty():
                window = small
        self.scale, self.pending, self.spent = scale, window, 0.0
        steps = native_snap.pitches(ed)
        step = max(steps)
        if stage == "start":
            half = 0
            if tool == "path":
                least = base.rules[layer].width
                half = round(form / ed.dbu)
                if self.panel.snap.checked and ed.snaps:
                    half = max(half, least)
            return placeable.starting(ed, base, layer, tool, half, window)
        from . import landmarks
        pixel = landmarks.pixel_size(ed) / ed.dbu
        loose = ed.snaps and self.panel.snap.checked
        # The tool straightens this much by itself. Otherwise only the exact direction counts.
        tolerance = round((8 if loose else 1.5) * pixel)
        drawing = placeable.Drawing(self.hooks, tool, points, form.dup() if form is not None else None)
        return placeable.next_point(drawing, window, step, native_snap.polygon_mode(ed), tolerance)

    def _tick(self):
        if self.request is None:
            return
        try:
            if not self._current():
                self.clear()
                return
            begun = time.monotonic()
            if self.work is None:
                self.work = self._start()
            while time.monotonic() - begun < SLICE:
                next(self.work)
            self.spent += time.monotonic() - begun
            if self.spent > BUDGET:
                raise placeable.Crowded("Time")
            self.timer.start(0)
        except StopIteration as done:
            self.work = None
            self._show(done.value)
        except placeable.Crowded as exc:
            self.work = None
            if self.scale > 0.1:
                self._erase()
                self.work = self._start(self.scale / 3)
                self.timer.start(0)
            else:
                self._fail(exc)
        except Exception as exc:
            self._fail(exc)

    def _fail(self, exc):
        self.work = self.area = self.window = None
        self._erase()
        self.failure = str(exc)
        self.text = wording.pick("置ける範囲は未判定", "Placeable area not checked")
        self._say()

    def _say(self):
        self.hooks.append(self.text)

    def _show(self, area):
        self._erase()
        ed = self.request[1]
        self.area, self.window = area, self.pending
        dbu = ed.dbu
        lit = [p.to_dtype(dbu) for p in area.lit.each()]
        self.panel.spotlight.show("place", ed.view, lit, DIM)
        frame = [pya.Region(self.window).edges()]
        for poly in (area.lit.edges() - frame[0]).each():
            self._mark(poly.to_dtype(dbu), ui.TEAL, 1, style=2)
        for edge, _ in area.contacts:
            self._mark(edge.to_dtype(dbu), ui.GOLD, 2, style=2)
        for limit in area.limits:
            self._limit(ed, limit)
        self.text = wording.pick(f"明るい所に置けます · {KEY} で表示を切替", f"Bright = placeable · {KEY} toggles")
        self._say()

    def _limit(self, ed, limit):
        dbu = ed.dbu
        if limit.fault is None:
            for edge in limit.peer.polygon.each_edge():
                self._mark(edge.to_dtype(dbu), ui.GOLD, 2)
            return
        fault = limit.fault
        for edge in fault.edges:
            if not edge.is_degenerate():
                self._mark(edge.to_dtype(dbu), ui.GOLD, 3)

    def _mark(self, shape, color, width, style=0):
        marker = pya.Marker(self.view)
        marker.color, marker.line_width, marker.line_style = color, width, style
        marker.dither_pattern, marker.vertex_size = 1, 0
        marker.set(shape)
        self.marks.append(marker)
