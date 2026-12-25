# SPDX-License-Identifier: GPL-3.0-or-later
"""Detached preflight of a complete native Delete or Cut selection."""
from . import device_edit, editor, move_parent, schematic, stock_candidate
from .tech import Violation, pya


def ready(ed):
    """Check both protected scopes without synchronizing a changed binding."""
    if ed.view.is_transacting() or ed.mode not in editor.CHOICES:
        return False
    for scope in (ed, ed.parent) if ed.parent else (ed,):
        # fresh() would synchronize the live binding on an ECO Undo.
        if (not scope.protect or scope.internal or scope.mode != ed.mode
                or scope.top.layout() != ed.top.layout() or hasattr(scope.base, "device_fault") and not scope.free
                or scope.top.property(editor.REVISION) != scope.revision):
            return False
    ed.fresh()
    return True


def assess_shapes(ed, edit, *, preview=None, placement=None):
    """Run edit(top) on a detached layout.

    The callback returns changed areas by layer for occurrence localization,
    or a proven Violation. Uncertain replay raises and defers to Guard.
    Optional preview(before, result, issues) also sees nonblocking findings.
    For placement, edit(top, before) can inspect the previous connectivity
    and placement(state) receives the candidate for terminal annotations.
    """
    if not ready(ed):
        if preview is not None or placement is not None:
            raise ValueError("Editor baseline unavailable")
        return None, False
    issues, parent = shape_faults(ed, edit, preview=preview is not None or placement is not None,
                                  review=preview, placement=placement)
    return (issues[0] if issues else None), parent


def shape_faults(ed, edit, *, preview, review=None, placement=None):
    """Replay one batch after ready(). Only hover includes Notify warnings."""
    try:
        ed.check_scope()
    except editor.OutsideScope as exc:
        return [Violation("UNSUPPORTED", str(exc), "", ed.top.bbox())], bool(ed.parent)
    # Release borrowed cell/shape wrappers and extraction state before the
    # detached layout. A retry can otherwise free wrappers after their owner.
    layout = editor.trial(ed)
    return _replay(layout, ed, edit, preview, review, placement)


def _replay(layout, ed, edit, preview, review, placement):
    top = layout.cell(ed.top.cell_index())
    parent = move_parent.ParentTrial(ed, layout, fresh=True) if ed.parent else None
    # Undo/Redo can precede the dock notification. Check the live wire IDs
    # and all physical inputs before attempting reuse on the detached copy.
    matched = None
    if (not ed.dirty and not ed.parent and not ed.project and not ed.base.witnesses
            and ed.base.matches(ed.top, editor.anchors(ed.top, None), identities=True)):
        matched = ed.base
    before = stock_candidate._before(ed, top, matched)
    areas = edit(top, before) if placement is not None else edit(top)
    if isinstance(areas, Violation):
        return [areas], False
    drc = ed.stops_drawing or (preview and ed.mode == "Notify")
    issues = []
    try:
        current = ed.read(top, before=before)
        if not current.same_inputs(before):
            issues = current.violations_since(before, drc=drc)
    except ValueError as exc:
        changed = None if stock_candidate._short(exc) else device_edit.explain(top, ed.project, before, exc)
        fault = changed or getattr(exc, "fault", None)
        if not fault:
            raise
        issues = [fault]
    else:
        if placement is not None:
            placement(current)
        if review is not None:
            review(before, current, issues)
    if parent:
        faults = parent.check([], areas=areas, final=not preview)
        if faults:
            # A short inside the cell shows up in the parent too, under the
            # names of the parent. Explain it with the nets of this cell.
            if any(v.blocking for v in issues):
                return issues + faults, False
            return faults + issues, True
    return issues, False


def _required(ed, top, objects):
    # Select All can include nested paths. Never infer the effect of removing
    # a descendant. A direct required binding is lost regardless of what else
    # is selected, including the matching label, pad or connected wires.
    layout = ed.top.layout()
    port = schematic.process.PORT_LAYER
    pads = layout.find_layer(*ed.base.tech.layers[port])
    labels = layout.find_layer(*ed.base.tech.labels[port])
    ports = {schematic._uid(p["name"], "port"): p["net"] for p in ed.project["ports"]}
    for obj in objects:
        if obj.is_cell_inst():
            steps = list(obj.each_inst())
            if len(steps) != 1:
                continue
            inst = steps[0].inst()
            bound = schematic._instances(top, ed.project).get(inst.property(schematic._ID))
            if (bound is not None and (bound.prop_id == inst.prop_id or device_edit.changed(bound)) and bound.cell_inst == inst.cell_inst):
                name = schematic.instance_name(bound)
                return Violation("INVALID", f"{name} is required by the schematic", port, bound.bbox())
        elif obj.layer in (pads, labels) and not any(obj.each_inst()):
            net = ports.get(obj.shape.property(schematic._ID))
            if net:
                return Violation("INVALID", f"Port {net} requires its {port} pad and label",
                                 port, obj.shape.bbox(), (net,))


def _delete(ed, top, objects):
    if ed.project:
        required = _required(ed, top, objects)
        if required:
            return required
    layout = ed.top.layout()
    layers = {layout.find_layer(*spec): name for name, spec in ed.base.tech.layers.items()}
    labels = {layout.find_layer(*spec): name for name, spec in ed.base.tech.labels.items()}
    edits, sources = {}, []
    for obj in objects:
        if obj.is_cell_inst() or any(obj.each_inst()):
            raise ValueError("Not a direct shape selection")
        shape = obj.shape
        if shape.is_text() and obj.layer in labels:
            layer = labels[obj.layer]
            index = top.layout().find_layer(*ed.base.tech.labels[layer])
            copy, = (s for s in top.shapes(index).each(pya.Shapes.STexts)
                     if s.prop_id == shape.prop_id and s.text == shape.text)
            sources.append((layer, copy))
        elif obj.layer in layers and (shape.is_box() or shape.is_path() or shape.is_polygon()):
            layer = layers[obj.layer]
            key = layer, shape.polygon.dup(), shape.prop_id, hash(shape)
            if key in edits:
                raise ValueError("Duplicate source")
            edits[key] = (stock_candidate.shape_value(shape),)
        else:
            raise ValueError("Unsupported source")

    matched = stock_candidate._sources(ed.top, top, edits, edits)
    sources.extend((key[0], shape) for key, shape in matched.items())
    areas = {}
    for layer, source in sources:
        if ed.parent:
            region = areas.setdefault(layer, pya.Region())
            region.insert(source.bbox().enlarged(1) if source.is_text() else source.polygon)
        source.delete()
    return areas


def assess(ed, objects):
    """Return a proven fault and whether it arose in a parent occurrence."""
    if (not objects or sorted(objects) != sorted(ed.view.each_object_selected())
            or any(obj.cv_index != ed.view.active_cellview_index or obj.top != ed.top.cell_index()
                   or not obj.is_valid(ed.view) for obj in objects)):
        return None, False
    return assess_shapes(ed, lambda top: _delete(ed, top, objects))
