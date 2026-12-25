# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep what the stock tools place on the manufacturing grid of the PDK.

KLayout starts with a grid of 0.005 or 0.001 µm. A device moved on it leaves the
grid of the process at every corner. Only the views of a design are set. The
settings of the user are neither changed nor saved, and a multiple stays.
"""
from .tech import current

_KEYS = "edit-grid", "grid-micron"  # The second is what "global" means, and the step of the arrow keys.


def fits(spec, um):
    """Is every pitch of this setting a multiple of the manufacturing grid?"""
    try:
        steps = [float(v) / um for v in spec.split(",")]
    except ValueError:
        return False  # "none", or a value that KLayout does not know either.
    return all(round(n) > 0 and abs(n - round(n)) < 1e-6 for n in steps)


class PdkGrid:
    def __init__(self, window):
        self.window = window
        self.own = {}  # View -> the values set here, so that nothing else is replaced.

    def tick(self):
        for view in [v for v in self.own if v._destroyed()]:
            del self.own[view]
        view = self.window.current_view()
        if view is not None:
            self.apply(view)

    def apply(self, view):
        tech, own = self._process(view), self.own.setdefault(view, {})
        for key in _KEYS:
            # The setup, the grid menu and the tool options all write here first,
            # and KLayout then passes the value on to every view.
            # An empty value reads as "global", but written it would change nothing.
            chosen, now = (c.get_config(key) or "global" for c in (self.window, view))
            wanted = chosen
            if tech and chosen != "global" and not fits(chosen, tech.grid_um):
                wanted = f"{tech.grid_um:g}"
            # Another value in this view alone was set by a script.
            if now != wanted and now in (chosen, own.get(key)):
                view.set_config(key, wanted)
                own[key] = wanted

    @staticmethod
    def _process(view):
        """The process of a layout that names one. Others keep their grid."""
        cv = view.active_cellview()
        if not cv.is_valid() or not cv.cell or not cv.layout().technology_name:
            return None
        try:
            return current(cv.cell)
        except ValueError:
            return None
