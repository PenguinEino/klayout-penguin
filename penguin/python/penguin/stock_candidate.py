# SPDX-License-Identifier: GPL-3.0-or-later
"""Detached replay of native Move transforms and final Partial geometry."""
import json
from typing import NamedTuple

from . import device_edit, device_guard, editor, move_parent, net_window, occurrences, schematic, taps
from .tech import Violation, pya


class InstanceMove(NamedTuple):
    name: str
    index: int
    prop_id: int
    source: pya.ICplxTrans
    applied: pya.ICplxTrans


def capture(ed, obj, applied):
    """Copy values only. An EditorHooks path and its elements expire on return."""
    steps = list(obj.each_inst())
    if not ed.project or len(steps) != 1 or applied is None:
        raise ValueError("Select a bound instance directly in the attached cell")
    inst = steps[0].inst()
    uid = inst.property(schematic._ID)
    name = schematic.instance_name(inst)
    if not name or inst.is_regular_array():
        raise ValueError("Only singly placed bound devices and blocks")
    trans = inst.cplx_trans
    if any(t.mag != 1 or t.angle % 90 for t in (trans, applied)):
        raise ValueError("Non-orthogonal or scaled placement")
    return uid, InstanceMove(name, inst.cell_index, inst.prop_id, trans.dup(), applied.dup())


def shape_value(shape):
    """Match PartialService::modify_shape without keeping a synthetic Shape."""
    if shape.is_box():
        return "box", shape.box.dup()
    if shape.is_path():
        return "path", shape.path.dup()
    if shape.is_simple_polygon():
        return "simple_polygon", shape.simple_polygon.dup()
    return "polygon", shape.polygon.dup()


def preview_inputs(ed):
    """Compare local records once per definition, without expanding arrays.

    Undo can leave both display snapshots dirty and a parent-only edit can
    precede its signal. Retain detached values, including property IDs and
    duplicates, for the current gesture only.
    """
    top = (ed.parent or ed).top
    layout = top.layout()
    if ed.view.is_transacting() or layout != ed.top.layout():
        return None
    scopes = (ed, ed.parent) if ed.parent else (ed,)
    try:
        projects = tuple((s.dirty, s.protect, s.internal, json.dumps(s.project)) for s in scopes)
    except (TypeError, ValueError):
        return None
    layers = tuple((i, layout.get_info(i).dup()) for i in layout.layer_indices())
    indices = {top.cell_index(), *top.called_cells()}
    # Bound the extra live copies. Larger designs retain the full trial.
    budget = 4096 - len(indices)
    if budget < 0 or ed.top.cell_index() not in indices:
        return None
    cells = []
    for k in sorted(indices):
        cell = layout.cell(k)
        # Editable copies can depend on unique parentage outside this tree.
        if any(parent not in indices for parent in cell.each_parent_cell()):
            return None
        budget -= cell.child_instances()
        if budget < 0:
            return None
        instances = tuple((i.prop_id, editor.owned_array(i)) for i in cell.each_inst())
        shapes = []
        for index, _ in layers:
            local = cell.shapes(index)
            budget -= local.size()
            if budget < 0:
                return None
            for shape in local.each():
                if shape.is_text():
                    value = shape.text.dup()
                elif shape.is_box() or shape.is_path() or shape.is_polygon():
                    value = shape_value(shape)
                else:
                    return None
                shapes.append((index, hash(shape), shape.prop_id, value))
        cells.append((cell.cell_index(), cell.name, cell.prop_id, cell.is_library_cell(),
                      cell.is_pcell_variant(), instances, shapes))
    return editor.current(top), layout.dbu, layers, projects, cells


def clean_inputs(ed):
    """For a design too large to compare. No edit since the extraction of the base."""
    if ed.stale or ed.parent or ed.view.is_transacting():
        return None
    try:
        return ed.geometry_generation, json.dumps(ed.project)
    except (TypeError, ValueError):
        return None


def _relocate(top, project, moves, changes):
    if not moves:
        return False
    units = schematic._instances(top, project)
    moved = False
    for uid, move in moves.items():
        inst = units.get(uid)
        if (inst is None or inst.cell_index != move.index
                or inst.prop_id != move.prop_id and not device_edit.changed(inst)
                or inst.cplx_trans != move.source):
            raise ValueError("Instance or placement changed. Restart Move")
        inst.transform(move.applied)
        if inst.cplx_trans != move.applied * move.source:
            raise ValueError("Cannot confirm native instance transform")
        moved |= inst.cplx_trans != move.source
        if changes is not None:
            # Used only to attribute a parent error to one occurrence.
            for layer, spec in editor.current(top).layers.items():
                index = top.layout().find_layer(*spec)
                if index is not None:
                    local = pya.Region(inst.cell.begin_shapes_rec(index))
                    if not local.is_empty():
                        changes.setdefault(layer, pya.Region()).insert(
                            local.transformed(move.source) ^ local.transformed(inst.cplx_trans))
    return moved


def _copies(top, layer, old, prop_id, original):
    index = top.layout().find_layer(*editor.current(top).layers[layer])
    if index is None:
        raise ValueError("Source layer disappeared")
    # Match the callback key *before* filtering by primitive type. Two
    # sources of different types with one key would hide a selected object.
    found = {}
    for s in top.shapes(index).each_touching(old.bbox()):
        if (s.prop_id != prop_id or not (s.is_box() or s.is_path() or s.is_polygon())
                or s.polygon != old):
            continue
        identity = hash(s)
        if identity in found:
            raise ValueError("Ambiguous source shape identity")
        found[identity] = s
    return {identity: s for identity, s in found.items() if shape_value(s) == original}


def _sources(live, top, shapes, edits):
    """Match native identities before replaying interchangeable copies.

    Layout.assign does not preserve shape IDs. A coincident equal polygon
    alone is insufficient: also require exact type, path details, properties
    and multiplicity. Consume one independent copy per selected live ID.
    """
    groups = {}
    for key in shapes:
        signature = (*key[:3], edits[key][0])
        groups.setdefault(signature, []).append(key)
    sources = {}
    for signature, selected in groups.items():
        originals = _copies(live, *signature)
        copies = _copies(top, *signature)
        if len(copies) != len(originals) or any(key[3] not in originals for key in selected):
            raise ValueError("Changed, missing or ambiguous source shape")
        sources.update(zip(selected, copies.values()))
    return sources


def pad_net(project, layer, shape):
    """Only generated pads have the movable rectangle/label contract."""
    if not project or "fixed_masters" in project or layer != schematic.process.PORT_LAYER:
        return None
    uid = shape.property(schematic._ID)
    if uid is not None:
        return next((p["net"] for p in project["ports"]
                     if uid == schematic._uid(p["name"], "port")), None)


def _replace(live, top, shapes, edits, project):
    """Resolve every source before moving any, preserving type and properties."""
    sources = _sources(live, top, shapes, edits)
    replacements, pads = [], []
    for key, new in shapes.items():
        layer, old, _, _ = key
        _, applied, modified = edits[key]
        source = sources[key]
        net = pad_net(project, layer, source)
        if net is not None:
            pads.append((net, new.bbox()))
        replacements.append((layer, old, new, editor.tag(source, editor.NET), source, applied, modified))
    for layer, old, new, net, source, applied, modified in replacements:
        props = source.prop_id
        if applied is not None:
            source.transform(applied)
        else:
            name, value = modified
            setattr(source, name, value)
        if source.polygon != new or source.prop_id != props or editor.tag(source, editor.NET) != net:
            raise ValueError("Cannot confirm native shape change")
    return [entry[:4] for entry in replacements], pads


def _short(exc):
    return isinstance(exc, device_guard.BrokenContact) and exc.fault and exc.fault.rule == "SHORT"


def _fault(exc, bounds):
    if isinstance(exc, device_guard.BrokenContact) and exc.fault:
        return exc.fault
    return Violation("INVALID", str(exc), schematic.process.PORT_LAYER, bounds)


def _baseline(ed, top):
    """The current extraction, with the wire identities of this copy. A preview only."""
    if ed.stale or ed.parent or ed.base.witnesses or hasattr(ed.base, "device_fault"):
        return None
    return ed.base.after_rollback(top)


def _before(ed, top, matched):
    """A verified live baseline still needs exact detached wire identities."""
    if (matched is ed.base and not ed.stale and not ed.parent and not ed.project
            and not matched.witnesses):
        # Layout.assign may reorder shape IDs like native Undo. Check the
        # clone's complete geometry, labels and anchors independently, then
        # require identical per-cell wire multisets before remapping IDs.
        if matched.matches(top, editor.anchors(top, None)):
            remapped = matched.after_rollback(top)
            if remapped is not None:
                return remapped
        return ed.read(top)  # The copy is not what the layout was. Judge it without any earlier result.
    state = ed.read(top)
    state.take_checks(ed.base)
    return state


def wire_faults(before, current, replacements, issues, ownership):
    """Prefer the known moved wire's peer over a generic component marker."""
    direct = []
    for layer, old, new, net in replacements:
        if layer in before.tech.routing and not net:
            for fault in ownership(before, current, layer, old, new):
                if fault not in direct:
                    direct.append(fault)
    if not direct:
        return issues
    others = [v for v in issues if v not in direct]
    if len(replacements) != 1 or len(direct) != 1 or direct[0].rule != "SHORT":
        return direct + others

    layer, old, new, _ = replacements[0]
    peer = direct[0]
    owner = before.probe(layer, old.point_hull(0))
    if not before.probe(layer, peer.box.center()) - owner:
        return direct + others
    cluster = current._cluster(layer, new.point_hull(0))

    def same_site(v):
        # A bare extension can add strips on both sides of its own spur.
        # Replace only the generic marker on this component's join or
        # spur. Keep other contacts, even of the same pair of nets.
        if (v.rule != "SHORT" or v.layer != layer or v.nets != peer.nets
                or current._cluster(layer, v.box.center()) != cluster):
            return False
        if v.box.touches(peer.box):
            return True
        site = pya.Region(v.box)
        if pya.Region(new).interacting(site).is_empty():
            return False
        prior = {n for _, _, names in before._touches(layer, site) for n in names}
        return prior == owner

    return direct + [v for v in others if not same_site(v)]


def placements(root, index):
    if index == root.cell_index():
        return (("", pya.ICplxTrans()),)
    cell = root.layout().cell(index)
    return tuple(occurrences._paths(root, index, set(cell.caller_cells()), root.name, pya.ICplxTrans()))


def placed_faults(before, current, layer, old, new, paths, ownership):
    """Only the metal moves. Each occurrence keeps its own electrical owner."""
    for path, trans in paths:
        if not path:
            yield from ownership(before, current, layer, old, new)
            continue
        for fault in ownership(before, current, layer, old.transformed(trans), new.transformed(trans)):
            yield fault._replace(message=f"{path} · {fault.message}")


def _near(ed, shapes, ownership, drc):
    """The same comparison on the touched nets alone, or None if they do not decide."""
    try:
        part = net_window.trial(ed, shapes)
        if part is None:
            return None
        before, current, wires = part
        return wire_faults(before, current, wires, current.violations_since(before, drc=drc), ownership)
    except net_window.Unproven:
        return None


def assess(ed, moves, shapes, edits, ownership, *, final=False, matched=None, nested=None, wires=None, near=False):
    """Replay one complete candidate from a fresh, isolated pair of states.

    A preview may ask for ``near``. The check before a click never does.
    """
    if near and shapes and not (moves or nested or wires):
        faults = _near(ed, shapes, ownership, ed.stops_drawing if final else ed.mode != "Post Edit")
        if faults is not None:
            return faults, 0
    layout = editor.trial(ed)
    top = layout.cell(ed.top.cell_index())
    parent = None
    if ed.parent and ed.parent.protect:
        parent = move_parent.ParentTrial(ed, layout, fresh=True)
    # The check before a click extracts the original state as well.
    before = None if final or nested else _baseline(ed, top)
    if before is None:
        before = _before(ed, top, matched if final and not moves else None)
    replacements, pads = _replace(ed.top, top, shapes, edits, ed.project)
    nested_wires = []
    if nested:
        if moves or ed.parent:
            raise ValueError("Mixed placement and nested edit")
        for index, (changes, values) in nested.items():
            editor.checked_callers(ed.top, ed.top.layout().cell(index))
            paths = placements(top, index)
            if not paths:
                raise ValueError("Move outside attached hierarchy")
            replaced, _ = _replace(ed.top.layout().cell(index), layout.cell(index), changes, values, None)
            nested_wires.extend((layer, old, new, paths) for layer, old, new, net in replaced
                                if layer in before.tech.routing and not net)
    areas = {} if parent else None
    moved = _relocate(top, ed.project, moves, areas)
    if wires:
        wires.install(top)
    if pads:
        # The original snapshot passed this exact check. Only
        # reject a proven port violation after a complete, property-safe replay.
        try:
            if ed.free:
                from . import port_pairs
                port_pairs.complete(top, ed.project, lambda: ed.top)
            schematic._ports(top, ed.project)
        except ValueError as exc:
            bounds = pya.Box()
            for _, box in pads:
                bounds += box
            return [Violation("INVALID", str(exc), schematic.process.PORT_LAYER,
                              bounds, tuple(sorted({net for net, _ in pads})))], 0
    drc = ed.stops_drawing if final else ed.mode != "Post Edit"
    try:
        current = ed.read(top, before=before)
        if moved and drc and not (final or ed.parent or shapes or wires):
            current.process.preview_move(before.process)
        if wires:
            wires.mark(current)
        issues = [] if current.same_inputs(before) else current.violations_since(
            before, drc=drc, allow_device_moves=moved)
        issues = wire_faults(before, current, replacements, issues, ownership)
        if nested_wires:
            issues = [fault for args in nested_wires
                      for fault in placed_faults(before, current, *args, ownership)] + issues
        if before.witnesses or current.witnesses:
            taps.check_retained(before, current, moved)
        if wires:
            issues = wires.explain(issues)
            cut = wires.fault(before, current, ed.project) if not any(v.blocking for v in issues) else None
            if cut:
                issues.insert(0, cut)
    except ValueError as exc:
        changed = None if _short(exc) else device_edit.explain(top, ed.project, before, exc)
        if changed:
            return [changed], 0
        if final and not (isinstance(exc, device_guard.BrokenContact) and exc.fault):
            # An unsuccessful reconstruction is not itself proof of a fault.
            raise
        bounds = pya.Box()
        for uid in moves:
            bounds += schematic._instances(top, ed.project)[uid].bbox()
        for poly in shapes.values():
            bounds += poly.bbox()
        issues = [_fault(exc, bounds)]
    if parent:
        if wires:
            for layer, _, region in wires.plan.lines:
                areas.setdefault(layer, pya.Region()).insert(region)
        faults = parent.check(replacements, moved=moved, areas=areas, final=final, wires=wires)
        if faults:
            return faults + issues, len(faults)
    return issues, 0
