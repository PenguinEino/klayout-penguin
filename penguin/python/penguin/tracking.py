# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-canvas snap ordering. Only live candidates enter the drawing services."""
from dataclasses import replace

import pya

from . import alignment, dimension, landmarks, snap_pick
from .snap_hold import Hold


def identity(c):
    # Pya points/edges cannot be compared directly with None.
    site = c.origin if c.axis else None if c.kind == "Edge" else c.point
    return c.source, c.kind, c.axis, str(c.edge), str(site), c.occurrence


def _exact(c):
    """Tell a plain edge from the same edge stopped by an alignment."""
    return identity(c), tuple((g.axis, g.at) for g in c.guides)


class Tracking(pya.QObject):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.canvas = self.pointer = self.pointer_view = None
        self.marks = []
        self.moving = None
        self.hold = Hold(self)
        self.reset()
        panel.window.on_current_view_changed += self.reset
        panel.snap.toggled += self.reset
        panel.protected.toggled += self.reset
        panel.mode.currentIndexChanged += self.reset
        panel.timer.timeout += self.check

    @property
    def released(self):
        """Ctrl is down: nothing snaps. See snap_hold."""
        return self._released

    @released.setter
    def released(self, on):
        self._released = on
        self.hold.settings(on)

    def arm(self):
        """Listen to the canvas, also before a point has been ordered."""
        self.canvas = self._canvas()
        if self.canvas:
            self.canvas.installEventFilter(self)

    def reset(self, *_):
        self.panel.clear(self.marks)
        self.context = self.reference = self.selected = None
        self.next_choice = self.released = False
        self.cycled_point = self.site = None
        self.lines, self.held = {}, {}  # What holds the pointer now and what did up to this motion, by axis.

    def follow(self, ed):
        """A native Move, Partial or new instance. N and T need a drawing."""
        self.reset()
        self.moving = ed
        self.arm()

    def unfollow(self):
        if self.moving is not None:
            self.moving = None
            self.panel.keep.checked = True  # K counts for one gesture. Nothing shows its state.
            self.released = False

    def resume(self, released=False):
        """Go on with the native drawing after a refresh of the layout behind it, e.g. by a via of the Path."""
        hooks = getattr(self.panel, "stock_preview", None)
        ed = hooks and hooks.ed
        if ed and self.moving is ed and hooks._active(ed):
            self.released = released
            return True
        if not ed or not getattr(hooks, "layer", None) or hooks.move is not None or not hooks._active(ed):
            return False
        mode = ed.view.mode_name()
        if mode not in ("path", "box", "polygon"):
            return False
        self.watch(ed, mode, hooks.layer)
        self.released = released
        return True

    def check(self):
        if not self.context:
            return
        ed, base, mode, _, layer = self.context
        if (ed != self.panel.ed or ed.view._destroyed() or ed.top._destroyed()
                or ed.view != self.panel.window.current_view() or ed.dirty
                or ed.base is not base or ed.view.mode_name() != mode):
            held = self.released
            self.reset()
            if held:
                self.resume(True)
            return
        it = ed.view.current_layer
        # An unused layer has no layout index yet. Compare its source.
        current = None if it.at_end() else it.current()
        if (current is None or (current.source_layer, current.source_datatype)
                != tuple(ed.base.tech.layers[layer])):
            self.reset()
            self.panel.clear_native_snap()
            return
        selected = self.selected
        if ((self.reference and not self.live(ed, layer, self.reference))
                or (selected and selected.source and not selected.axis and not self.live(ed, layer, selected))
                or (selected and selected.guides and not alignment.live(ed, layer, selected))):
            self.reset()
            self.panel.clear_native_snap()

    def live(self, ed, layer, ref):
        if ref.kind == "Pin":
            return (landmarks.visible_pin(ed, layer, ref.point)
                    and any(a.layer == layer and a.point == ref.point and a.label != "wire"
                            and ed.base.probe(layer, a.point) == {a.net} for a in ed.base.anchors))
        return any(identity(c) == identity(ref)
                   for c in landmarks.candidates(ed, layer, ref.point, 0, limit=None))

    @staticmethod
    def _canvas():
        return dimension.visible_canvas()

    def watch(self, ed, tool, layer):
        """Take the keys for this drawing. Another tool, layer or layout starts afresh."""
        context = ed, ed.base, ed.view.mode_name(), tool, layer
        if context != self.context:
            held = self.released
            self.reset()
            self.released = held
            self.context = context
            self.arm()

    def motion(self, point):
        """What held the pointer before, as snap_pick wants it. The same place asks again after N or a refresh."""
        if self.site is None or point != self.site:
            self.site, self.held, self.lines = point, self.lines, {}
        return self.lines or self.held

    @property
    def cycling(self):
        """N has decided at this place, or is about to. Then nothing else does."""
        return self.next_choice or self.cycled_point is not None

    def order(self, ed, tool, layer, point, choices):
        """Put what T holds first, and go on in the list after N. Which place is the best is known before."""
        self.watch(ed, tool, layer)
        if self.reference and not self.live(ed, layer, self.reference):
            self.reference = None
        ref = self.reference
        self.panel.clear(self.marks)
        if ref:
            pixel = snap_pick.pixel(ed)
            self.panel.mark(self.marks, pya.Box(ref.point, ref.point).enlarged(round(9 * pixel)), 0xFFBB47)
            for axis, q in (("X", pya.Point(point.x, ref.point.y)), ("Y", pya.Point(ref.point.x, point.y))):
                if q.distance(point) <= snap_pick.ENTER * pixel < point.distance(ref.point):
                    choices.insert(0, replace(ref, point=q, origin=ref.point, axis=axis))
        old, self.selected = self.selected, None
        advance, self.next_choice = self.next_choice, False
        # N is consumed on the refresh move. Keep that deliberate choice
        # through the following click, but never across pointer motion.
        if advance or (self.cycled_point is not None and self.cycled_point != point):
            self.cycled_point = point if advance else None
        if old and self.cycled_point is not None:
            # Rotate, never substitute a cached position.
            for same in (_exact, identity):
                found = [same(c) for c in choices]
                if same(old) in found:
                    n = found.index(same(old)) + int(advance)
                    return choices[n:] + choices[:n]
        return choices

    def accept(self, choice):
        self.selected = choice
        self.lines = dict(choice.sites)
        return choice.description + (" · Tracking" if self.reference else "")

    def refresh(self):
        # Re-run the ordinary mouse path, including native angle constraints,
        # whole-shape preview and ownership checks. Never synthesize a click.
        view = self.panel.window.current_view()
        if not view or self.pointer is None or self.pointer_view != view:
            return
        # A Notify or snap-disabled drawing may never have ordered a guide.
        canvas = self._canvas()
        if not canvas:
            return
        pixel = view.viewport_trans() * self.pointer
        scale = view.viewport_width() / canvas.width
        pos = pya.QPointF(round(pixel.x / scale), canvas.height - 1 - round(pixel.y / scale))
        qt = pya.Qt
        self.hold.send(canvas, pya.QMouseEvent(
            pya.QEvent.MouseMove, pos, qt.NoButton, qt.NoButton, qt.NoModifier))

    def eventFilter(self, obj, event):
        # No Python exception may cross the native Qt event dispatcher.
        try:
            return self.handle(obj, event)
        except Exception as exc:
            self.reset()
            self.panel.say(f"Snap keys unavailable · {exc}", True)
            import traceback
            traceback.print_exc()
            return False

    def handle(self, obj, event):
        ev, qt = pya.QEvent, pya.Qt
        kind = event.type()
        if obj == self.canvas and self.hold.handle(obj, event):
            return True
        if self.moving is not None and obj == self.canvas:
            return self.release(event)
        if obj != self.canvas or not self.context:
            return False
        if kind == ev.FocusOut:
            self.reset()
            return False
        if kind not in (ev.ShortcutOverride, ev.KeyPress, ev.KeyRelease):
            return False
        key = event.key()
        if key == int(qt.Key_Escape):
            self.reset()
            return False  # Keep native cancellation.
        if event.modifiers != qt.NoModifier or key not in (ord("N"), ord("T")):
            return False
        if self.context[0].view.mode_name() != self.context[2]:
            self.reset()
            return False
        # Leave native Tap alone unless T can actually toggle a reference.
        held = None
        if key == ord("T") and not self.reference:
            held = alignment.reference(self.context[0], self.context[4], self.selected)
        if key == ord("T") and not (self.reference or held):
            return False
        if kind == ev.ShortcutOverride:
            event.accept()
            return True
        if event.isAutoRepeat():
            return True
        if kind == ev.KeyRelease:
            return True
        elif key == ord("N"):
            self.next_choice = True
        elif self.reference:
            self.reference = None
        elif held:
            self.reference = held
        self.refresh()
        return True

    def release(self, event):
        ev = pya.QEvent
        kind = event.type()
        if (kind in (ev.ShortcutOverride, ev.KeyPress, ev.KeyRelease) and event.key() == ord("K")
                and event.modifiers == pya.Qt.NoModifier):
            if kind == ev.ShortcutOverride:
                event.accept()
            elif kind == ev.KeyPress and not event.isAutoRepeat():
                self.panel.keep.click()
                self.refresh()
            return True
        return False
