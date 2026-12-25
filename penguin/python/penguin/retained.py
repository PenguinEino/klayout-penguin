# SPDX-License-Identifier: GPL-3.0-or-later
"""Preserve the assignment of stationary metal even if its anchors move."""
from collections import Counter

from .tech import Violation, pya

# GDS properties shared with editor and schematic._ID. Physical also
# runs with standalone klayout.db, without the GUI modules.
_NET, _ID = 120, 122


def _tag(shape):
    name = shape.property(_NET)
    if isinstance(name, str) and name.startswith("penguin:"):
        return name
    uid = shape.property(_ID)
    if isinstance(uid, str) and uid.startswith("pg1:") and uid.endswith(":port"):
        return uid
    return None


def _rigid(old, new):
    if old == new or old.area2() != new.area2():
        return False
    for orientation in range(8):
        rotated = old.transformed(pya.Trans(orientation % 4, orientation >= 4, 0, 0))
        if rotated.moved(new.bbox().p1 - rotated.bbox().p1) == new:
            return True
    return False


def _stationary(before, after, same_owner):
    # Live same-type transforms keep a stable identity. Layout.assign and
    # delete/reinsert trials do not. For those, only an explicit traveling
    # wire or port binding can distinguish a moved shape from a replacement.
    old_ids = Counter(key for key, _, _ in before)
    new_ids = Counter(key for key, _, _ in after)
    by_id = {key: (poly, tag) for key, poly, tag in after
             if old_ids[key] == new_ids[key] == 1}
    added = Counter((poly, tag) for key, poly, tag in after if tag and key not in by_id)
    added.subtract((poly, tag) for key, poly, tag in before if tag and key not in by_id)
    for key, poly, tag in before:
        if key in by_id:
            new, name = by_id[key]
            if name == tag and _rigid(poly, new) and same_owner(poly, new):
                continue
        elif tag:
            candidates = [other for (other, name), count in added.items()
                          if name == tag and count > 0 and _rigid(poly, other) and same_owner(poly, other)]
            if len(candidates) == 1:
                added[candidates[0], tag] -= 1
                continue
        yield poly


def owned_array(inst):
    """Copy placement values without retaining a layout's array repository.

    CellInstArray.dup() can share native array storage with the source layout.
    Both detached previews and live views may disappear before their snapshots.
    """
    array = inst.cell_inst
    trans = array.cplx_trans if array.is_complex() else array.trans
    if array.is_regular_array():
        return pya.CellInstArray(array.cell_index, trans, array.a, array.b, array.na, array.nb)
    return pya.CellInstArray(array.cell_index, trans)


class Wires:
    """Copy values once per cell. Never keep handles to live or rolled-back shapes."""

    def __init__(self, top, tech):
        self.root = top.name
        self.cells = {}
        self.indices = {}
        layout = top.layout()
        layers = {k: layout.find_layer(*tech.layers[k]) for k in tech.routing}
        for index in [top.cell_index(), *top.called_cells()]:
            cell = layout.cell(index)
            self.indices[cell.name] = index
            pieces = {}
            for layer, li in layers.items():
                if li is None or cell.shapes(li).is_empty():
                    continue
                pieces[layer] = tuple((hash(s), s.polygon.dup(), _tag(s)) for s in cell.shapes(li).each()
                                      if s.is_box() or s.is_path() or s.is_polygon())
            # Cell indices may differ across layouts. Normalize by definition
            # name while keeping array vectors, orientation and magnification.
            children = Counter()
            for inst in cell.each_inst():
                array = owned_array(inst)
                array.cell_index = 0
                uid = inst.property(_ID)
                if not isinstance(uid, str) or not uid.startswith("pg1:"):
                    uid = None
                children[inst.cell.name, array, uid] += 1
            self.cells[cell.name] = pieces, children

    def matches(self, other, *, identities=True):
        # Undo can reorder records or recycle the same slots at opposite
        # coordinates. Require a fresh identity-to-polygon map at edit start.
        if self.root != other.root or self.cells.keys() != other.cells.keys():
            return False
        for name, (pieces, children) in self.cells.items():
            new, instances = other.cells[name]
            if children != instances or pieces.keys() != new.keys():
                return False
            for layer, shapes in pieces.items():
                if shapes == new[layer]:
                    continue
                if identities:
                    if Counter(shapes) != Counter(new[layer]):
                        return False
                elif Counter(s[1:] for s in shapes) != Counter(s[1:] for s in new[layer]):
                    return False
        return True

    def _retained(self, old, cell, layer, trans, box, current, previous):
        pieces, children = self.cells[cell]
        original, prior = old.cells[cell]

        def same_owner(source, target):
            owners = previous.probe(layer, trans * source.point_hull(0))
            return len(owners) == 1 and current.probe(layer, trans * target.point_hull(0)) == owners

        redrawn = current.rewired.get(cell)
        for poly in _stationary(original.get(layer, ()), pieces.get(layer, ()), same_owner):
            if not (trans * poly.bbox()).touches(box):
                continue
            if redrawn is not None and not (pya.Region(poly) - redrawn.get(layer, pya.Region())).is_empty():
                # This wire followed a move. Its old place is free, except
                # where another drawn shape still covers it.
                continue
            yield trans * poly
        # Two bound instances of one master can legitimately trade places.
        # In an unlinked cell, arbitrary GDS properties cannot authorize this.
        if hasattr(current, "_transforms") and hasattr(previous, "_transforms"):
            common = {(name, array) for name, array, _ in children.keys() & prior.keys()}
        else:
            common = ({(name, array) for name, array, _ in children} &
                      {(name, array) for name, array, _ in prior})
        for child, array in common:
            for step in array.each_cplx_trans():
                yield from self._retained(old, child, layer, trans * step, box, current, previous)

    def transfers(self, current, previous, affected):
        """Only visit occurrences if old net area survives under another owner."""
        if self.root != previous._wires.root:
            yield Violation("UNSUPPORTED", "Protected top changed", "", pya.Box())
            return
        for net in sorted(affected):
            for layer in current.tech.routing:
                old = previous.region(net, layer)
                if old.is_empty():
                    continue
                changed = (old - current.region(net, layer)) & current.layers[layer]
                if changed.is_empty():
                    continue
                # Test the surviving area, not polygon equality. The editor
                # may split or extend a wire while its pad changes owners.
                for poly in self._retained(previous._wires, self.root, layer,
                                           pya.ICplxTrans(), changed.bbox(), current, previous):
                    for part in (pya.Region(poly) & changed).each_merged():
                        point = part.point_hull(0)
                        if previous.probe(layer, point) != {net}:
                            continue
                        owners = current.probe(layer, point)
                        if net in owners or len(owners) > 1 or current.follows(previous, layer, point):
                            continue
                        names = tuple(sorted(owners | {net}))
                        msg = f"Retained {layer} lost its {net} assignment"
                        if owners:
                            msg += f" to {next(iter(owners))}"
                        yield Violation("UNKNOWN", msg + ". Label or remove the stub", layer, part.bbox(), names)
                        return
