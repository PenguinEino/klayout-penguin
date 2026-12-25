# SPDX-License-Identifier: GPL-3.0-or-later
"""Bring the ghost of a native Paste or Duplicate to a place close by.

The places and values are those of a Move, see snap_pick. Nothing is refused for
them: a push goes through, and a distance that is entered as a number stays as it is.
Only the whole ghost moves. Its shapes keep their places to each other.
"""
import pya

from . import alignment, editor, gap_snap, move_snap, native_snap, path_walk, shared_snap, snap_pick
from .snap_pick import RULE

LIMIT = 60  # Shapes. With more of them each motion would take too long.


class _Spacing(move_snap.Spacing):
    """Nothing of what is pasted is in the layout yet."""
    straight = False

    def _owner(self, work, key):
        # Without a net it has to keep clear of all metal.
        return (key[2], None) if key[2] else (path_walk.LOOSE, frozenset())


class PasteSnap:
    def __init__(self, steer):
        self.spacing = _Spacing(steer)
        self.reset()

    def reset(self):
        self.kept, self.changes, self.guides, self.text = {}, {}, (), ""

    def shift(self, ed, indices, shapes, legal=None):
        """How far the ghost should go from here, in DBU. ``legal(offset)`` can refuse a place."""
        kept = self.kept
        self.reset()
        layout, tech = ed.top.layout(), ed.base.tech
        names = {layout.find_layer(*spec): name for name, spec in tech.layers.items()}
        ghost = [(names[k], s.polygon, editor.tag(s, editor.NET)) for k, s in zip(indices, shapes)
                 if k in names and not s.is_text()]
        if not ghost or len(ghost) > LIMIT or ed.stale:
            return pya.Vector()
        bounds = pya.Box()
        for _, polygon, _ in ghost:
            bounds += polygon.bbox()
        # The lower left corner stands for the whole ghost. Its shapes count from there.
        drag = bounds.p1 - pya.Point()
        changes = {(layer, polygon.moved(-drag), net, i): polygon for i, (layer, polygon, net) in enumerate(ghost)}
        here = {(layer, polygon, net, i): polygon for i, (layer, polygon, net) in enumerate(ghost)}
        self.changes = here
        target, grid = pya.DPoint() + drag.to_dtype(ed.dbu), pya.DVector(*native_snap.edit_grid(ed))

        def allowed(offset, _=None, joins=False):
            if not offset.x and not offset.y:
                return True
            trial = {key: polygon.moved(offset) for key, polygon in here.items()}
            if ed.outline and not ed.outline.allows([(key[0], lambda net=key[2]: {net} if net else (), here[key], trial[key]) for key in here]):
                return False
            return ((joins or not shared_snap._contact_change(ed, here, trial, [("Paste", pya.ICplxTrans())]))
                    and (legal is None or legal(offset)))

        found = self.spacing.place(ed, changes, target, grid, kept, allowed)
        if found is False:
            found = self._lines(ed, changes, target, grid, kept, allowed)
        if not found:
            return pya.Vector()
        offset, trial, chosen = found
        self.kept, self.changes = snap_pick.sites(chosen), trial
        self.text, self.guides = alignment.label(trial, chosen)
        if any(p and p.level == RULE for p in chosen):
            layer = next((k for k, *_ in ghost if k in tech.routing), ghost[0][0])
            self.text = " · ".join(filter(None, (f"{gap_snap.label(False)} {layer}", self.text)))
        return offset

    @staticmethod
    def _lines(ed, changes, target, grid, kept, allowed):
        """The same without the borders of metal, e.g. for cuts and device layers."""
        places, trial = alignment.moving(ed, "paste", changes, target, grid)
        at = target.to_itype(ed.dbu)
        steps = native_snap.pitches(ed, grid)

        def offset(answer):
            return pya.Vector(*(0 if p is None else p.at - now for p, now in zip(answer, (at.x, at.y))))

        answer = snap_pick.choose(places, (at.x, at.y), snap_pick.pixel(ed), kept,
                                  lambda *found: allowed(offset(found)), max(steps) // 2)
        return (offset(answer), trial(offset(answer)), answer) if any(answer) else None

    def paint(self, ed, markers):
        """The same marks as for a Move."""
        from . import snap_marks
        snap_marks.pasted(ed, self.changes, self.guides, markers, native_snap.pitches(ed))
