# SPDX-License-Identifier: GPL-3.0-or-later
"""Marks that leave by themselves: why a click was refused, and what is wrong with the last edit.

No live red frames (#293). A refusal goes with the next motion of the pointer or after a
few seconds. The violations of an edit go with the next edit or drawing, Esc, Undo and
Redo. Zooming, panning and looking around keep them. A click on one or on its tab says
what it stands for, see trouble_look. Display only: open_edits.troubles, the
Check list and the official DRC and LVS have all violations at any time.
"""
import traceback

from . import dimension, meetings, open_edits, trouble_look
from .tech import pya

SECONDS = 4
_STILL = 4      # Pixels. A hand that presses a button is not quite still.


def _same(a, b):
    """The violation ``a`` in another shape or at another place: it overlaps, or it travelled with a device."""
    return a.box.touches(b.box) or sorted((a.box.width(), a.box.height())) == sorted((b.box.width(), b.box.height()))


def fresh(before, after):
    """The violations that an edit made.

    One that existed before is not new, even if the edit moved, turned, stretched or worsened it.
    Rule, layer and nets have to agree, and each old violation accounts for one that remains.
    """
    left = {}
    for f in before:
        left.setdefault((f.rule, f.kind, f.layer, frozenset(f.nets)), []).append(f)
    rest = []
    for f in after:
        old = left.get((f.rule, f.kind, f.layer, frozenset(f.nets)), [])
        same = next((o for o in old if o.box == f.box), None)
        if same is not None:
            old.remove(same)
        else:
            rest.append(f)
    found = []
    for f in rest:
        old = left.get((f.rule, f.kind, f.layer, frozenset(f.nets)), [])
        same = next((o for o in old if _same(o, f)), None)
        if same is not None:
            old.remove(same)
        else:
            found.append(f)
    return found


def _along(edge, polygon):
    """Does the outline of the polygon run along this edge?"""
    for side in polygon.each_edge():
        length = side.length()
        if length and all(abs(side.distance(p)) <= 1 for p in (edge.p1, edge.p2)):  # A clipped edge is rounded.
            ends = sorted(side.d().sprod(p - side.p1) / length for p in (edge.p1, edge.p2))
            if min(ends[1], length) - max(ends[0], 0) > 1:
                return True
    return False


def involved(ed, before, faults, changed):
    """The violations out of ``faults`` in which a shape of this edit takes part.

    They were there ``before``, maybe elsewhere. ``changed`` has the shapes by layer. A shape that only
    lies on an unchanged violation has no part in it. What other shapes still complete, such as a PMOS
    without its well, is not wrong each time that it moves.
    """
    def mark(f):
        return f.rule, f.kind, f.layer, frozenset(f.nets), f.box

    def takes_part(f):
        edges = [e for e in f.edges if not e.is_degenerate()] or f.edges
        layers, along = changed.keys(), False
        if mark(f) in still:  # One that the edit did alter needs no closer look.
            layers &= {f.layer, *ed.base._neighbors.get(f.layer, ())} if f.rule == "SHORT" else \
                ed.base.process.fault_layers(f)
            along = any(e.length() for e in edges)
        return any(_along(place, s.polygon) if along else s.polygon.touches(place)
                   for place in edges or [f.box] for k in layers
                   for s in changed[k].each_touching(place.bbox() if edges else place))

    still = set(map(mark, before))
    return [f for f in faults if takes_part(f) and (f.blocking or not ed.base._awaits(f, None, True))]


def spots(fault, ed):
    """What to frame for a violation: the edges at fault, not the whole distance to the other side."""
    box, near = fault.box, ed.base._u(2)
    edges = [e for e in fault.edges if not e.is_degenerate()]
    if len(edges) == 2 and min(box.width(), box.height()) > near or fault.kind == "enclosure" and len(edges) == 2:
        if fault.kind == "enclosure":
            # The inner edge, which has the other one on its outside.
            edges = edges[1 if dimension.Figure._swap(fault, edges, None) else 0:][:1]
        return [e.bbox() for e in edges]
    return [] if box.empty() else [box]


class Passing(pya.QObject):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.frames = []
        self.marked = []    # (box, violations) of each frame.
        self.notes = []     # The words of the clicked frame.
        self.tabs = None    # The handle of each frame.
        self.pressed = None
        self.held = False   # The left button went down on a tab. The tool never hears of it.
        self.pointing = False
        self.short = ""     # The words of the refusal. A motion of the live tool does not replace them.
        self.refused = False
        self.canvas = self.start = None
        self.timer = pya.QTimer()
        self.timer.singleShot = True
        self.timer.timeout += self.end_refusal

    # What an edit left

    def edited(self, ed, before, prior=None, drawn=None):
        """After the extraction of a change. ``before`` has the violations until then, None for no edit.

        ``prior`` is the extraction that they come from, and ``drawn`` are the shapes of that time.
        """
        self.clear_frames()
        if before is None or not (ed.free and ed.protect) or ed.dirty:
            return
        margin = ed.base._u(.3)  # An edge alone would be a line.
        now = open_edits.troubles(ed)
        made = fresh(before, now)
        begun = open_edits.unfinished(ed, prior, made)
        shown = [f for f in made if f not in begun]
        old = [f for f in now if not any(f is g for g in made)]
        if old and drawn is not None:
            shown += involved(ed, before, old, meetings.changed(ed.top, ed.base.tech, drawn))
        new = [(f, [b.enlarged(margin) for b in spots(f, ed)]) for f in shown]
        for box in dimension.places([b for _, marks in new for b in marks])[:open_edits.SHOWN]:
            self.marked.append((box, [f for f, marks in new if any(b.inside(box) for b in marks)]))
            self.frames.append(dimension.Tint(ed.view, pya.DPolygon(box.to_dtype(ed.dbu)), dimension.RED, frame=True))
        if self.frames:
            self.tabs = trouble_look.Tabs(ed.view, self.frames)
            self._watch()

    def clear_frames(self):
        self._point(False)
        if self.tabs is not None:
            self.tabs._destroy()
            self.tabs = None
        self.panel.clear(self.frames)
        self.panel.clear(self.notes)
        self.marked = []

    def _ready(self, *modes):
        """The editor if a click can ask in one of these tools. Drawing keeps all its clicks."""
        ed = self.panel.ed
        if (ed and self.frames and ed.view == self.frames[0].view and ed.view.mode_name() in modes
                and not ed.view.is_transacting()):
            return ed

    def tab_at(self, at):
        """The number of the tab that takes a click at this pixel, or None.

        Move and Partial stay on after an edit, so the tabs work there as well.
        """
        if self.tabs is None or self.tabs.at(at.x, at.y) is None or not self._ready("select", "move", "partial"):
            return None
        return self.tabs.at(at.x, at.y)

    def _point(self, on):
        """KLayout sets the cursor of the canvas at every motion, so this one goes above it."""
        if on != self.pointing:
            self.pointing = on
            if on:
                pya.QApplication.setOverrideCursor(pya.QCursor(pya.Qt.PointingHandCursor))
            else:
                pya.QApplication.restoreOverrideCursor()

    def _explain(self, number):
        self.panel.clear(self.notes)
        ed, tabs, (box, faults) = self.panel.ed, self.tabs, self.marked[number]
        self.notes.append(trouble_look.Note(ed.view, trouble_look.text(ed, faults), box, ed.dbu,
                                            lambda: tabs.places[number] if tabs.places else None))

    def _click(self, at):
        """Explain the frame at this pixel, or end the last explanation.

        Only listens in Select. The native tool selects as if there were no frame.
        """
        self.panel.clear(self.notes)
        ed, canvas = self._ready("select"), self.canvas
        if not ed:
            return
        ratio, trans = ed.view.viewport_width() / canvas.width, ed.view.viewport_trans()
        point = trans.inverted() * pya.DPoint(at[0] * ratio, (canvas.height - 1 - at[1]) * ratio)
        found = [k for k, (box, _) in enumerate(self.marked)
                 if trouble_look.on_frame(box.to_dtype(ed.dbu), point, ratio / trans.mag)]
        if found:
            self._explain(min(found, key=lambda k: self.marked[k][0].area()))

    # Why a click was refused

    def refuse(self, short):
        self.refused, self.short, self.start = True, short, None
        self.timer.start(1000 * SECONDS)
        self._watch()
        view, at = self.panel.window.current_view(), self.panel.tracking.pointer
        if self.canvas is not None and at is not None and self.panel.tracking.pointer_view == view:
            ratio = view.viewport_width() / self.canvas.width
            at = view.viewport_trans() * at
            self.start = at.x / ratio, self.canvas.height - 1 - at.y / ratio

    def end_refusal(self, *_):
        if self.refused:
            short, self.short, self.refused = self.short, "", False
            self.timer.stop()
            self.panel.end_refusal(short)

    # The canvas

    def _watch(self):
        canvas = dimension.canvas(self.panel.window.current_view()) if self.panel.window.current_view() else None
        if canvas is not None and (self.canvas is None or self.canvas._destroyed() or canvas != self.canvas):
            self.canvas = canvas
            canvas.installEventFilter(self)

    def eventFilter(self, obj, event):
        # No Python exception may cross the native Qt event dispatcher.
        try:
            taken = (self.frames or self.held) and self._on_tab(obj, event)
            if self.refused or self.frames:
                self._seen(event, taken)
            return bool(taken)
        except Exception:
            traceback.print_exc()
        return False

    def _on_tab(self, obj, event):
        """Does this event belong to a tab? Then neither the tool nor the selection may get it."""
        ev, kind, left = pya.QEvent, event.type(), pya.Qt.LeftButton
        if kind in (ev.Leave, ev.Hide):
            self._point(False)
        elif obj != self.canvas:
            return False
        elif kind == ev.MouseMove and not self.held:
            self._point(not int(event.buttons()) and self.tab_at(event.pos()) is not None)
        elif kind in (ev.MouseButtonPress, ev.MouseButtonDblClick) and event.button() == left:
            self.held = self.tab_at(event.pos()) is not None
            return self.held
        elif kind == ev.MouseButtonRelease and event.button() == left and self.held:
            self.held = False
            return True
        return False

    def _seen(self, event, taken):
        ev, kind = pya.QEvent, event.type()
        if kind == ev.MouseMove:
            if self.refused:
                at = event.pos()
                if self.start is None:
                    self.start = at.x, at.y
                elif abs(at.x - self.start[0]) + abs(at.y - self.start[1]) > _STILL:
                    self.end_refusal()
        elif kind == ev.MouseButtonPress or taken and kind == ev.MouseButtonDblClick:
            self.end_refusal()
            at = event.pos()
            self.pressed = (at.x, at.y) if event.button() == pya.Qt.LeftButton else None
        elif kind == ev.MouseButtonRelease and self.pressed:
            at, start, self.pressed = event.pos(), self.pressed, None
            if self.frames and abs(at.x - start[0]) + abs(at.y - start[1]) <= _STILL:
                number = self.tab_at(pya.QPoint(*start)) if taken else None
                if number is not None:
                    self._explain(number)
                elif not taken:
                    self._click(start)
        elif kind in (ev.ShortcutOverride, ev.KeyPress) and event.key() == int(pya.Qt.Key_Escape):
            self.end_refusal()
            self.clear_frames()
