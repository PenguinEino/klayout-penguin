# SPDX-License-Identifier: GPL-3.0-or-later
"""Metal that no net reaches yet. Physical.loose decides, nothing guesses an owner."""
from . import device_edit
from .tech import Violation, pya
from .wording import say

RULE = "UNCONNECTED"
PARENT = "PARENT"  # Joined to a net only by metal of a parent cell
_LISTED = 50  # A bare imported layout can hold thousands. Each needs a scan of the device masks.


def note(layers):
    return f"Unconnected {'/'.join(layers)} · takes the net it is joined to later"


def candidate(physical, layer, region):
    """Can this new metal without a net stay unconnected?

    It must not lie on a device, nor join metal whose connection is unknown,
    such as an unlabelled terminal of an imported transistor.
    """
    return (layer in physical.process.terminal_masks and physical.off_devices(layer, region)
            and all(physical.loose(k, p.point_hull(0)) for k, p, _ in physical._touches(layer, region)))


def check(ed, work, layer, region, trial):
    """The dock preview of such a candidate, as (violations, summary)."""
    if not region.strange_polygon_check().is_empty():
        return [Violation("INVALID", "Self-intersecting polygon", layer, region.bbox())], ""
    drc = ed.mode != "Post Edit"
    faults = device_edit.unconfirmed(ed, device_edit.faults(work.bodies, layer, region - work.layers[layer]))
    if drc:
        faults.extend(device_edit.pending(work, layer, work.local_drc({layer: region})))
    if not trial and not any(f.blocking for f in faults):
        from . import occurrences
        faults.extend(occurrences.check(ed, {layer: region}, drc, net="", native=True))
    return faults, f"{layer} · unconnected" + device_edit.note(work, layer, region)


def _state(ed):
    """What the layout holds now. After Undo the dock may still have the previous extraction."""
    from . import editor, move_parent
    if not ed.dirty and move_parent.matches(ed, ed.top):
        return ed.base
    return editor.snapshot(ed.top, ed.project, allow_damaged=True)


def _verified(ed):
    """The layout that a finished result is about. None if nothing can be counted.

    A missing or duplicated device has no binding to extract, but its result
    must still be shown. Without the schematic, wires keep their own nets and
    metal on a device never counts as unconnected.
    """
    from . import editor
    for extract in (lambda: _state(ed), lambda: editor.snapshot(ed.top, None)):
        try:
            return extract()
        except (ValueError, RuntimeError):
            pass
    return None


def _components(physical):
    """Each unconnected component as (layers, box, point on the first layer), and how many were not examined."""
    found, skipped = [], 0
    for net in physical._circuit.each_net() if physical._circuit is not None else ():
        key = net.cluster_id
        if physical._owners.get(key):
            continue
        if len(found) >= _LISTED:
            skipped += 1
            continue
        if not physical.off_device(key):
            continue
        layers, box, point = [], pya.Box(), None
        for layer in physical.tech.routing:
            shapes = physical._ext.shapes_of_net(net, physical._conductors[layer], True)
            if not shapes.is_empty():
                layers.append(layer)
                box += shapes.bbox()
                point = point or next(shapes.each()).point_hull(0)
        if layers:
            found.append((layers, box, point))
    return sorted(found, key=lambda c: (c[1].left, c[1].bottom, c[0][0])), skipped


def find(physical):
    found, skipped = _components(physical)
    return [Violation(RULE, note(layers), layers[0], box) for layers, box, _ in found], skipped


def _placements(ed):
    """The parent as it is now, with every place where it shows this cell. None if it cannot be read."""
    from . import editor, occurrences
    root = ed.parent.top
    try:
        callers = editor.checked_callers(root, ed.top)
        return _state(ed.parent), list(occurrences._paths(root, ed.top.cell_index(), callers,
                                                          root.name, pya.ICplxTrans()))
    except (ValueError, RuntimeError):
        return None  # Only the listing is at stake. An edit still gets the full check and its reason.


def _in_parent(state, paths, layers, box, point):
    """Say where the parent connects this metal. None if it does so nowhere."""
    joined, nets = [], set()
    for path, pose in paths:
        at = pose * point
        if not state.loose(layers[0], at):
            joined.append(path)
            nets.update(state.probe(layers[0], at))
    if not joined:
        return None
    where = ", ".join(joined[:3]) + (" …" if len(joined) > 3 else "")
    text = say(f"親の配線でつながっています · {where}", f"Connected by the parent · {where}")
    if nets:
        text += say(" · ネット ", " · net ") + ", ".join(sorted(nets))
    rest = len(paths) - len(joined)
    if rest:
        text += say(f" · ほかの {rest} か所では未接続", f" · unconnected in {rest} other placement{'s' * (rest > 1)}")
    return Violation(PARENT, text, layers[0], box)


def listing(ed):
    """Rows for the Check list. They never enter a comparison of two reports."""
    found, skipped = _components(ed.base)
    parent = _placements(ed) if found and ed.parent else None
    unread = say(" · 親の接続は調べられません", " · the parent could not be checked") if ed.parent and not parent else ""
    issues = [parent and _in_parent(*parent, *c) or Violation(RULE, note(c[0]) + unread, c[0][0], c[1])
              for c in found]
    if skipped:
        issues.append(Violation(RULE, f"Up to {skipped} more components without a net are not listed", "", pya.Box()))
    return issues


def summary(ed, report):
    """The official LVS ignores metal that touches no device. Say so beside its verdict.

    The caller has just compared the live layout with the verified one, so
    the live layout is counted, not an extraction that the dock kept.
    """
    if report["lvs_match"] is None:
        return ""  # It did not run.
    state = _verified(ed)
    if state is None:
        return say(" · 未接続の金属は数えられません", " · unconnected metal could not be counted")
    issues, skipped = find(state)
    if not issues:
        return ""
    count = f"{len(issues)}{'+' if skipped else ''}"
    return f" · {count} unconnected metal {'shape' if count == '1' else 'shapes'}, not part of the comparison"
