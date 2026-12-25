# SPDX-License-Identifier: GPL-3.0-or-later
"""The default mode: check what is drawn, let every other edit pass.

A Move, Partial, Delete, Paste, transform, Undo, Redo, Swap or Update may leave shorts, cut
wires or missing devices. The next edit has to work on such a layout as well.
survey() reads it, and troubles() lists what is left to repair. The official
DRC and LVS judge the result, nothing is waived here.
"""
from . import device_edit, device_guard, editor, explain_layout, meetings, port_pairs, schematic
from .physical import Anchor, Physical
from .tech import Violation, pya
from .wording import pick

SHOWN = 100  # Markers of open problems on the canvas. The Check list has all of them.

# Transactions of the native tools that add a new object. "Combine shape with
# background" cuts existing metal, and its merge mode is checked before the click.
_DRAWN = frozenset(("Create path", "Create box", "Create polygon", "Create point", "Create path segment",
                    "Create text", "Create instance", "Create reference cell", ""))


def drawing(description):
    """Does this transaction draw something new? An empty name continues a Path."""
    return description in _DRAWN


def _missing(top, project):
    """Terminals of what is still in place, and the first thing that is not."""
    found = explain_layout.Terminals(top, project)
    items = editor._Inputs(Anchor(*a) for a in found.anchors)
    unknown, witnesses = [], []
    try:
        for a in editor._hierarchy_anchors(top, project, {}, {}):
            (unknown if a.label.startswith("unknown.") else items if a.layer is not None else witnesses).append(a)
    except (ValueError, KeyError):
        pass  # The labels of a block whose schematic no longer fits.
    items.unknown_labels, items.witnesses = tuple(unknown), tuple(witnesses)
    if not found.faults:
        return items, found.reason, pya.Box(), ""
    problem = explain_layout.fault_problem(found.faults[0])
    more = len(found.faults) - 1
    title = problem.title + (pick(f"（ほか {more} 件）", f" ({more} more)") if more else "")
    return items, title, problem.box, problem.instance


def anchors(top, project):
    """Like editor.anchors, but a missing or copied device only loses its own terminals."""
    try:
        return editor.anchors(top, project)
    except (ValueError, RuntimeError):
        if not project:
            raise
        return _missing(top, project)[0]


def survey(top, project):
    """Extract any layout. device_fault names the first damage to the schematic's devices."""
    try:
        state = editor.snapshot(top, project, allow_damaged=True)
        state.tolerates_shorts = True
        return state
    except (ValueError, RuntimeError) as exc:
        if not project or project.get("pdk", editor.PROCESS.name) != editor.current(top).name:
            raise
        items, reason, box, name = _missing(top, project)
        reason = reason or str(exc)
    state = Physical(top, items, editor.current(top))
    state.tolerates_shorts = True
    state.allowed_labels = frozenset(schematic.nets(project))
    try:
        state.bodies = editor.device_edit.Bodies(top, project, state.process)
    except (ValueError, KeyError, AttributeError):
        pass  # Two devices with one identity. Neither can be told apart from a new one.
    state.capture_placements(top, schematic.instance_name)
    state.device_fault = Violation("INVALID", reason, schematic.process.PORT_LAYER, box)
    state.missing_unit = name if box.empty() else ""
    return state


def last_seen(ed):
    """The damage, boxed where a missing device was. The state itself keeps the plain fault to compare."""
    boxes = ed.__dict__.setdefault("unit_boxes", {})
    for inst in ed.top.each_inst():
        name = schematic.instance_name(inst)
        if name:
            boxes[name] = inst.bbox()
    fault, name = getattr(ed.base, "device_fault", None), getattr(ed.base, "missing_unit", "")
    return fault._replace(box=boxes[name]) if fault and name in boxes else fault


def refuse_damage(before, current):
    """A drawing may not damage a device. Damage that was there does not stop it."""
    fault = getattr(current, "device_fault", None)
    if fault is not None and fault != getattr(before, "device_fault", None):
        raise device_guard.BrokenContact("", fault.message, fault=fault)
    return current


def mark_changed(ed):
    """List a device whose form this edit changed. LVS compares it then.

    Erasing old poly under a device that has moved there brings the device back to its own form.
    """
    try:
        fault = device_edit._changes(ed.top, ed.project, ed.base)
        found = set(fault.devices) if fault else set()
        bodies = ed.base.bodies
        marked = {bodies.keys[label] for label in bodies.marked} if bodies else set()
        if not found and not marked:
            return
        now = device_edit.Bodies(ed.top, ed.project, ed.base.process)
        own = device_edit.own_form(ed.top, ed.project, found | marked)
        back = device_edit.alone(ed.top, ed.base.process, now, own)
        device_edit.release(ed.top, ed.project, found - back)
        for key in back:
            if device_edit.changed(own[key]):
                own[key].delete_property(device_edit.CHANGED)
    except (ValueError, KeyError, RuntimeError):
        pass  # A missing or copied device is reported as such.


def accept(guard, final):
    """Take over the layout after a native edit, whatever its state."""
    ed = guard.owner
    if not final and not ed.internal:
        if guard.wires:
            try:
                guard.wires.commit(ed)
            except (ValueError, RuntimeError) as exc:
                pya.Logger.warn(f"Wires stay behind · {exc}")
        try:
            port_pairs.follow(guard)
        except (ValueError, RuntimeError) as exc:
            pya.Logger.warn(f"Port left apart · {exc}")
        mark_changed(ed)
    ed.top.layout().update()
    before, ed.base = ed.base, ed.read()
    ed.base.take_checks(before)
    ed.placement = ed.placements()
    ed.passed = True
    ed.edits += 1
    ed.remember_display()  # The dock shows this extraction, unless the layout still changes.


def _joined(state, fault):
    """Does this located short still hold?"""
    layer = fault.layer
    if layer not in state._neighbors:
        return False
    region = pya.Region(fault.box.enlarged(1))
    return any(len(owners) > 1 and set(fault.nets) <= owners for _, _, owners in state._touches(layer, region))


def _meeting(ed, fault):
    """Where wires drawn for the shorted nets overlap or touch, for a short without a place."""
    layout = ed.top.layout()
    for layer in ed.base.tech.routing:
        index = layout.find_layer(*ed.base.tech.layers[layer])
        metal = {}
        for shape in ed.top.shapes(index).each() if index is not None else ():
            net = editor.tag(shape, editor.NET)
            if net in fault.nets and (shape.is_box() or shape.is_path() or shape.is_polygon()):
                metal.setdefault(net, pya.Region()).insert(shape.polygon)
        regions = list(metal.values())
        for i, one in enumerate(regions):
            for other in regions[i + 1:]:
                hits = one.sized(1) & other
                if not hits.is_empty():
                    return fault._replace(layer=layer, box=next(hits.merged().each()).bbox())
    return fault


def located(ed, issues):
    """Put the marker of a short where the nets meet, not around all their terminals."""
    state, prior, old = ed.base, ed.surveyed, ed.drawn
    ed.drawn = meetings.drawn(ed.top, state.tech)
    shorts = [i for i, v in enumerate(issues) if v.rule == "SHORT"]
    if not shorts:
        ed.sites, ed.meetings, ed.loose_nets = {}, {}, {}
        ed.surveyed = state
        return issues
    found = list(issues)
    if prior is not None and prior is not state and prior.tech == state.tech and prior.dbu == state.dbu:
        state._localize_shorts(prior, found, state._beyond(set(prior.given)))
    sites = {}
    for i in shorts:
        nets, known = issues[i].nets, ed.sites.get(issues[i].nets)
        if known is not None and _joined(state, known):
            found[i] = known
        elif found[i].box == issues[i].box:
            found[i] = _meeting(ed, found[i])
        if found[i].box != issues[i].box:
            sites[nets] = found[i]
    ed.sites, ed.surveyed, ed.meetings = sites, state, {}
    edit = None
    for key, i in state._short_indices(issues).items():
        try:
            if edit is None and old is not None:
                edit = meetings.Edit(ed.top, state.tech, old)
            places = meetings.find(ed.top, state, key, issues[i].nets, lambda s: editor.tag(s, editor.NET),
                                   prior, ed.loose_nets, edit)
        except (ValueError, RuntimeError) as exc:
            pya.Logger.warn(f"Short not located · {exc}")
            continue
        if places:
            found[i] = found[i]._replace(layer=places[0][0], box=places[0][1])
            ed.meetings[found[i]] = places
    return found


def troubles(ed):
    """What a finished layout may not contain. The lines of the ratsnest show what is not connected.

    A short counts once for each place where the nets meet.
    """
    issues = [v._replace(layer=layer, box=box) for v in ed.issues
              for layer, box in ed.meetings.get(v, ((v.layer, v.box),))]
    return [v for v in issues if v.rule != "OPEN" and v.rule not in ed.base.process.completion_rules]


def unfinished(ed, prior, faults):
    """The violations of something that a paste put down on its own, as if one had begun to draw it.

    ``prior`` is the state before the edit. What a removal or a contact with older shapes broke is a mistake.
    """
    waiting = [v for v in faults if not v.blocking and ed.base._awaits(v, None, True)]
    if not waiting or prior is None or any(not (region - ed.base.layers[k]).is_empty()
                                           for k, region in prior.layers.items()):
        return []
    return [v for v in waiting if all(next(prior._raw[k].each_touching(v.box), None) is None for k in prior.layers)]


def summary(ed):
    """The nets that an edit left open, or an empty text. Violations wait for the verification."""
    nets = ", ".join(dict.fromkeys(n for v in ed.issues if v.rule == "OPEN" for n in v.nets))
    return pick(f"未配線 {nets}", f"Not connected: {nets}") if nets else ""
