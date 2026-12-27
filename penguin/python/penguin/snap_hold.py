# SPDX-License-Identifier: GPL-3.0-or-later
"""Ctrl switches every snap off while it is down, as in KiCad.

It is the Command key or the control key on a Mac. KLayout itself uses Ctrl for
other angles while it draws or moves, and a Mac sends a click with control as a
right click. So the canvas gets the same event without this key, and it then
draws at the angles of its settings. Nothing changes without a drawing or a move.

Shift alone keeps its meaning in KLayout: right angles only. Here it is only remembered, see native_snap.polygon_mode.

The state follows the real modifiers of each mouse event. A shortcut such as
Undo or a change of the window can never leave the snap off.
"""
from .tech import pya

GRID, OBJECTS = "edit-grid", "edit-snap-to-objects"
MODES = "path", "box", "polygon"


def _flags(none, known, value):
    found = none
    for flag in known:
        if value & int(flag):
            found = found | flag
    return found


class Hold:
    def __init__(self, tracking):
        self.tracking = tracking
        self.replaying = self.swapped = self.pressed = False
        self.down = False  # The key itself. The dock can start its own state afresh meanwhile.
        self.clicked = None  # A fixed point in this drawing, even across several key presses.
        self.saved = None  # (view, settings) while the key is down.

    def applies(self):
        """Is there anything to snap: a drawing tool, a move or a new instance?"""
        tracking = self.tracking
        if tracking.moving is not None:
            return True
        ed, hooks = tracking.panel.ed, getattr(tracking.panel, "stock_preview", None)
        return bool(ed and hooks and hooks._active(ed) and ed.view.mode_name() in MODES)

    def settings(self, on):
        """The native tools move on the manufacturing grid meanwhile. Only this view is changed."""
        if on and self.saved is None:
            ed = self.tracking.moving or self.tracking.panel.ed
            if ed is None or ed.view._destroyed():
                return
            view = ed.view
            wanted = {GRID: f"{ed.base.grid * ed.dbu:.12g}", OBJECTS: "false"}
            # Each change also builds the ghost of a new instance again.
            old = {key: view.get_config(key) for key in wanted}
            self.saved = view, {key: value for key, value in old.items() if value != wanted[key]}
            for key in self.saved[1]:
                view.set_config(key, wanted[key])
        elif not on and self.saved is not None:
            (view, values), self.saved = self.saved, None
            if not view._destroyed():
                for key, value in values.items():
                    view.set_config(key, value)

    def handle(self, canvas, event):
        """True if the event was replaced."""
        ev, qt = pya.QEvent, pya.Qt
        kind = event.type()
        if self.replaying:
            return False
        if kind == ev.FocusOut:
            self.tracking.released = self.down = False
            self.square(False)
            return False
        keys = int(qt.ControlModifier) | int(qt.MetaModifier)
        if kind in (ev.KeyPress, ev.KeyRelease):
            if event.isAutoRepeat():
                return False
            down = kind == ev.KeyPress
            modifiers = int(event.modifiers)
            own = {int(qt.Key_Control): int(qt.ControlModifier), int(qt.Key_Meta): int(qt.MetaModifier)}.get(event.key())
            if own is not None:
                held = down or bool(modifiers & keys & ~own)
                self.square(bool(modifiers & int(qt.ShiftModifier)) and not held)
                self.switch(held)
            elif event.key() == int(qt.Key_Shift):
                self.square(down and not (modifiers & keys))
            return False
        if kind == ev.ContextMenu:
            return self.tracking.released
        if kind not in (ev.MouseMove, ev.MouseButtonPress, ev.MouseButtonRelease, ev.MouseButtonDblClick):
            return False
        modifiers = int(event.modifiers)
        held = bool(modifiers & keys)
        self.square(bool(modifiers & int(qt.ShiftModifier)) and not held)
        applies = self.down = held and self.applies()
        if applies != self.tracking.released:
            self.tracking.released = applies
        if kind == ev.MouseMove and self.tracking.at_click is not None:
            # Remember missing key releases even for a repeated pixel. Only
            # a new position should start the next leg of an accepted Path.
            if not self.pressed and not int(event.buttons()) and self.tracking.fixed_path(event):
                return True
            self.tracking.at_click = self.clicked = None
        down = kind in (ev.MouseButtonPress, ev.MouseButtonDblClick)
        if down:
            self.swapped = applies and event.button() == qt.RightButton and bool(modifiers & int(qt.MetaModifier))
            # Only a left press reaches the native drawing tool, including the adapted Mac click.
            if event.button() == qt.LeftButton or self.swapped:
                self.tracking.at_click = self.tracking.click_site(event)
                self.clicked = None
        # The release belongs to its press, also when that one has ended the move.
        if not applies and not self.pressed:
            return False
        button, buttons = event.button(), int(event.buttons())
        left, right = int(qt.LeftButton), int(qt.RightButton)
        if self.swapped:
            if button == qt.RightButton:
                button = qt.LeftButton
            if buttons & right:
                buttons = buttons & ~right | left
        if down:
            self.pressed = True
        elif kind == ev.MouseButtonRelease:
            self.pressed = self.swapped = False
        before = self.refusals()
        held = qt.LeftButton, qt.RightButton, qt.MiddleButton
        rest = qt.ShiftModifier, qt.AltModifier, qt.KeypadModifier
        modifiers &= ~keys
        if modifiers & int(qt.ShiftModifier):
            # Both together still mean any angle.
            rest, modifiers = (*rest, qt.ControlModifier), modifiers | int(qt.ControlModifier)
        self.send(canvas, pya.QMouseEvent(kind, pya.QPointF(event.pos()), button, _flags(qt.NoButton, held, buttons),
                                          _flags(qt.NoModifier, rest, modifiers)))
        if self.refusals() != before:
            self.clicked = None
        elif down and button == qt.LeftButton and self.tracking.at_click:
            # Without a preceding mouse move only the native press has the new pointer.
            self.clicked = self.tracking.pointer and self.tracking.pointer.dup()
        return True

    def square(self, on):
        ed = self.tracking.panel.ed
        if ed is not None:
            ed.square = on

    def refusals(self):
        return getattr(getattr(self.tracking.panel, "stock_preview", None), "refusals", 0)

    def send(self, canvas, event):
        self.replaying = True
        try:
            pya.QApplication.sendEvent(canvas, event)
        finally:
            self.replaying = False

    def switch(self, on):
        """The key itself. The drawing follows without a motion of the mouse."""
        tracking = self.tracking
        on = on and self.applies()
        was, self.down = self.down or tracking.released, on
        if on != was or on != tracking.released:
            tracking.released = on
            tracking.panel.clear(tracking.marks)
            # The point that was just clicked stays the end of the drawing until the mouse moves.
            if not tracking.fixed_path() and (on or self.clicked is None or self.clicked != tracking.pointer):
                tracking.refresh()
