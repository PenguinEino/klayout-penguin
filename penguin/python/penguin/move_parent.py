# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a native edit of one shared definition in its complete parent layout."""
from itertools import combinations

from . import device_guard, editor, keep_connected, occurrences, schematic, taps
from .tech import Violation, pya


def matches(ed, cell):
    # Undo and a new gesture can arrive before the deferred change signal.
    binding = schematic.instance_name if ed.project else None
    return ed.base.matches(cell, ed.anchors(cell), binding)


class ParentTrial:
    """The supplied detached layout is shared with the local Move trial."""

    def __init__(self, ed, layout, *, fresh=False):
        parent = ed.parent
        self.root = layout.cell(parent.top.cell_index())
        self.child = layout.cell(ed.top.cell_index())
        self.project = parent.project
        self.read = parent.read
        self.enforce = parent.stops_drawing
        self.wires = None
        self.mode = parent.mode
        self.callers = set(self.child.caller_cells())
        if self.root.cell_index() not in self.callers:
            raise ValueError(f"{self.root.name} no longer contains {self.child.name}")
        self.before = (parent.base if not fresh and matches(parent, self.root)
                       else self.read(self.root))
        self.points = list(keep_connected._points(self.root, self.before.tech))

    def _review(self, drc, moved):
        current = self.read(self.root, before=self.before)
        if self.wires:
            self.wires.mark(current)
        previous = self.before
        if current.same_inputs(previous):
            return current, previous, []
        faults = current.violations_since(previous, drc=drc, allow_device_moves=moved)
        if self.before.witnesses or current.witnesses:
            taps.check_retained(self.before, current, moved)
        if self.wires and not any(v.blocking for v in faults):
            # A wire of the parent on a device of this cell cannot follow.
            cut = keep_connected.broken(self.before, current, self.project, self.points)
            if cut:
                faults = [cut, *faults]
        return current, previous, faults

    def review(self, *, moved=False, final=False):
        """Return the extraction and diagnostics in parent coordinates."""
        drc = self.enforce if final else self.mode != "Post Edit"
        try:
            current, previous, faults = self._review(drc, moved)
        except device_guard.BrokenContact as exc:
            if not exc.fault:
                raise
            faults = [exc.fault]
            current, previous = None, self.before
        return current, previous, faults

    def check(self, replacements, *, moved=False, areas=None, final=False, wires=None):
        self.wires = wires
        current, previous, faults = self.review(moved=moved, final=final)
        if not faults:
            return []

        paths = list(occurrences._paths(self.root, self.child.cell_index(), self.callers,
                                        self.root.name, pya.ICplxTrans()))
        if not paths:
            raise ValueError("No placement of " + self.child.name)
        direct = {}
        if current is not None and any(v.rule == "SHORT" for v in faults):
            faults, direct = _shorts(current, previous, paths, replacements, faults)

        # Use the changed contour, including removals that expose an
        # unassigned stub, to distinguish adjacent placements of this cell.
        changes = {} if areas is None else areas
        for layer, old, new, _ in replacements:
            changes.setdefault(layer, pya.Region()).insert(pya.Region(old) ^ pya.Region(new))
        retained = (previous, self.child.name) if not replacements and areas else None
        return [direct[i] if i in direct else occurrences._localize(f, paths, changes, retained=retained)
                for i, f in enumerate(faults)]


def _shorts(current, previous, paths, replacements, faults):
    # An edge drag need not change the first vertex of a tagged wire.
    # Prefer the contact with its peer even if its anchor did not move.
    moved = set(current._beyond(set(previous.given)))
    existing = set(previous.report())
    shorts = [v for v in current.report() if v.rule == "SHORT" and v not in existing]
    by_component = {}
    for path, trans in paths:
        for layer, old, new, _ in replacements:
            owners = previous.probe(layer, trans * old.point_hull(0))
            point = trans * new.point_hull(0)
            if len(owners) != 1 or len(current.probe(layer, point)) < 2:
                continue
            owner, = owners
            moved.add(editor.Anchor(owner, layer, point, "wire"))
            cluster = current._cluster(layer, point)
            by_component.setdefault((cluster, layer), []).append((path, trans, owner, new.transformed(trans)))

    # Two copies of the new geometry may touch each other in previously
    # empty space. There is no retained obstacle for _localize_shorts to
    # locate. Match the actual shorted component, not just its net names.
    direct = {}
    for (cluster, layer), pieces in by_component.items():
        if len({owner for _, _, owner, _ in pieces}) < 2:
            continue
        names = tuple(sorted(current._owners[cluster]))
        extent = pya.Box()
        for net in names:
            for anchor in current._groups[net][cluster]:
                extent += anchor.point
        index = next((i for i, fault in enumerate(shorts)
                      if fault.nets == names and fault.box == extent), None)
        if index is None:
            continue
        for (path, trans, owner, poly), (other, _, peer, shape) in combinations(pieces, 2):
            if path == other or owner == peer or not poly.bbox().touches(shape.bbox()):
                continue
            site = current._contact_box(pya.Region(poly), pya.Region(shape))
            if site is not None:
                fault = shorts[index]
                direct[index] = fault._replace(message=f"Parent {path} ↔ {other} · {fault.message}",
                                               layer=layer, box=trans.inverted() * site)
                break
    current._localize_shorts(previous, shorts, moved)
    return shorts + [v for v in faults if v.rule != "SHORT"], direct


def invalid(ed, changes, error):
    layer = next(iter(changes))[0]
    bounds = pya.Box()
    for poly in changes.values():
        bounds += poly.bbox()
    return [Violation("INVALID", f"Parent {ed.parent.top.name} · {error}", layer, bounds)]
