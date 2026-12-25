# SPDX-License-Identifier: GPL-3.0-or-later
"""The width field of the stock Path always shows the width of the wire.

A width that the user has entered is never changed (#409). Below the minimum of
the layer the click is refused. Only what nobody has entered is raised to the
minimum, in the setting itself: the 0.23 µm of the PDK, and a width that comes
along to another layer. That part goes away again: back from M2 (3 µm) the wire
on M1 must still fit a terminal. A mark at the via shows both changes for NOTICE seconds.
"""
import pya

from . import dimension, snap_marks, stock_via
from .wording import pick

CONFIG = "edit-path-width"
UNSET = 0.23, 0.1  # The setting of the PDK and the one of KLayout, in µm.
NOTICE = 1.5  # Seconds for which a change of the width stays on the drawing.
KEEP = "edit-path-keep-width"  # KLayout then recalls no width when a layer is chosen.


def _layer(ed):
    it = ed.view.current_layer
    if it.at_end():
        return None
    info = it.current().source_layer, it.current().source_datatype
    return next((k for k in ed.base.tech.routing if ed.base.tech.layers[k] == info), None)


class PathWidth:
    def __init__(self, hooks):
        self.hooks, self.panel = hooks, hooks.panel
        self.view = None
        self.asked = self.given = None  # The setting of the user, and what the field shows for it.
        self.own = self.layer = None  # The layer on which it was entered, and the last one seen.
        self.timer = pya.QTimer(self.panel.widget)
        self.timer.singleShot = True
        self.timer.timeout += lambda: self.panel.call(self.apply)
        self.marks = []  # The dimension of the last change, at most one.
        self.place = None  # Center, half the size and wire of where a change would show. Later it does not move.
        self.via = None  # The same for the via that has just been placed.
        self.pending = None  # A change without a place yet.
        self.late = False  # Its time is over, but the pointer was elsewhere, e.g. in the list of layers.
        self.notice = pya.QTimer(self.panel.widget)
        self.notice.singleShot = True
        self.notice.timeout += lambda: self.panel.call(self._over)
        self.panel.timer.timeout += self._watch
        self.panel.protected.toggled += lambda *_: self.follow()

    def follow(self):
        """Follow the layer from the moment the editor is there.

        Before the first tick KLayout would recall an old width with the layer.
        """
        view = self.panel.window.current_view()
        if view is not None and view != self.view and not view._destroyed():
            self.view = view
            self.hide()
            self.place = None
            view.on_current_layer_changed += self._changed
        self._keep()

    def _watch(self):
        """The setting can also change while the pointer rests, e.g. in the field."""
        self.panel.call(self.follow)
        self.panel.call(self.apply)

    def _keep(self):
        """One width for all layers under protection. Without it KLayout stays as it is."""
        ed = self.panel.ed
        if ed is not None and not ed.view._destroyed():
            keep = "true" if self.hooks._active(ed) else "false"
            if ed.view.get_config(KEEP) != keep:
                ed.view.set_config(KEEP, keep)

    def _changed(self, *_):
        # KLayout applies the settings for the new layer after this event.
        self.panel.call(self._keep)
        self.panel.call(self._leave)
        self.timer.start(0)

    def _leave(self):
        """What was entered just before the change belongs to the layer before."""
        ed = self.panel.ed
        if ed is not None and self.layer and self.hooks._active(ed):
            self._note(ed, self.layer)

    def _note(self, ed, layer):
        """Tell a new entry from the value that is already known."""
        try:
            value = float(ed.view.get_config(CONFIG))
        except ValueError:
            value = 0
        if self.given is None or abs(value - self.given) > ed.dbu / 2:
            unset = self.given is None and value in (0, *UNSET)
            self.asked, self.given, self.own = value, value, None if unset else layer
        return value

    def on(self, ed, layer):
        """The width of a wire on this layer, in DBU."""
        self._note(ed, layer)
        value, least = round(self.asked / ed.dbu), ed.base.rules[layer].width
        return value if layer == self.own else max(value, least)

    def at(self, ed, p, path=None):
        """The free end of the wire is here now, or the pointer before the first click."""
        self.place = p.to_dtype(ed.dbu), path.width * ed.dbu / 2 if path else 0, path and path.to_dtype(ed.dbu)
        if self.pending:
            self._show(ed, *self.pending)
        if self.late:
            self.late = False
            if any(not ed.view.box().contains(mark.at) for mark in self.marks):
                self._mark(ed, self.place, self.marks[0].value)
            self.notice.start(round(1000 * NOTICE))

    def wire(self, ed, path):
        *_, end = path.each_point()
        self.at(ed, end, path)

    def landed(self, ed, work, kind, path):
        """This click places a via at the end of the path."""
        *_, end = path.each_point()
        half = max((h for _, h in stock_via.halves(work, kind)), default=0)
        self.via = end.to_dtype(ed.dbu), max(half, path.width / 2) * ed.dbu, path.to_dtype(ed.dbu)

    def _mark(self, ed, place, value):
        self.panel.clear(self.marks)
        self.marks.append(snap_marks.Width(ed.view, *place, value))

    def _show(self, ed, old, new):
        place = self.via or self.place
        self.hide()
        if place is None:
            self.pending = old, new
            return
        at, reach, wire = place
        # The new wire starts here and can be wider than the via.
        self._mark(ed, (at, max(reach, new / 2), wire), f"{old:.12g} → {new:.12g} µm")
        self.notice.start(round(1000 * NOTICE))

    def _over(self):
        canvas = self.marks and dimension.canvas(self.marks[0].view)
        if canvas and not canvas.underMouse():
            self.late = True  # Nobody has looked yet. The time starts when the pointer is back.
        else:
            self.hide()

    def hide(self):
        """Also with each click."""
        self.notice.stop()
        self.pending, self.via, self.late = None, None, False
        self.panel.clear(self.marks)

    def apply(self):
        ed = self.panel.ed
        if ed is None or not self.hooks._active(ed) or ed.view.mode_name() != "path":
            self.hide()
            self.place = None
            return
        layer = _layer(ed)
        if layer is None:
            return
        moved, self.layer = self.layer not in (None, layer), layer
        value = self._note(ed, layer)
        least = ed.base.rules[layer].width * ed.dbu
        width = self.asked if layer == self.own else max(self.asked, least)
        if abs(width - value) < ed.dbu / 2:
            if moved:
                self.via = None
            return
        self.given = width
        text = f"{width:.12g}"
        main = pya.Dispatcher.instance()  # Tool Options and the toolbox belong to the application.
        main.set_config(CONFIG, text)
        main.commit_config()
        if ed.view.get_config(CONFIG) != text:
            ed.view.set_config(CONFIG, text)
        if width == least:
            said = pick(f"幅を {layer} の最小の {text} µm にしました",
                        f"Width set to {text} µm, the minimum of {layer}")
        else:
            said = pick(f"幅を {text} µm に戻しました", f"Width back to {text} µm")
        self.panel.say(said, short="")
        if moved:
            self._show(ed, value, width)
