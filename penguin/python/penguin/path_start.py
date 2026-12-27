# SPDX-License-Identifier: GPL-3.0-or-later
"""The width of the stock Path at the pointer, before its first click (#392).

A thin square in the color of the layer. The wire can still leave in any
direction, and either side of the square is its width. Display only.
"""
from . import landmarks, native_snap
from .tech import pya


class PathStart:
    """Owned by the stock preview, whose hover() supplies the snapped place."""

    def __init__(self, hooks):
        self.hooks, self.panel = hooks, hooks.panel
        self.marks, self.state = [], None
        self.inside = True  # Is the pointer in the window?

    def _state(self):
        """What the square depends on besides the pointer, or None without one."""
        ed, tracking = self.panel.ed, self.panel.tracking
        if (self.hooks.ed or not self.inside or not self.hooks._active(ed) or ed.dirty or ed.view.is_transacting()
                or ed.view.mode_name() != "path" or ed.view.get_config("combine-mode") not in ("", "add")
                or tracking.pointer is None or tracking.pointer_view != ed.view or ed.view.current_layer.at_end()):
            return None
        node = ed.view.current_layer.current()
        if not landmarks.visible(ed.view, node):
            return None
        return ed, ed.base, node.source, ed.view.get_config("edit-path-width"), self.panel.snap.checked

    def show(self, ed, point, at=None):
        """The pointer in µm, and the place to which the start of the wire snaps."""
        self.clear()
        self.state = self._state()
        half = round(float(ed.view.get_config("edit-path-width")) / (2 * ed.dbu))
        if self.state is None or half <= 0:
            return
        # A click drops a correction that is off the grid of the user.
        if at is None or native_snap.hover_grid(ed, at.to_dtype(ed.dbu)) != at:
            at = native_snap.hover_grid(ed, point)
        color = ed.view.current_layer.current().eff_frame_color(True) & 0xffffff
        self.panel.mark(self.marks, pya.Box(at, at).enlarged(half), color, 1)
        self.marks[-1].vertex_size = 0

    def clear(self):
        self.state = None
        self.panel.clear(self.marks)

    def left(self):
        self.inside = False
        self.clear()

    def follow(self):
        """The layer, the width or the tool can change while the pointer rests."""
        if self.panel.tracking.pending_display:
            # first_path_point also orders snap candidates. A width-only
            # query during Undo must not pre-empt the pending full hover.
            return
        state = self._state()
        if state != self.state:
            self.clear()
            if state is not None:
                ed, point = self.panel.ed, self.panel.tracking.pointer
                self.show(ed, point, self.hooks.first_path_point(ed, point))
