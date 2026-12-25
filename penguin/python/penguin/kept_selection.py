# SPDX-License-Identifier: GPL-3.0-or-later
"""Return to the selection a rejected edit started from.

The guard has to drop the selection on rollback, because Undo may give the
objects new database slots. Look them up again by content once KLayout has
finished the command.
"""
from collections import defaultdict

from .tech import pya

# A selection of a whole block costs more to describe than to repeat.
LIMIT = 1000


def _shape(shape):
    return str(shape), shape.prop_id


def _instance(inst):
    return str(inst), inst.prop_id


def _nested(path):
    """An object inside a placed cell, named with every instance above it."""
    end = _instance(path.path[-1].inst()) if path.is_cell_inst() else (path.layer, *_shape(path.shape))
    return end, [(_instance(step.inst()), step.ia(), step.ib()) for step in path.each_inst()]


class Kept:
    def __init__(self, view):
        self.rejected = False
        self.view = view
        cv = view.active_cellview()
        self.index, self.cell = cv.index(), cv.cell_index
        self.count = view.selection_size()
        self.objects, self.nested = [], []
        for path in view.object_selection:
            if path.cv_index != self.index or path.top != self.cell:
                continue
            if path.path_length() > path.is_cell_inst():
                self.nested.append((path, _nested(path)))
                continue
            key = (-1, *_instance(path.path[0].inst())) if path.is_cell_inst() else (path.layer, *_shape(path.shape))
            self.objects.append((path, key))

    def find(self):
        """Current paths of all objects, or nothing if any one is missing."""
        cv = self.view.active_cellview()
        if not cv.is_valid() or (cv.index(), cv.cell_index) != (self.index, self.cell):
            return []
        # A command on this cell rarely touches a placed cell. If the objects
        # there did move to new slots, give up instead of guessing.
        if any(not path.is_valid(self.view) or _nested(path) != key for path, key in self.nested):
            return []
        cell, wanted = cv.cell, defaultdict(list)
        for path, key in self.objects:
            wanted[key].append(path)
        found = [path for path, _ in self.nested]
        for index in {key[0] for key in wanted}:
            if index == -1:
                items = ((_instance(inst), inst) for inst in cell.each_inst())
            else:
                if not cell.layout().is_valid_layer(index):
                    return []
                items = ((_shape(shape), shape) for shape in cell.shapes(index).each())
            for key, item in items:
                paths = wanted.get((index, *key))
                if not paths:
                    continue
                if index != -1:
                    path = paths.pop()
                    path.shape = item
                    found.append(path)
                    continue
                # Each selected element of an array is a path of its own.
                elements = {}
                for path in paths:
                    element = path.path[0]
                    elements.setdefault((element.ia(), element.ib()), path)
                for (ia, ib), path in elements.items():
                    paths.remove(path)
                    path.path = [pya.InstElement(item, ia, ib) if item.is_regular_array() else pya.InstElement(item)]
                    found.append(path)
        return [] if any(wanted.values()) else found


def capture(ed):
    """Only for commands on an existing selection, not for a drag or drawing."""
    view = ed.view
    # Keeping the objects of a refused drag would make the next one move them.
    if view.mode_name() != "select" or not 0 < view.selection_size() <= LIMIT:
        return None
    kept = Kept(view)
    return kept if len(kept.objects) + len(kept.nested) == kept.count else None


def restore(ed):
    """Called from the dock timer, outside any transaction."""
    kept, ed.kept_selection = ed.kept_selection, None
    if kept is None or not kept.rejected or ed.view.has_selection():
        return False
    paths = kept.find()
    if paths:
        ed.view.object_selection = paths
    return bool(paths)
