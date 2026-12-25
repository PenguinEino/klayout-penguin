# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit correspondence for complete, flat layouts of fixed device masters."""
import hashlib
import re

from . import device_copy, schematic as sch, static_ports
from .tech import pya


FIXED = 126
_PREFIX = "penguin:fixed:"


def marked(inst):
    return str(inst.property(FIXED)).startswith(_PREFIX)


def assign(inst, uid):
    inst.set_property(sch._ID, uid)
    inst.set_property(FIXED, _PREFIX + uid)


def _key(inst):
    # List order and native instance handles can change after undo.
    return inst.cell.name, str(inst.cplx_trans)


def _leaf(inst):
    cell = inst.cell
    if (inst.is_regular_array() or not cell.is_leaf() or cell.is_library_cell() or
            cell.is_pcell_variant() or inst.cplx_trans.mag != 1 or inst.cplx_trans.angle % 90):
        raise ValueError(f"{cell.name}: select single, unscaled, orthogonal static leaves only")


def validate_project(project):
    masters = project["fixed_masters"]
    if (project.get("blocks") or not isinstance(masters, dict) or not masters or
            set(masters) != {uid for uid, _, _ in sch._devices(project)} or
            not all(isinstance(name, str) and name for name in masters.values())):
        raise ValueError("Incomplete or invalid fixed master correspondence")
    terminals = project.get("fixed_terminals", {})
    if (not isinstance(terminals, dict) or terminals.keys() - masters.keys()
            or any(type(reverse) is not bool for reverse in terminals.values())):
        raise ValueError("Invalid extracted terminal assignment")
    reviewed = project.get("fixed_metal", {})
    if (not isinstance(reviewed, dict) or reviewed.keys() - masters.keys() or
            any(not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v) for v in reviewed.values())):
        raise ValueError("Invalid fixed terminal metal approval")


def _layout(top, project):
    if top.name != project["cell"] or list(top.each_parent_cell()):
        raise ValueError(f"Attach the matching top cell {project['cell']}")
    if project.get("blocks") or not project["devices"]:
        raise ValueError("Choose a flat schematic with devices and no child blocks")
    if not getattr(sch.process, "check_device_contacts", None):
        raise ValueError("This technology cannot verify device contacts")
    for layer in sorted(sch.TECH.movable):
        index = top.layout().find_layer(*sch.TECH.layers[layer])
        if index is not None and not top.shapes(index).is_empty():
            raise ValueError(f"Loose {layer} at top level. Device geometry must be inside static leaves.")


def _metal_digest(cell, device):
    """Return None for exact geometry, or the verified local terminal metal digest."""
    expected, actual = device_copy.model_and_metal(cell, device)
    layer = sch.process.PORT_LAYER
    reference = expected[layer]
    if (reference ^ actual).is_empty():
        return None

    # Check the master in isolation. A parent route cannot repair a severed
    # local landing, and two pads on the same logical net remain distinct.
    metal = actual.merged()
    if metal.count() != reference.count() or actual.merged(True, 1).count() != reference.count():
        raise ValueError(f"{cell.name}: split, bridged or extra {layer} island")
    points = sch.process.points(device, cell.layout().dbu)
    adjacent = {b if a == layer else a for a, b in sch.TECH.connections if layer in (a, b)}
    for poly in reference.each():
        original = pya.Region(poly)
        match = metal.overlapping(original)
        if match.count() != 1 or reference.overlapping(match).count() != 1:
            raise ValueError(f"{cell.name}: ambiguous {layer} island correspondence at {poly.bbox()}")
        for pin, point in points.items():
            if poly.inside(point) and not (pya.Region(pya.Box(point, point).enlarged(1)) - match).is_empty():
                raise ValueError(f"{device['name']}.{pin}: missing {layer} landing")
        # Preserve all cuts, including redundant ones a single contact-path
        # test would miss. The technology supplies both sides of the stack.
        for name in adjacent:
            if name in expected and not (expected[name].overlapping(original) - match).is_empty():
                raise ValueError(f"{cell.name}: {layer} no longer covers every {name} cut on its original island")

    # Directed edges include hole contours. Sorting ignores shape order,
    # decomposition, and the transform of a particular placement.
    edges = sorted((e.p1.x, e.p1.y, e.p2.x, e.p2.y) for poly in metal.each() for e in poly.each_edge())
    return hashlib.sha256(repr(edges).encode("ascii")).hexdigest()


def _modified(project, instances, reverse=()):
    from .device_guard import Geometry

    checked, modified, extracted = {}, {}, {}
    for uid, device, _ in sch._devices(project):
        cell = instances[uid].cell
        key = cell.cell_index(), sch.process.wrapper_name(device), uid in reverse
        if key not in checked:
            try:
                checked[key] = _metal_digest(cell, device), None
            except device_copy.ModelMismatch as mismatch:
                if not hasattr(sch.process, "extract_static"):
                    raise
                geometry = Geometry(cell, device["name"])
                try:
                    points = sch.process.extract_static(device, geometry, uid in reverse)
                except ValueError as exc:
                    raise ValueError(f"{mismatch} Static extraction failed: {exc}") from exc
                edges = sorted((name, str(edge)) for name in sch.TECH.layers
                               for polygon in geometry.layer(name).each() for edge in polygon.each_edge())
                payload = cell.layout().dbu, edges, sorted((pin, str(pt)) for pin, pt in points.items())
                checked[key] = hashlib.sha256(repr(payload).encode()).hexdigest(), points
        digest, points = checked[key]
        if digest is not None:
            modified[uid] = digest
        if points:
            extracted[uid] = points
    return modified, extracted


def check(top, project, instances):
    """Revalidate the physical master even on reopen and native transactions."""
    validate_project(project)
    _layout(top, project)
    if len(instances) != sum(1 for _ in top.each_inst()):
        raise ValueError("Fixed device correspondence must cover every top-level instance")
    seen = set()
    for uid, device, label in sch._devices(project):
        inst = instances.get(uid)
        if (inst is None or inst.property(FIXED) != _PREFIX + uid or
                inst.cell.name != project["fixed_masters"][uid]):
            raise ValueError(f"{label}: missing or changed fixed master binding")
        _leaf(inst)
        if _key(inst) in seen:
            raise ValueError(f"{label}: ambiguous coincident instances of {inst.cell.name}")
        seen.add(_key(inst))
    terminals = project.get("fixed_terminals", {})
    modified, extracted = _modified(project, instances, {uid for uid in terminals if terminals[uid]})
    if modified != project.get("fixed_metal", {}) or extracted.keys() != terminals.keys():
        raise ValueError("Fixed terminal metal changed. Restore the reviewed master or bind a new untagged layout.")
    return extracted


def terminal_labels(cell, terminals, pins):
    """Resolve only formal names on their verified, leaf-local metal island."""
    from . import manual

    labels = cell.layout().find_layer(*sch._PIN)
    if labels is None:
        return {}
    metal = None
    result = {}
    for shape in cell.shapes(labels).each(pya.Shapes.STexts):
        name = shape.text_string
        if name not in pins:
            continue
        # An explicit ownership or port marker is not a formal terminal.
        if (shape.property(sch._ID) is not None or
                str(shape.property(manual.MANUAL)).startswith(manual.PREFIX) or
                shape.property(static_ports.LANDING) is not None):
            raise ValueError(f"{cell.name}: conflicting binding on terminal label {name}")
        if metal is None:
            metal = pya.Region(cell.shapes(cell.layout().find_layer(*sch._M1))).merged()
        point = shape.text.trans.disp.to_p()
        for poly in metal.each():
            if poly.inside(point) and any(pin.split("[", 1)[0] == name and poly.inside(pt)
                                          for pin, pt in terminals.items()):
                result[name, point] = pins[name]
                break
    return result


def carry_forward(current, updated, accepted, renamed):
    """Only changes requiring no new or replaced layout geometry are proven."""
    for change in accepted:
        if change.kind not in ("rename", "pin"):
            raise ValueError(f"{change.name}: {change.kind} cannot be applied to a fixed layout. "
                             "Keep these masters or generate a separate layout.")
    masters, modified = {}, {}
    for uid, device, _ in sch._devices(current):
        name = device["name"]
        target = renamed.get((current["cell"], name), name)
        new_id = sch._uid(target, uid.rsplit(":", 1)[1])
        masters[new_id] = current["fixed_masters"][uid]
        if uid in current.get("fixed_terminals", {}):
            updated.setdefault("fixed_terminals", {})[new_id] = current["fixed_terminals"][uid]
        if uid in current.get("fixed_metal", {}):
            modified[new_id] = current["fixed_metal"][uid]
    updated["fixed_masters"] = masters
    if modified:
        updated["fixed_metal"] = modified
    static_ports.carry_forward(current, updated)
    validate_project(updated)


def ports(top, project):
    return static_ports.ports(top, project)
