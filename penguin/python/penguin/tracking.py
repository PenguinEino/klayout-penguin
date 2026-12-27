# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-canvas snap ordering. Only live candidates enter the drawing services."""
from dataclasses import replace

import pya

from . import alignment, dimension, landmarks, snap_pick
from .snap_hold import Hold


def changing(view):
    """A temporary display can still be reversed, even between the two history checks."""
    return view.is_transacting() or hasattr(view, "is_replaying") and view.is_replaying()


def confirms(event):
    ev, qt = pya.QEvent, pya.Qt
    if event.type() in (ev.MouseButtonPress, ev.MouseButtonDblClick):
        return event.button() != qt.MiddleButton
    return event.type() == ev.KeyPress and event.key() in (int(qt.Key_Return), int(qt.Key_Enter))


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
        self.shown = None
        self.pending_display = None
        self.syncing_display = False
        self.display_timer = pya.QTimer()
        self.display_timer.singleShot = True
        self.display_timer.timeout += self.sync_visibility
        self.at_click = None  # Refreshing a fixed point would start another segment.
        self.hold = Hold(self)
        self.reset()
        panel.window.on_current_view_changed += self._view_changed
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

    def _view_changed(self, *_):
        self.at_click = self.hold.clicked = None
        self.pending_display = self.shown = None
        self.display_timer.stop()
        self.reset()

    def follow(self, ed, *, watch_display=True):
        """A native Move, Partial or new instance. N and T need a drawing."""
        self.reset()
        self.moving = ed
        self.shown = (None, landmarks.displays(ed)) if watch_display else None
        self.arm()

    def unfollow(self):
        # The native edit has ended. Another edit can start at exactly the same pixel.
        self.hold.clicked = None
        self.shown = None
        self.pending_display = None
        self.at_click = None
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
        if not ed.view._destroyed() and changing(ed.view):
            return  # A cancelled visibility change must not consume the current guide.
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
            self.shown = None
            self.arm()
        # A veto keeps the reference and context, but ends the preview.
        if self.shown is None:
            self.shown = layer, landmarks.displays(ed, layer)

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

    def visibility_changed(self, view, *, hierarchy=False):
        """A hidden or newly visible edge changes the choices even at a stationary pointer."""
        if self.shown is None or not view or view._destroyed() or self.pointer_view != view:
            return
        # A hidden child changes the available shapes without changing the layers.
        self.pending_display = view, hierarchy or bool(self.pending_display and self.pending_display[1])
        # History and transaction callbacks can still be reversed. Never
        # refresh from their temporary state, even under a nested event loop.
        if hierarchy or self.hold.replaying or not hasattr(view, "is_replaying") or changing(view):
            self.display_timer.start(0)
        else:
            self.sync_visibility()

    def sync_visibility(self, *, before_input=False):
        """Retry after the view has settled, or before a click arrives ahead of the timer."""
        if (self.pending_display is None or self.hold.replaying or self.syncing_display
                or self.display_timer.isActive() and not before_input):
            return
        self.syncing_display = True
        try:
            self._update_visibility(before_input)
        finally:
            self.syncing_display = False

    def _update_visibility(self, before_input):
        view, hierarchy = self.pending_display
        ed = self.moving or self.panel.ed
        if (not ed or view._destroyed() or ed.top._destroyed() or self.shown is None
                or ed.view != view or view != self.pointer_view or view != self.panel.window.current_view()):
            self.pending_display = None
            return
        if ed.internal or changing(view) or self.panel.refreshing_dirty:
            return  # The dock tries again after the transaction and extraction.
        hooks = self.panel.stock_preview
        if ed.dirty:
            if not before_input:
                return
            # A click or Return can beat the dock to a dirty layout. Use its
            # ordinary extraction, including all report and history handling.
            if ed is self.panel.ed and hooks._active(ed):
                self.panel.refresh_dirty(ed)
            if (ed.dirty or self.pending_display is None or self.shown is None
                    or self.pending_display[0] != view or not hooks._active(ed) or changing(view)):
                return
            _, hierarchy = self.pending_display
        self.pending_display = None
        if not self.hold.applies() or self.moving and not hooks._active(ed):
            return
        layer, previous = self.shown
        shown = landmarks.displays(ed, layer)
        if not hierarchy and shown == previous:  # Colour, dimming or repeated notification.
            return
        self.shown = layer, shown
        if self.at_click or self.released:
            return
        # A rollback also notifies the layer list. A passive guide can
        # redraw before the first click, but sending a native motion would
        # restart a rejected drawing without input from the user.
        passive = self.moving is None and hooks.ed is None
        if passive and not (hooks.guide_mode and hooks.start.inside):
            return
        self.check()
        self.panel.clear_native_snap()
        if passive:
            hooks.hover(self.pointer, 0)
        else:
            self.refresh()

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

    def click_site(self, event):
        """A point of the canvas at this particular zoom and pan."""
        view = self.panel.window.current_view()
        if not view:
            return None
        p = event.pos()
        return p.x, p.y, view.viewport_trans(), view.viewport_width(), self.canvas.width, self.canvas.height

    def fixed_path(self, event=None):
        """An extra move at a fixed vertex must not create a new segment."""
        if self.at_click is None or self.moving is not None:
            return False
        hooks = self.panel.stock_preview
        return (hooks._active(hooks.ed) and hooks.ed.view.mode_name() == "path"
                and (event is None or self.at_click == self.click_site(event)))

    def eventFilter(self, obj, event):
        # No Python exception may cross the native Qt event dispatcher.
        try:
            return self.handle(obj, event)
        except Exception as exc:
            self.reset()
            self.panel.say(f"Snap keys unavailable · {exc}", True)
            import traceback
            traceback.print_exc()
            return self.pending_display is not None and confirms(event)

    def handle(self, obj, event):
        ev, qt = pya.QEvent, pya.Qt
        kind = event.type()
        if obj == self.canvas:
            if not self.hold.replaying:
                if self.pending_display and (confirms(event) or kind == ev.KeyPress and event.key() != int(qt.Key_Escape)):
                    self.sync_visibility(before_input=True)
                    if self.pending_display and confirms(event):
                        return True  # A nested event cannot confirm a stale position.
                if kind == ev.KeyPress and event.key() in (int(qt.Key_Backspace), int(qt.Key_Delete)):
                    self.at_click = self.hold.clicked = None
            if self.hold.handle(obj, event):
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
