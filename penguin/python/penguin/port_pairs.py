# SPDX-License-Identifier: GPL-3.0-or-later
"""A port is one object to the user: its pad and the label on it.

The layout keeps two shapes, as the PDK expects. In the default mode a click on
either selects both, so that Move, Delete, Copy and rotation take the whole
port. Edits that bypass the selection, such as Partial, are completed in their
own transaction: the other half follows.
"""
from . import editor, explain_layout, schematic
from .tech import pya

LIMIT = 1000  # A larger selection comes from a box or Select All, which takes both halves.


def _applies(ed):
    return ed is not None and ed.free and ed.protect and ed.project and "fixed_masters" not in ed.project


def _halves(cell, project):
    """(uid, net, pads, labels) for every port of this schematic."""
    pads, labels = (explain_layout._bound(cell, layer) for layer in (schematic._M1, schematic._PIN))
    for port in project["ports"]:
        uid = schematic._uid(port["name"], "port")
        yield uid, port["net"], pads.get(uid, []), labels.get(uid, [])


def _together(pad, label):
    return label.is_text() and not pad.is_text() and pad.bbox().contains(label.text.trans.disp.to_p())


class Selection:
    """Select both halves of a port, or neither."""

    def __init__(self):
        self.whole = ()  # Ports that were selected completely, for a click that deselects one half.
        self.busy = False

    def complete(self, ed):
        view = ed.view if ed is not None else None
        if self.busy or not _applies(ed) or view.is_transacting():
            return
        previous, self.whole = self.whole, set()
        if not 0 < view.selection_size() <= LIMIT:
            return
        cv, top = view.active_cellview(), ed.top
        if not cv.is_valid() or cv.cell_index != top.cell_index() or cv.layout() != top.layout():
            return
        kept, chosen = [], {}
        for path in view.object_selection:
            uid = None
            if path.cv_index == cv.index() and not path.is_cell_inst() and not path.path:
                uid = path.shape.property(schematic._ID)
            if isinstance(uid, str):
                chosen.setdefault(uid, []).append(path)
            kept.append(path)
        if not chosen:
            return
        modifiers = pya.QApplication.queryKeyboardModifiers()
        toggles = bool(int(modifiers) & int(pya.Qt.ControlModifier))
        changed = False
        layers = [top.layout().find_layer(*spec) for spec in (schematic._M1, schematic._PIN)]
        for uid, _, pads, labels in _halves(top, ed.project):
            paths = chosen.get(uid)
            if not paths or len(pads) != 1 or len(labels) != 1 or not _together(pads[0], labels[0]):
                continue
            if len(paths) == 2:
                self.whole.add(uid)
                continue
            changed = True
            if toggles and uid in previous:
                kept.remove(paths[0])
                continue
            other = pya.ObjectInstPath()
            other.cv_index, other.top = cv.index(), top.cell_index()
            missing = paths[0].layer == layers[0]
            other.layer, other.shape = layers[missing], (pads, labels)[missing][0]
            kept.append(other)
            self.whole.add(uid)
        if changed:
            self.busy = True
            try:
                view.object_selection = kept
            finally:
                self.busy = False


def _unbind(net, pads, labels):
    """A copied port is ordinary metal of its net with a name on it."""
    for shape in (*pads, *labels):
        shape.delete_property(schematic._ID)
    for pad in pads:
        pad.set_property(editor.NET, editor.PREFIX + net)


def _original(shapes, before):
    """The shape that was there before the copy."""
    known = [str(s) for s in before]
    return next((s for s in shapes if str(s) in known), shapes[0])


def is_name(ed, shape):
    """Is this the label of a port, which its pad takes along?"""
    return bool(_applies(ed) and shape.is_text() and shape.property(schematic._ID) in
                {schematic._uid(port["name"], "port") for port in ed.project["ports"]})


def follow(guard):
    """Complete an edit that took only one half of a port. Runs inside its transaction."""
    ed = guard.owner
    if _applies(ed):
        complete(ed.top, ed.project, lambda: guard.before_layout().cell(ed.top.cell_index())._const_cast())


def complete(top, project, previous):
    """``previous`` returns the cell before the edit. It is only read if a port came apart."""
    old = None
    for uid, net, pads, labels in list(_halves(top, project)):
        if not pads or not labels or len(pads) == len(labels) == 1 and _together(pads[0], labels[0]):
            continue
        if old is None:
            cell = previous()
            old = {row[0]: row[2:] for row in _halves(cell, project)}
        before = old.get(uid, ([], []))
        if len(pads) > 1 or len(labels) > 1:
            pad, label = _original(pads, before[0]), _original(labels, before[1])
            _unbind(net, [s for s in pads if s != pad], [s for s in labels if s != label])
        else:
            pad, label = pads[0], labels[0]
        if _together(pad, label) or not label.is_text() or pad.is_text():
            continue
        if [len(row) for row in before] != [1, 1] or not _together(before[0][0], before[1][0]):
            continue  # Apart already.
        a, b = before[0][0].bbox(), pad.bbox()
        shift = label.text.trans.disp - before[1][0].text.trans.disp
        if a == b:
            pad.transform(pya.Trans(shift))
        elif shift == pya.Vector():
            if (a.width(), a.height()) == (b.width(), b.height()):
                shift = b.p1 - a.p1
            else:
                # A stretched pad no longer covers the name. Keep it as near as possible.
                p = label.text.trans.disp.to_p()
                shift = pya.Point(min(max(p.x, b.left), b.right), min(max(p.y, b.bottom), b.top)) - p
            label.transform(pya.Trans(shift))
