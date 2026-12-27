# SPDX-License-Identifier: GPL-3.0-or-later
"""Speculative native Move and Partial edits in the attached cell's DBU."""
from math import gcd
import time

from . import device_place, device_snap, editor, keep_connected, move_parent, native_snap, net_window, port_pairs, schematic, snap_marks, stock_candidate, wire_drag
from .tech import Violation, pya
from .wording import pick


def _geometry(s):
    return s.is_box() or s.is_polygon() or s.is_path()


def _rectangle_trial(modified, poly):
    """Replay a proposed edge correction in the actual Partial primitive."""
    kind, value = modified
    if kind == "polygon":
        return kind, poly
    if not poly.is_box():
        return modified
    box = poly.bbox()
    if kind == "box":
        return kind, box
    if kind == "simple_polygon":
        return kind, pya.SimplePolygon(box)
    if kind == "path" and value.num_points() == 2:
        # Moving an endpoint of a straight Path keeps its width, direction
        # and end extensions. Never approximate a bend by a bounding box.
        points = list(value.each_point())
        raw = value.bbox()
        for i, p in enumerate(points):
            q = points[1 - i]
            if p.x == q.x:
                dy = box.bottom - raw.bottom if p.y < q.y else box.top - raw.top
                points[i] = pya.Point(p.x, p.y + dy)
            elif p.y == q.y:
                dx = box.left - raw.left if p.x < q.x else box.right - raw.right
                points[i] = pya.Point(p.x + dx, p.y)
        candidate = value.dup()
        candidate.points = points
        if candidate.polygon() == poly:
            return kind, candidate
    return modified


def _ownership(before, current, layer, old, new):
    """An untagged wire has no anchor that travels with the selection."""
    if old == new:
        return []
    owners = before.probe(layer, old.point_hull(0))
    if before.loose(layer, old.point_hull(0)):
        # It takes the net of its new place. Joining two nets is a short like any other.
        return []
    if len(owners) != 1:
        return [Violation("UNKNOWN", "Label the source before moving", layer, old.bbox())]
    target = current.probe(layer, new.point_hull(0))
    if not target:
        return [Violation("UNKNOWN", f"Unassigned {layer} addition", layer, new.bbox())]
    if not target - owners:
        return []
    if len(target) == 1 and current.follows(before, layer, new.point_hull(0), old.point_hull(0)):
        return []  # The device on it takes this net on that side now.
    names = tuple(sorted(owners | target))
    site = new.bbox()
    region = pya.Region(new)
    for k, other, nets in before._touches(layer, region):
        if nets & (target - owners):
            retained = pya.Region(other) & current._conductors[k]
            contact = current._contact_box(region, retained)
            if contact is not None:
                site = contact
                break
    return [Violation("SHORT", "Short: " + ", ".join(names), layer, site, names)]


def _at_rest():
    return pick("止まると検査します", "Checked at rest")


def _same(fault):
    """What tells a fault that stays from a new one. The box of a changed device is that of the edit."""
    return fault.rule, fault.devices or str(fault.box)


def _partition(before, current, layer, source, pieces):
    """Separate replaces one selected polygon by adjacent pieces of the same wire."""
    if any(not p.area2() for p in pieces) or sum(p.area2() for p in pieces) != source.area2():
        return False
    # Equal total area and identical coverage exclude both overlaps and gaps.
    union = pya.Region()
    for p in pieces:
        union.insert(p)
    if not (pya.Region(source) ^ union).is_empty():
        return False
    owners = before.probe(layer, source.point_hull(0))
    return len(owners) == 1 and all(current.probe(layer, p.point_hull(0)) == owners for p in pieces)


class MoveCheck:
    """Capture identities in the owning definition, not the displayed occurrence."""

    def __init__(self, ed):
        self.destination = {}
        # Partial selections need not appear in LayoutView.object_selection.
        selected = set(getattr(ed.guard, "partial_sources", ()))
        cv = ed.view.active_cellview()
        layout = ed.top.layout()
        if cv.is_valid() and cv.layout() == layout:
            for obj in ed.view.each_object_selected():
                if (obj.cv_index == ed.view.active_cellview_index and obj.top == cv.cell_index
                        and not obj.is_cell_inst()):
                    index = obj.cell_index()
                    shape = obj.shape
                    if (layout.cell(index).shapes(obj.layer).is_valid(shape) and _geometry(shape)
                            and not editor.tag(shape, editor.NET)):
                        selected.add((index, obj.layer, hash(shape)))
        by_cell = {}
        for index, layer, key in selected:
            by_cell.setdefault(index, set()).add((layer, key))
        self.cells = {}
        for index, keys in by_cell.items():
            paths = stock_candidate.placements(ed.top, index)
            if paths:
                self.cells[index] = _CellMove(layout.cell(index), paths, keys)

    def faults(self, ed, current):
        for index, move in self.cells.items():
            yield from move.faults(ed, current, index, self.destination)


class _CellMove:
    def __init__(self, cell, paths, selected):
        self.paths = paths
        self.sources = {}
        self.original = {}
        tech = editor.current(cell)
        for layer, shapes in editor.layers(cell, {k: tech.layers[k] for k in tech.routing}):
            index = cell.layout().find_layer(*tech.layers[layer])
            keys = {key for li, key in selected if li == index}
            if not keys:
                continue
            # Keep only identity values for unselected shapes. Native
            # same-type transforms preserve editable shape identity. A
            # type change can instead erase the source and insert a copy.
            ids = set()
            for s in shapes.each():
                key = hash(s)
                if key in ids:
                    raise ValueError(f"Ambiguous {layer} shape identity")
                ids.add(key)
                if key in keys and _geometry(s) and not editor.tag(s, editor.NET):
                    self.sources[layer, key] = s.polygon.dup()
            if any(k == layer for k, _ in self.sources):
                self.original[layer] = ids

    def faults(self, ed, current, cell_index, destination):
        cell = ed.top.layout().cell(cell_index)
        for layer, original in self.original.items():
            index = ed.top.layout().find_layer(*ed.base.tech.layers[layer])
            remaining = {key: poly for (k, key), poly in self.sources.items() if k == layer}
            added, seen, changed = [], set(), []
            for s in cell.shapes(index).each():
                key = hash(s)
                if key in seen:
                    raise ValueError(f"Ambiguous {layer} shape identity")
                seen.add(key)
                if key not in remaining and key in original:
                    continue
                old = remaining.pop(key, None)
                if not _geometry(s) or editor.tag(s, editor.NET):
                    continue
                if old is None:
                    added.append(s.polygon)
                elif old != s.polygon:
                    changed.append((old, s.polygon))
            if not changed and not (remaining and added):
                continue
            # A concurrent change to the placement tree cannot be paired by
            # distance, even if two occurrences happen to share a location.
            if self.paths != stock_candidate.placements(ed.top, cell_index):
                raise ValueError("Placements changed while moving a wire")
            for old, new in changed:
                yield from stock_candidate.placed_faults(ed.base, current, layer, old, new, self.paths, _ownership)
            # A delete alone has no destination. For a type change verify
            # the hook's correspondence against actual inserted polygons.
            if not remaining or not added:
                continue
            if (not destination and len(remaining) == 1 and len(added) > 1
                    and sum(k == layer for k, _ in self.sources) == 1):
                source, = remaining.values()
                if all(_partition(ed.base, current, layer, source.transformed(t),
                                  [p.transformed(t) for p in added]) for _, t in self.paths):
                    continue
            for key, old in remaining.items():
                new = destination.get((cell_index, layer, key))
                if len(remaining) == len(added) == 1:
                    new = added[0]
                if new is None or new not in added:
                    yield Violation("UNKNOWN", "Cannot identify moved wire", layer, old.bbox())
                    return
                added.remove(new)
                yield from stock_candidate.placed_faults(ed.base, current, layer, old, new, self.paths, _ownership)


class MoveSession:
    def __init__(self, ed):
        self.ed = ed
        self.binding = self._binding()
        self.kept = {}  # Displacement of the last alignment, by axis.
        self.follower = keep_connected.Follower(ed)
        self.dragger = wire_drag.Dragger(ed)
        self.band = None  # The searched range, supplied by the preview.
        self.wires = None  # The wires that follow the current position.
        # The last check in seconds of work. The time that a busy computer keeps us waiting says nothing about the next one.
        self.cost, self.deferred = 0, False
        self.waiting = False  # The parent of this cell has not been checked yet.
        self.standing = set()  # What the selection has left behind, wherever it goes.
        self.marked = {}  # What snap_marks has found at the last places.
        self.sides = {}  # The lines from which Partial has moved a side in this gesture, by shape.
        self.invalidate()
        self.spacing = self.section = None  # See move_snap and section_snap
        # KLayout has already put copied devices into the layout, in a transaction that is still open.
        self.copies = ed.view.is_transacting()
        self.devices = device_place.New() if self.copies else device_place.Placer()
        self.placed = None  # The last question to it and the answer.
        self.begin_edits()

    def _binding(self):
        ed = self.ed
        return tuple((scope.top.cell_index(), scope.revision, id(scope.project))
                     for scope in (ed, ed.parent) if scope)

    def invalidate(self):
        self.comparison = None
        self.exact = self.limits = None
        self.guides = ()
        self.instance_cache = None
        self.warned = set()
        self.cache = self.correction = self.adjusted = self.candidate = None
        self.caller = None
        self.final = None
        self.final_parent = False
        self.preview_blocked = None
        self.drags = None

    def begin_edits(self):
        self.comparison = None
        self.exact = self.limits = None
        self.guides = ()
        self.changes = {}
        self.instances = {}
        self.applied = set()  # The motions of the instances on display, as text.
        self.units, self.beside = [], {}  # All moved instances, also those without a schematic, and the shapes with them.
        self.nested = {}
        self.pad_edit = self.named = False
        self.parent_count = 0
        self.edits = {}
        self.final = None
        self.final_parent = False
        self.preview_blocked = None
        self.candidate = None
        self.local = True
        self.excluded = ""
        self.wires, self.deferred, self.waiting = None, False, False
        self.ed.guard.partial_sources = set()
        self.ed.guard.next_wires = None
        self.bare = {}

    def held(self):
        """The instances and shapes that the first motion is going to announce."""
        for obj in self.ed.view.each_object_selected():
            self._collect(obj, pya.CplxTrans(self.ed.dbu), applied=pya.ICplxTrans())
        found = ({}, {}) if self.excluded or self.nested else (self.instances, self.edits)
        self.begin_edits()
        return found

    def commit_edit(self):
        # Editables opens the transaction before end_move and commits
        # after end_edit. Transfer only value copies to this transaction.
        check = getattr(self.ed.guard, "move_check", None)
        if check is not None:
            check.destination = self.bare
        if self.wired() and self.ed.protect and not self.ed.free and self.ed.guard.wires is None:
            # The last position never got its own check, e.g. for a selection
            # that KLayout does not announce. Compare the connections at least.
            self.ed.guard.wires = keep_connected.Unchecked(
                self.ed, {(key[0], key[3]) for key in self.edits})

    def close(self):
        self.invalidate()
        self.ed.guard.partial_sources = set()

    def transformed(self, obj, applied, view_trans):
        self._collect(obj, view_trans, applied=applied)

    def modified(self, obj, shape, view_trans):
        self._collect(obj, view_trans, modified=shape)

    def _collect(self, obj, view_trans, applied=None, modified=None):
        if not self.ed.protect:
            return
        ed = self.ed
        cv = ed.view.active_cellview()
        if (obj.cv_index != ed.view.active_cellview_index or not cv.is_valid()
                or cv.layout() != ed.top.layout() or cv.ctx_cell() != ed.top or obj.top != cv.cell_index):
            self.excluded = "Selection outside attached cell"
            return
        if obj.is_cell_inst():
            if cv.cell != ed.top:
                self.excluded = "Nested instance move"
                return
            steps = list(obj.each_inst())
            if len(steps) == 1 and applied is not None:
                self.units.append(device_snap.unit(steps[0].inst()))
                self.applied.add(str(applied))
            try:
                uid, value = stock_candidate.capture(ed, obj, applied)
                if uid in self.instances:
                    raise ValueError("Duplicate selected placement")
                self.instances[uid] = value
            except ValueError as exc:
                self.excluded = str(exc)
            return
        index = obj.cell_index()
        cell = ed.top.layout().cell(index)
        old = obj.shape
        if cell == ed.top and port_pairs.is_name(ed, old):
            self.named = True  # The replay moves it with its pad.
            return
        layer = next((name for name in ed.base.layers
                      if ed.top.layout().find_layer(*ed.base.tech.layers[name]) == obj.layer), None)
        if layer is None or not cell.shapes(obj.layer).is_valid(old):
            self.excluded = "Foreign shape or unsupported layer"
            return
        new = old if modified is None else modified
        if not all(_geometry(s) for s in (old, new)):
            self.excluded = "Only box, polygon and path edits"
            return
        # Partial can announce the same final shape for multiple selected
        # parts. Keep a value key, never the temporary hook object or shape.
        # Both callbacks operate in local DBU. view_trans includes display
        # transforms and the conversion to microns, neither needed here.
        if view_trans != pya.CplxTrans(ed.dbu):
            self.local = False
        changes, edits = self.changes, self.edits
        if cell != ed.top:
            changes, edits = self.nested.setdefault(index, ({}, {}))
        elif stock_candidate.pad_net(ed.project, layer, old) is not None:
            self.pad_edit = True
        key = (layer, old.polygon.dup(), old.prop_id, hash(old))
        poly = new.polygon
        changes[key] = poly.transformed(applied) if applied is not None else poly.dup()
        edits[key] = (stock_candidate.shape_value(old),
                      applied.dup() if applied is not None else None,
                      stock_candidate.shape_value(new) if modified is not None else None)

        if layer in ed.base.tech.routing and not editor.tag(old, editor.NET):
            self.bare[index, layer, hash(old)] = changes[key]
            self.ed.guard.partial_sources.add((index, obj.layer, hash(old)))

    def _context(self):
        ed = self.ed
        context = ed.base, ed.revision, id(ed.project), ed.mode, ed.top.layout().dbu
        if ed.parent:
            parent = ed.parent
            context += (parent.base, parent.revision, id(parent.project), parent.mode, parent.protect)
        return context

    def _feedback(self, faults, summary):
        parent = self.ed.parent
        if parent and not parent.protect:
            summary = (summary + " · " if summary else "") + "Parent unprotected"
        elif parent and parent.mode != self.ed.mode:
            summary = (summary + " · " if summary else "") + "Parent " + parent.mode
            self.preview_blocked = any(
                f.blocking or (parent if i < self.parent_count else self.ed).holds_edits
                for i, f in enumerate(faults))
        return faults, summary

    def _noted(self, text):
        """The parent of a child waits for the pointer to rest."""
        return " · ".join(filter(None, (text, _at_rest()))) if self.waiting else text

    def follows(self):
        """Does Keep connected apply to the current batch? By default a device moves alone."""
        return bool(self.ed.keep_connected and self.ed.keep_devices and not self.ed.free and self.instances and not self.nested)

    def wired(self):
        """Is the current batch checked together with its wires?"""
        return self.follows() or self.wires is not None

    def _dragged(self, context, changes):
        """Check a section of a wire with its neighbours. The click repeats this."""
        ed, wires = self.ed, self.wires
        if self.drags is None or self.drags[0] != context or ed.stale:
            self.drags = context, {}
        key, known = tuple(changes.items()), self.drags[1]
        if key not in known:
            if self.band is not None and self.band.allows(self):
                return self._feedback([], "")
            known[key] = wire_drag.assess(ed, wires, changes, self.edits, _ownership)
        faults, self.parent_count = known[key]
        return self._feedback([v._replace(box=v.box.dup()) for v in faults], "")

    def rest(self):
        """The complete check of a position that the hover only outlined."""
        if not ((self.deferred or self.waiting) and self.final and self.ed.protect):
            return None
        self.deferred = self.waiting = False
        context, instances, changes, edits = self.final
        if context != self._context():
            return None
        wires = self.wires
        if self.ed.free and wires and wires.plan.faults and not instances:
            wires = None  # The click leaves the neighbours behind, see hand_over.
        try:
            start = time.thread_time()
            if wires and not instances:
                faults, self.parent_count = wire_drag.assess(self.ed, wires, changes, edits, _ownership)
            else:
                faults, self.parent_count = stock_candidate.assess(
                    self.ed, instances, changes, edits, _ownership, nested=self.nested or None, wires=wires)
            cost = time.thread_time() - start
            # While drawing, this looks at more than a motion does. If even that is quick, the next motion checks again.
            self.cost = min(self.cost, cost) if self.ed.free else cost
        except (ValueError, RuntimeError) as exc:
            return [], "Preview unavailable · " + str(exc)
        return self._feedback(faults, "Move " + ", ".join(move.name for move in instances.values()) if instances else "")

    def _later(self, context, changes, adjusted):
        """Follow the pointer without a replay. The click passes in any case, and rest() warns.

        Returns None for plain shapes with a quick check.
        """
        ed, self.wires, note = self.ed, None, []
        try:
            if self.instances:
                note.append("Move " + ", ".join(move.name for move in self.instances.values()))
            elif ed.keep_connected and not self.nested:
                self.wires = self.dragger.propose(changes, self.edits)
        except (ValueError, RuntimeError) as exc:
            note.append(pick("配線はついてきません", "Wires stay behind") + f" · {exc}")
        if not (self.instances or self.nested or self.pad_edit or self.wires or self.cost > .05):
            return None
        self.deferred, self.parent_count = True, 0
        if self.local and not (self.instances or self.nested or ed.stale):
            # A deferred snap still checks local contacts, widths and gaps in constrain().
            self.candidate = context, changes, []
            if adjusted and adjusted[:2] == (context, changes):
                self.guides, self.comparison = adjusted[3:]
                note.append(adjusted[2])
        note.append(_at_rest())
        return self._feedback(list(self.wires.plan.faults) if self.wires else [], " · ".join(note))

    def hand_over(self):
        """Give the click of a shifted section its neighbours, if they find a way."""
        batch, self.final = self.final, None
        ed = self.ed
        ed.guard.next_wires = None
        if not batch:
            return
        _, instances, changes, edits = batch
        try:
            wires = None
            if ed.keep_connected and not instances and not self.nested:
                wires = wire_drag.Dragger(ed).propose(changes, edits, fresh=True)
                if wires and wires.plan.faults:
                    wires = None
            ed.guard.next_wires = wires
        except (ValueError, RuntimeError) as exc:
            pya.Logger.warn(f"Wires stay behind · {exc}")

    def end_edits(self):
        previous, self.instance_cache = self.instance_cache, None
        changes, excluded = self.changes, self.excluded
        self.changes, self.beside = {}, changes
        for key, poly in changes.items():
            if self.edits[key][2] is not None:
                # Back at its start such a side looks like one that has never moved.
                self.sides.setdefault(key, set()).update(snap_marks.lines_of(key[1]) - snap_marks.lines_of(poly))
        ed = self.ed
        adjusted, self.adjusted = self.adjusted, None
        if self.warned != ed.warned:
            # A device change that was refused before is confirmed now.
            self.warned = ed.warned.copy()
            previous = self.cache = self.correction = None
        if not ed.protect:
            return [], ""
        named, self.named = self.named, False
        if named and not (excluded or changes or self.instances or self.nested):
            return [], ""
        if excluded or not (changes or self.instances or self.nested):
            return [], "Preview unavailable · " + (excluded or "No shape candidate")
        try:
            ed.fresh()
            if self.binding != self._binding():
                raise ValueError("Schematic binding changed. Restart Move")
            ed.settle()
            context = self._context()
            self.final = context, self.instances, changes, self.edits
            if ed.free:
                later = self._later(context, changes, adjusted)
                if later:
                    return later
                ed, self.waiting = self.near, ed.parent is not None
            ed.check_scope()
            started = time.thread_time()
            if self.pad_edit or self.nested:
                # Replay exact shapes and properties in their owning cells.
                faults, self.parent_count = stock_candidate.assess(
                    ed, self.instances, changes, self.edits, _ownership, nested=self.nested)
                return self._feedback(faults, "Hierarchy" if self.nested else "Move port")
            if self.instances:
                # KLayout can deliver the same batch several times per
                # gesture. The final veto has its own uncached assessment.
                summary = "Move " + ", ".join(move.name for move in self.instances.values())
                if self.follows():
                    self.wires = self.follower.propose(self.instances, changes, self.edits)
                    if self.wires and self.wires.plan.edits and self.cost > .03:
                        # Keep up with the pointer. The click checks in any case.
                        self.deferred = True
                        self.parent_count = 0
                        return self.wires.plan.faults, summary + " · " + pick("止まると検査します", "Checked at rest")
                inputs = stock_candidate.preview_inputs(ed) or stock_candidate.clean_inputs(ed)
                key = (context, tuple(self.instances.items()), tuple(changes.items()),
                       tuple(self.edits.items()), inputs, ed.keep_connected, ed.keep_devices)
                if inputs is not None and previous and previous[0] == key:
                    _, faults, self.parent_count = previous
                else:
                    start = time.thread_time()
                    faults, self.parent_count = stock_candidate.assess(
                        ed, self.instances, changes, self.edits, _ownership, wires=self.wires)
                    self.cost = time.thread_time() - start
                if inputs is not None:
                    self.instance_cache = key, tuple(faults), self.parent_count
                    faults = [v._replace(box=v.box.dup()) for v in faults]
                return self._feedback(faults, summary)
            if ed.keep_connected and not ed.free:
                self.wires = self.dragger.propose(changes, self.edits)
                if self.wires:
                    return self._dragged(context, changes)
            # The same motion may be dispatched several times. Reuse only
            # copied, identical DBU geometry in the same clean edit session.
            confirmed = adjusted and adjusted[:2] == (context, changes)
            dirty = ed.stale or (ed.parent is not None and
                                 (ed.parent.dirty or not move_parent.matches(ed.parent, ed.parent.top)))
            if dirty:
                self.cache = self.correction = None
            elif confirmed and not ed.parent and len(changes) == 1:
                self.guides, self.comparison = adjusted[3:]
                return [], self._noted(adjusted[2])
            if self.cache and self.cache[:2] == (context, changes):
                faults, self.parent_count = self.cache[2:]
            else:
                if ed.parent or len(changes) > 1:
                    faults, self.parent_count = stock_candidate.assess(
                        ed, {}, changes, self.edits, _ownership, near=True)
                else:
                    faults = self._evaluate(changes)
                if ed.free:
                    self.cost = time.thread_time() - started
                if not dirty:
                    self.cache = context, changes, faults, self.parent_count
            # Undo/Redo refreshes the active child only. An inactive caller
            # can remain dirty indefinitely. Shared trials rebuild the caller
            # from the live layout, with all caches disabled above.
            if self.local and not ed.stale:
                self.candidate = context, changes, faults
            settled = confirmed and not (self._counted(faults, changes) if ed.free else faults)
            if settled:
                self.guides, self.comparison = adjusted[3:]
            return self._feedback(faults, self._noted(adjusted[2] if settled else ""))
        except editor.OutsideScope as exc:
            # Preserve the final batch for an independent pre-mutation veto.
            return [Violation("UNSUPPORTED", str(exc), "", ed.top.bbox())], ""
        except (ValueError, RuntimeError) as exc:
            self.invalidate()
            if ed.parent and not self.instances and changes:
                return move_parent.invalid(ed, changes, exc), ""
            return [], "Preview unavailable · " + str(exc)

    def assess_final(self):
        """Recheck the single fresh batch issued immediately before veto_move.

        No availability, stale context or uncertain replay means no early veto.
        The ordinary transaction guard independently validates the committed DB.
        """
        self.final_parent = False
        batch, self.final = self.final, None
        if not batch:
            return [], "No final candidate"
        context, instances, changes, edits = batch
        ed = self.ed
        try:
            ed.fresh()
            if ed.internal or ed.view.is_transacting() or context != self._context():
                return [], "Move context changed"
            for scope in (ed, ed.parent) if ed.parent else (ed,):
                if (scope.internal or not scope.protect or scope.mode != ed.mode
                        or scope.top.layout() != ed.top.layout() or hasattr(scope.base, "device_fault")):
                    return [], "Changed placement, protection or mode"
                # Undo can precede the dock refresh for either editor. The
                # detached trial re-extracts dirty scopes and resolves the
                # actual source shapes and instance transforms independently.
                if scope.dirty:
                    continue
                binding = schematic.instance_name if scope.project else None
                if not scope.base.matches(scope.top, scope.anchors(),
                                          binding, identities=True):
                    return [], "Changed placement, protection or mode"
            ed.check_scope()
            wires = None
            if self.follows():
                try:
                    # Never trust the hover. Read the wires again.
                    wires = keep_connected.Follower(ed).propose(instances, changes, edits, fresh=True)
                except ValueError as exc:
                    bounds = pya.Box()
                    for move in instances.values():
                        bounds += move.applied * move.source * ed.top.layout().cell(move.index).bbox()
                    return [Violation("INVALID", str(exc), "", bounds)], ""
            elif ed.keep_connected and not instances and not self.nested:
                wires = wire_drag.Dragger(ed).propose(changes, edits, fresh=True)
                if wires:
                    faults, count = wire_drag.assess(ed, wires, changes, edits, _ownership, final=True,
                                                     matched=None if ed.stale else ed.base)
                    self.final_parent = bool(count)
                    ed.guard.next_wires = wires
                    return faults, ""
            faults, count = stock_candidate.assess(
                ed, instances, changes, edits, _ownership, nested=self.nested, final=True,
                matched=None if ed.dirty else ed.base, wires=wires)
            self.final_parent = bool(count)
            ed.guard.next_wires = wires
            return faults, ""
        except editor.OutsideScope as exc:
            self.final_parent = bool(ed.parent)
            return [Violation("UNSUPPORTED", str(exc), "", ed.top.bbox())], ""
        except (ValueError, RuntimeError) as exc:
            return [], str(exc)

    def _counted(self, faults, changes):
        """What a snap has to avoid at a place of the selection.

        While drawing, a wire may leave its net and then is plain metal. What is wrong
        where it came from, such as a gate without its contact, is so at every place.
        """
        faults = [f for f in faults if not f.later]
        if not self.ed.free:
            return faults

        def counts(fault):
            if fault.rule == "UNKNOWN" or fault.rule in self.ed.base.process.completion_rules:
                return False
            return (fault.rule == "SHORT" or _same(fault) not in self.standing
                    or fault.kind in ("width", "space", "notch") and any(
                        key[0] == fault.layer and poly.bbox().touches(fault.box) for key, poly in changes.items()))
        return [f for f in faults if counts(f)]

    @property
    def near(self):
        """The editor whose shapes a snap keeps clear of, and a motion is checked with.

        While drawing, a Move passes whatever it does to a parent. So a child snaps like a top cell,
        and its parent is checked at rest.
        """
        return self.ed.alone if self.ed.free else self.ed

    def constrain(self, tool, target, grid):
        """Rank repairs by displacement. Preserve landmark priority on legal input."""
        ed = self.near
        zero = pya.DVector()
        candidate, self.candidate = self.candidate, None
        if tool == "partial" and candidate and ed.protect and ed.snaps and not ed.view.is_transacting():
            offset = self._shift(grid, *candidate)
            if offset is not None:
                return offset
        if tool == "partial" and self.wires and self.band is not None:
            # Stop at the end of the range instead of behind an obstacle.
            self.kept = {}
            offset = self.band.back(self)
            if offset and ed.free:
                from . import snap_pick
                if offset.length() > snap_pick.ENTER * snap_pick.pixel(ed):
                    return zero  # Far beyond the limit the user means that place.
            return offset.to_dtype(ed.dbu) if offset else zero
        if tool == "move" and self.units:
            return self._place_units(target, grid)
        if (not candidate or not ed.protect or not ed.snaps or ed.view.is_transacting()
                or tool not in ("move", "partial")):
            return zero
        kept, self.kept = self.kept, {}
        context, changes, faults = candidate
        self.pointer = changes
        if context != self._context():
            return zero
        if self.deferred:
            from . import shared_snap
            if shared_snap.shorted(ed, changes):
                return zero
            faults = list(self._dimensions(changes))
        self.standing = {_same(f) for f in faults}
        faults = self._counted(faults, changes)
        layers = {key[0] for key in changes}
        if any(f.blocking for f in faults):
            return zero
        # Round borders of the area are up to one step too far. A straight drag has exact
        # corrections for a corner and for several shapes, see _axial and _shared.
        exact = faults and not (target.x and target.y) and (len(changes) > 1 or any(f.corner for f in faults))
        if tool == "move" and not ed.parent and not ed.stale and not exact:
            offset = self._spaced(target, grid, context, changes, faults, kept)
            if offset is not None:
                return offset
        if ed.parent or len(changes) > 1:
            if ed.parent and (not ed.parent.protect or ed.parent.mode != ed.mode):
                return zero
            return self._shared(tool, target, grid, context, changes, faults, kept)
        options = []
        polygon = tool == "partial" and not next(iter(changes))[1].is_box()
        if polygon:
            from . import shared_snap
            key, = changes
            original, _, modified = self.edits[key]
            if (original[0] not in ("polygon", "simple_polygon") or not modified
                    or modified[0] not in ("polygon", "simple_polygon")):
                self.limits = self.exact = "Snap requires a polygon edge"
                return zero
            if key[0] not in ed.base.tech.routing:
                self.limits = self.exact = "Polygon edge snap requires a routing layer"
                return zero
            # A completion rule (an unconnected gate contact) stays pending
            # while drawing and one edge cannot discharge it. Contact changes
            # are vetoed separately below, so it neither hides the exact
            # landmark nor rejects a corrected trial.
            pending = ed.base.process.completion_rules
            faults = [f for f in faults if f.rule not in pending]
        if tool == "partial":
            from . import partial_snap
            options.extend(partial_snap.proposals(ed, changes, target, grid, faults, kept=kept))
        corner = any(f.corner for f in faults)
        if faults:
            # The measured deficit also repairs a width, or an edge whose
            # contour polygon_edge cannot replay (45° corners, cut lines).
            if not (polygon and corner):
                options.extend(self._axial(tool, target, grid, changes, faults, layers))
            options.sort(key=lambda item: item[0].x**2 + item[0].y**2)
        if not options and not polygon:
            return self._aligned(tool, target, grid, context, changes, kept, faults=faults)
        for offset, trial, label, guides in options:
            if trial == changes and faults:
                continue
            if trial == changes:
                self._keep(target, offset, guides)
                self.exact, self.guides = label, guides
                return zero
            if not self._clear(trial):
                continue
            if polygon or self.deferred:
                from . import shared_snap
                reason = shared_snap._contact_change(
                    ed, changes, trial, [("Partial", pya.ICplxTrans())], preserve=polygon, join=not polygon)
                if reason:
                    # On legal input this only describes the rejected trial.
                    if faults:
                        self.limits = self.exact = reason
                    continue
            if self.deferred and not self._fits(trial):
                continue
            if polygon and not self.deferred:
                value = trial[key]
                if modified[0] == "simple_polygon":
                    value = pya.SimplePolygon(list(value.each_point_hull()))
                edits = {key: (original, None, (modified[0], value))}
                issues, _ = stock_candidate.assess(ed, {}, trial, edits, _ownership, final=True, near=True)
                issues = [f for f in (self._counted(issues, trial) if ed.free else issues) if f.rule not in pending]
                if issues:
                    if faults:
                        self.limits = self.exact = issues[0].message
                    continue
            if polygon or self.deferred or self._legal(context, trial, changes, corner=corner):
                delta = offset.to_dtype(ed.dbu)
                if label:
                    message = label + " · snapped"
                else:
                    message = f"{faults[0].rule} · snapped Δ ({delta.x:g}, {delta.y:g}) µm"
                comparison = changes.values(), trial.values()
                self.adjusted = context, trial, message, guides, comparison
                self._keep(target, offset, guides)
                return delta
        if polygon and not options:
            from . import partial_snap
            drag = target.to_itype(ed.dbu) - pya.Point()
            if not partial_snap.polygon_edge(key[1], changes[key], drag):
                self.limits = self.exact = "Snap requires one rectilinear edge with unchanged topology"
        return zero

    def place_instance(self, instance, target, grid):
        """One direct translation needs no trial at the unsnapped position."""
        ed = self.ed
        trans = instance.cplx_trans
        if (self.copies or ed.parent or ed.dirty or not ed.project or ed.keep_connected and ed.keep_devices
                or instance.is_regular_array() or trans.mag != 1 or trans.angle % 90
                or not schematic.instance_name(instance)):
            return pya.DVector()
        ed.fresh()
        if ed.dirty or self.binding != self._binding():
            return pya.DVector()
        return self._place_units(target, grid, (device_snap.unit(instance),))

    def _place_units(self, target, grid, units=None):
        """Bring devices to a border or a line near the pointer. The place is not checked here, any may be used."""
        ed = self.ed.alone
        if not ed.protect or not ed.snaps or self.nested or ed.view.is_transacting() != self.copies:
            return pya.DVector()
        drag = target.to_itype(ed.dbu) - pya.Point()
        units = self.units if units is None else units
        key = drag, grid, device_snap.selection_key(ed, units, self.beside)
        if not self.placed or self.placed[0] != key:
            self.placed = key, self.devices.place(ed, units, self.beside, drag, grid)
        return (self.placed[1] - drag).to_dtype(ed.dbu)

    def passing(self):
        """Is this batch of devices only the input of a snap? The place that counts follows at once."""
        if not self.units or not self.final or not self.final[1]:
            return False
        applied = next(iter(self.final[1].values())).applied
        drag = applied.disp
        if applied != pya.ICplxTrans(drag) or self.placed and self.placed[1] == drag:
            return False
        grid = self.placed[0][1] if self.placed else pya.DVector(*native_snap.edit_grid(self.ed))
        return self._place_units(pya.DPoint() + pya.DVector(drag.x, drag.y) * self.ed.dbu, grid) != pya.DVector()

    def _shift(self, grid, context, changes, faults):
        """Bring a straight section that Partial shifts to a border or a line, with the wires that follow. None if nothing pulls."""
        from . import section_snap, shared_snap, stock_preview
        ed = self.ed.alone
        found = section_snap.grabbed(changes, self.edits)
        if not found or context != self._context():
            return None
        if self.section is None:
            self.section = section_snap.Section(stock_preview.hooks.steer)
        sections, way = found
        self.pointer = changes
        self.standing = {_same(f) for f in faults}
        faults = self._counted(faults, changes)
        if any(f.blocking for f in faults):
            return None

        def edited(offset):
            edits, trial = {}, {}
            for key, (original, _, (kind, value)) in self.edits.items():
                value = section_snap.shifted(kind, original[1], value, offset)
                edits[key], trial[key] = (original, None, (kind, value)), section_snap.polygon(value)
            return edits, trial

        def allowed(offset, _, joins):
            edits, trial = edited(offset)
            if trial == changes and not faults:
                return True
            if self.wires:
                wires = self.dragger.propose(trial, edits)
                return bool(wires) and not wires.plan.faults and self._fits(trial, wires)
            if not joins and shared_snap._contact_change(ed, changes, trial, [("Partial", pya.ICplxTrans())]) or not self._fits(trial):
                return False
            if self.deferred:
                return True
            if len(trial) == 1:
                return self._legal(context, trial, changes)
            return not self._counted(stock_candidate.assess(self.near, {}, trial, edits, _ownership, final=True, near=True)[0], trial)

        follow = {(e.layer, polygon) for e in self.wires.plan.edits for polygon, _ in e.dropped} if self.wires else set()
        self.section.whole = follow | {key[:2] for key in changes}
        found = self.section.place(ed, sections, pya.DPoint() + way.to_dtype(ed.dbu), grid, self.kept, allowed)
        if not found:
            return None
        offset, moved, chosen = found
        return self._take(context, changes, edited(offset)[1], offset, moved, chosen, faults)

    def borders(self):
        """The illegal displacements of the selection, for the whole gesture."""
        if self.spacing is None:
            from . import move_snap, stock_preview
            self.spacing = move_snap.Spacing(stock_preview.hooks.steer)
        return self.spacing

    def _spaced(self, target, grid, context, changes, faults, kept):
        """Stop at the minimum spacing from other metal or at a line of other shapes. None if neither is known here."""
        from . import shared_snap
        ed, spacing = self.near, self.borders()
        # Shapes that are too narrow together stay so wherever they go.
        narrow = {(f.rule, f.message) for f in faults if f.kind == "width"}

        def allowed(offset, trial, joins):
            if trial == changes and not faults and not self.deferred:
                return True
            if not joins and shared_snap._contact_change(ed, changes, trial, [("Move", pya.ICplxTrans())]):
                return False
            if not self._fits(trial):
                return False
            if self.deferred:
                return True
            if len(trial) == 1:
                return self._legal(context, trial, changes)
            edits = {key: (original, pya.ICplxTrans(offset) * applied, None)
                     for key, (original, applied, _) in self.edits.items() if applied is not None}
            found = stock_candidate.assess(ed, {}, trial, edits, _ownership, final=True, near=True)[0]
            return len(edits) == len(trial) and not [f for f in self._counted(found, trial) if (f.rule, f.message) not in narrow]

        found = spacing.place(ed, changes, target, grid, kept, allowed)
        if not found:
            return None if faults or found is False else pya.DVector()
        offset, trial, chosen = found
        return self._take(context, changes, trial, offset, trial, chosen, [f for f in faults if (f.rule, f.message) not in narrow])

    def _take(self, context, changes, trial, offset, moved, chosen, faults):
        """Go to a place, with the marks of what holds the shapes ``moved`` there."""
        from . import alignment, gap_snap, snap_pick
        self.kept = snap_pick.sites(chosen)
        text, guides = alignment.label(moved, chosen)
        if any(p and p.level == snap_pick.RULE for p in chosen):
            text = " · ".join(filter(None, (f"{gap_snap.label(False)} {next(iter(trial))[0]}", text)))
        if trial == changes:
            self.exact, self.guides = text, guides
            return pya.DVector()
        delta = offset.to_dtype(self.ed.dbu)
        rule = next((f.rule for f in faults), None)
        text = f"{rule} · snapped Δ ({delta.x:g}, {delta.y:g}) µm" if rule else text + " · snapped"
        self.adjusted = context, trial, text, guides, (changes.values(), trial.values())
        return delta

    def _keep(self, target, offset, guides):
        """Remember the line or the border that holds the pointer."""
        if not guides or not (guides[0].guides or guides[0].kind == "Clearance"):
            return
        axes = [g.axis for g in guides[0].guides] or ["Y" if guides[0].edge.y1 == guides[0].edge.y2 else "X"]
        total = target.to_itype(self.ed.dbu) - pya.Point() + offset
        self.kept = {axis: value for axis, value in enumerate((total.x, total.y)) if "XY"[axis] in axes}

    def _aligned(self, tool, target, grid, context, changes, kept, paths=None, legal=None, faults=()):
        """Bring shapes in line with others, without changing a contact.

        Illegal shapes go to the nearest boundary of their own rules.
        """
        from . import alignment, shared_snap, snap_pick
        ed = self.near
        paths = paths or [("Move" if tool == "move" else "Partial", pya.ICplxTrans())]
        found = alignment.moving(ed, tool, changes, target, grid, bool(faults))
        if not found:
            return pya.DVector()
        places, at = found

        def allowed(offset):
            trial = at(offset)
            if trial is None or trial == changes:
                return trial is not None
            if shared_snap._contact_change(ed, changes, trial, paths):
                return False
            if not self._fits(trial):
                return False
            if self.deferred:
                return True
            return legal(trial, offset, None) if legal else self._legal(context, trial, changes)

        found = alignment.choose(ed, places, target.to_itype(ed.dbu) - pya.Point(), native_snap.pitches(ed, grid), kept, allowed)
        if not found:
            return pya.DVector()
        offset, chosen = found
        trial, self.kept = at(offset), snap_pick.sites(chosen)
        label, guides = alignment.label(trial, chosen)
        if trial == changes:
            self.exact, self.guides = label, guides
            return pya.DVector()
        self.adjusted = context, trial, label + " · snapped", guides, (changes.values(), trial.values())
        return offset.to_dtype(ed.dbu)

    def _caller_base(self):
        """The caller extraction holding every placement's neighbours.

        Undo/Redo and child edits refresh the active child only. A stale
        caller base would place limits at old positions, so re-extract the
        live parent once per geometry generation of either editor.
        """
        parent = self.ed.parent
        if parent is None:
            return None
        if not parent.dirty and move_parent.matches(parent, parent.top):
            return parent.base
        key = (parent.top.cell_index(), id(parent.project), parent.geometry_generation,
               self.ed.geometry_generation)
        if self.caller is None or self.caller[0] != key:
            self.caller = key, parent.read()
        return self.caller[1]

    def _shared(self, tool, target, grid, context, changes, faults, kept):
        """Correct every occurrence and selected shape with one local shift.

        Faulty input searches the common grid run. Legal Partial input
        snaps to a clearance or edge landmark found in any placement. Each
        trial replays the complete parent, so no placement can be shorted.
        """
        from . import partial_snap, shared_snap

        ed = self.near
        zero = pya.DVector()
        paths = shared_snap.placement_paths(ed)
        rejected = []

        def assess(trial, offset):
            if self.deferred:
                return list(self._dimensions(trial))  # Contacts are compared separately.
            edits = {}
            for key, poly in trial.items():
                original, applied, modified = self.edits[key]
                if applied is not None:
                    applied = pya.ICplxTrans(offset) * applied
                else:
                    modified = _rectangle_trial(modified, poly)
                edits[key] = original, applied, modified
            issues, _ = stock_candidate.assess(self.near, {}, trial, edits, _ownership, final=True, near=True)
            return self._counted(issues, trial) if ed.free else issues

        def legal(trial, offset, contact):
            # Contact changes always veto. Defer their detached replay
            # until we need to explain a failed search.
            if not contact and not self._clear(trial):
                contact = "Closer to the parent"
            issues = None if contact else assess(trial, offset)
            if contact or issues:
                rejected.append((offset, trial, contact, issues))
                return False
            return True

        result = None
        if faults:
            result = shared_snap.solve(ed, tool, changes, target, grid, legal)
        elif tool == "partial" and not ed.stale:
            scopes = shared_snap.placements(ed, paths, ed.parent and self._caller_base())
            for offset, trial, label, guides in partial_snap.proposals(
                    ed, changes, target, grid, (), scopes, kept):
                if trial == changes:
                    self._keep(target, offset, guides)
                    self.exact, self.guides = label, guides
                    return zero
                if legal(trial, offset, shared_snap._contact_change(ed, changes, trial, paths)):
                    result = offset, trial, guides, label
                    break
            if not result and not rejected and self.exact is None:
                return self._aligned(tool, target, grid, context, changes, kept, paths, legal)
        elif not ed.stale:
            return self._aligned(tool, target, grid, context, changes, kept, paths, legal)
        if result:
            offset, trial, guides, label = result
            self._keep(target, offset, guides)
            comparison = changes.values(), trial.values()
            self.adjusted = context, trial, label + " · snapped", guides, comparison
            return offset.to_dtype(ed.dbu)
        if not faults:
            if rejected:
                # Show why the nearest landmark was withheld, never a guide.
                offset, trial, contact, issues = min(rejected, key=lambda item: item[0].length())
                delta = offset.to_dtype(ed.dbu)
                reason = contact or f"{issues[0].layer} {issues[0].message}"
                self.exact = f"No common snap · At Δ ({delta.x:g}, {delta.y:g}) µm · {reason}"
                self.guides = ()
            return zero
        self.limits = "No shared snap within range"
        if tool == "partial":
            # Name both placements and the amount when the limits are disjoint.
            clash = partial_snap.conflict(ed, changes, target, grid, faults,
                                          shared_snap.placements(ed, paths, ed.parent and self._caller_base()))
            if clash:
                self.limits += " · " + clash
        # A second occurrence may only fail after correcting the first.
        # Keep its diagnosis separate from markers for the actual pointer.
        def constraint(fault):
            scope, sep, _ = fault.message.partition(" · ")
            return fault.layer, fault.rule, scope if sep and scope.startswith("Parent ") else ""

        requested = {constraint(f) for f in faults}
        for offset, trial, contact, issues in sorted(rejected, key=lambda item: item[0].length()):
            if issues is None:
                issues = assess(trial, offset)
            # A nearer trial may still violate the original spacing.
            if any(constraint(f) in requested for f in issues):
                continue
            reason = contact or f"{issues[0].layer} {issues[0].message}"
            delta = offset.to_dtype(ed.dbu)
            self.limits += f" · At Δ ({delta.x:g}, {delta.y:g}) µm · {reason}"
            break
        return zero

    def _axial(self, tool, target, grid, changes, faults, layers):
        ed = self.ed
        if bool(target.x) == bool(target.y) or not layers.issubset(ed.base.tech.routing):
            return
        horizontal = bool(target.x)
        pitch = grid.x if horizontal else grid.y
        units = round(pitch / ed.dbu)
        if units <= 0 or abs(units * ed.dbu - pitch) > 1e-9:
            return
        step = units * ed.base.grid // gcd(units, ed.base.grid)
        limit = min(native_snap.tolerance(ed, layer) for layer in layers)
        amount = 0
        for fault in faults:
            layer = fault.layer
            if fault.blocking or layer not in layers:
                return
            derived = ed.base.process.correction_minimum(fault)
            if derived:
                if len(changes) != 1 or not next(iter(changes.values())).is_box():
                    return
                minimum = derived
            elif fault.rule in (layer + ".S1", layer + ".SW"):
                minimum = ed.base.clearance(layer, fault.rule.endswith(".SW"))
            elif tool == "partial" and fault.rule == layer + ".W1":
                minimum = ed.base.rules[layer].width
            else:
                return
            if fault.corner:
                amount = max(amount, native_snap.corner_shift(fault.corner, int(not horizontal), step))
                continue
            gap = fault.box.width() if horizontal else fault.box.height()
            if not 0 < gap < minimum or ed.free and 2 * gap < minimum:
                return  # From the other side the border pulls from half of its value at most, see snap_pick.
            amount = max(amount, (minimum - gap + step - 1) // step * step)
        drag = target.to_itype(ed.dbu) - pya.Point()
        span = drag.x if horizontal else drag.y
        if not 0 < amount <= min(limit, abs(span)) or span % units:
            return
        shift = -amount if span > 0 else amount
        offset = pya.Vector(shift, 0) if horizontal else pya.Vector(0, shift)
        trial = {}
        for key, poly in changes.items():
            old = key[1]
            if tool == "move":
                if old.moved(drag) != poly:
                    return
                trial[key] = poly.moved(offset)
            else:
                # Only infer Partial when the original contour is recovered
                # exactly by reversing the drag on the changed vertices.
                if old.holes() or poly.holes():
                    return
                fixed = set(old.each_point_hull())
                points = list(poly.each_point_hull())
                if pya.Polygon([p if p in fixed else p - drag for p in points]) != old:
                    return
                trial[key] = pya.Polygon([p if p in fixed else p + offset for p in points])
        yield offset, trial, None, ()

    def _fits(self, trial, wires=None):
        """Are width and spacing of metal met at this place? Quick, and enough while the whole check waits."""
        return self._clear(trial) and not any(self._dimensions(trial, wires))

    def _dimensions(self, trial, wires=None):
        """Local metal measurements for choosing the same repairs while a replay waits."""
        ed, base = self.near, self.near.base
        if not ed.free or ed.parent:
            return
        for layer, metal, rest in self._metal(trial, wires):
            rule = base.rules[layer]
            space, distance = base.process.partial_spacing(layer)

            def measurements(region):
                for pair in region.width_check(rule.width).each():
                    yield base.process.width_code(layer), "width", pair, rule.width
                for pair in region.space_check(distance).each():
                    yield space, "space", pair, distance
                if layer in base.tech.wide:
                    more = base.clearance(layer, True)
                    gaps = region.space_check(more)
                    if not gaps.is_empty():
                        wide = base.process.wide_region(layer, region)
                        for pair in gaps.each():
                            if not wide.interacting(pya.Region(pair.polygon(0))).is_empty():
                                yield layer + ".SW", "space", pair, more

            metal, rest = metal.merged(), pya.Region(rest).merged()
            # A defect already on either side does not depend on this place.
            known = {(code, str(pair)) for part in (metal, rest) for code, _, pair, _ in measurements(part)}
            for code, kind, pair, minimum in measurements((metal + rest).merged()):
                if (code, str(pair)) not in known:
                    yield base.process._gauge(code, layer, kind, pair, minimum * ed.dbu, spacing=kind == "space")

    def _clear(self, trial):
        """Does a snap to this place keep away from the parent that is outlined around a child?"""
        ed = self.ed
        return not ed.free or not ed.outline or ed.outline.allows(
            [(key[0], lambda key=key: ed.base.probe(key[0], key[1].point_hull(0)), self.pointer[key], poly)
             for key, poly in trial.items()])

    def _metal(self, trial, wires=None):
        """(layer, metal after the edit, polygons around it that stay) for this place and the wires that follow."""
        from . import partial_snap
        edits = {e.layer: e for e in wires.plan.edits} if wires and wires.replaces else {}
        for layer in ({key[0] for key in trial} | set(edits)).intersection(self.ed.base.tech.routing):
            if layer in edits:
                metal = pya.Region([wire_drag.wire_follow._polygon(value) for value, _, _ in edits[layer].added])
            else:
                metal = pya.Region([p for key, p in trial.items() if key[0] == layer])
            gone = [polygon for polygon, _ in edits[layer].dropped] if layer in edits else ()
            around = metal.bbox().enlarged(self.ed.base.clearance(layer, True))
            yield layer, metal, partial_snap.unselected(self.near, {} if gone else trial, layer, around, gone)

    def _legal(self, context, trial, raw, *, corner=False):
        ed = self.near
        if corner or any(ed.base.process.needs_snap_replay(key[0], key[1].bbox() + poly.bbox() + raw[key].bbox())
               for key, poly in trial.items()):
            # Remove the source first. Otherwise it can hide a lost branch
            # by joining two unrelated landing islands in the baseline.
            if len(trial) != 1 or ed.stale:
                return False
            key, = trial
            if key not in self.edits or not raw[key].is_box() or not trial[key].is_box():
                return False
            layout = editor.trial(ed)
            top = layout.cell(ed.top.cell_index())
            stock_candidate._sources(ed.top, top, trial, self.edits)[key].delete()
            fixed = editor.Physical(top, ed.base.anchors)

            def contacts(poly):
                return native_snap.contacts(fixed, key[0], pya.Region(poly))

            if not contacts(key[1]) == contacts(raw[key]) == contacts(trial[key]):
                return False
            original, applied, modified = self.edits[key]
            if applied is not None:
                shift = trial[key].bbox().p1 - raw[key].bbox().p1
                applied = applied.dup()
                applied.disp = applied.disp + shift
            elif modified is not None:
                modified = _rectangle_trial(modified, trial[key])
            else:
                return False
            edits = {key: (original, applied, modified)}
            faults, _ = stock_candidate.assess(ed, {}, trial, edits, _ownership, near=True)
            return not faults

        key = tuple(trial.items())
        if not ed.stale and self.correction and self.correction[0] == context and key in self.correction[1]:
            return not self._counted(self.correction[1][key], trial)
        faults = self._evaluate(trial)
        if not ed.stale:
            # The same few places are proposed again while the pointer passes them. A parent
            # and the replay of a device mask have more inputs, so only the last one counts there.
            if (not self.correction or self.correction[0] != context or ed.parent
                    or any(layer not in ed.base.rules for (layer, *_), _ in key)):
                self.correction = context, {}
            self.correction[1][key] = faults
        return not self._counted(faults, trial)

    def _evaluate(self, changes):
        if any(key[0] not in self.ed.base.rules for key in changes):
            # Replay device masks with their native properties and check
            # retained body contacts, even when testing a snap alternative.
            edits = self.edits.copy()
            for key, poly in changes.items():
                original, applied, modified = edits[key]
                if applied is not None:
                    # A snap alternative moves farther than the native tool.
                    moved = applied.dup()
                    moved.disp = moved.disp + (poly.bbox().p1 - key[1].transformed(applied).bbox().p1)
                    edits[key] = original, moved, modified
                elif modified:
                    edits[key] = original, applied, _rectangle_trial(modified, poly)
            faults, self.parent_count = stock_candidate.assess(
                self.near, {}, changes, edits, _ownership)
            return faults
        if self.near.parent:
            return self._evaluate_full(changes)
        from . import move_window
        window = move_window.isolate(self.near, changes)
        if window is not None:
            faults = self._evaluate_full(changes, window)
            # Multiple markers of one rule can depend on the global spatial
            # index's traversal order. Preserve the full check's first marker.
            if len({v.rule for v in faults}) == len(faults):
                return faults
        return self._evaluate_full(changes)

    def _evaluate_full(self, changes, window=None):
        ed = self.near

        def read(top):
            # A window is a detached cell without the schematic.
            return ed.read(top) if window is None else editor.snapshot(top, None)

        near = net_window.trial(ed, changes) if window is None else None
        if near is not None:
            try:
                before, current, replacements = near
                return self._compare(before, current, replacements)
            except net_window.Unproven:
                pass
        if window is None:
            trial = editor.trial(ed)
            top = trial.cell(ed.top.cell_index())
            if ed.parent and ed.parent.protect:
                parent_trial = move_parent.ParentTrial(ed, trial)
                before = ed.base if move_parent.matches(ed, top) else read(top)
            else:
                before = read(top) if ed.stale else ed.base
        else:
            trial, before, changes = window
            top = trial.top_cell()
        replacements = []
        # Remove one copy per selected source before inserting anything.
        # This also handles a batch that swaps two coincident destinations.
        for (layer, old, prop_id, _), new in changes.items():
            shapes = top.shapes(trial.find_layer(*ed.base.tech.layers[layer]))
            source = next((s for s in shapes.each_touching(old.bbox())
                           if s.prop_id == prop_id and _geometry(s)
                           and s.polygon == old), None)
            if source is None:
                raise ValueError("Move source changed")
            if not new.num_points_hull() or not new.area():
                return [Violation("EMPTY", "Empty shape", layer, old.bbox())]
            net = editor.tag(source, editor.NET)
            source.delete()
            replacements.append((layer, old, new, net))
        for layer, _, new, net in replacements:
            shape = top.shapes(trial.find_layer(*ed.base.tech.layers[layer])).insert(new)
            if net:
                shape.set_property(editor.NET, editor.PREFIX + net)
        current = read(top)
        faults = self._compare(before, current, replacements)
        if ed.parent and ed.parent.protect:
            parents = parent_trial.check(replacements)
            self.parent_count = len(parents)
            return parents + faults
        return faults

    def _compare(self, before, current, replacements):
        faults = current.violations_since(before, drc=self.ed.mode != "Post Edit")
        if any(v.rule == "SHORT" for v in faults):
            # Dragging an edge/vertex can leave the wire's first point
            # unchanged. Include it among moved anchors so the marker
            # prefers contact with the *other* net over the old edge.
            moved = {editor.Anchor(net, layer, poly.point_hull(0), "wire")
                     for layer, _, poly, net in replacements if net}
            existing = set(before.report())
            shorts = [v for v in current.report() if v.rule == "SHORT" and v not in existing]
            current._localize_shorts(before, shorts, moved)
            faults = shorts + [v for v in faults if v.rule != "SHORT"]
        return stock_candidate.wire_faults(before, current, replacements, faults, _ownership)
