# SPDX-License-Identifier: GPL-3.0-or-later
"""Require device-local contact paths and preserve each placed terminal's role."""
from . import device_edit, schematic
from .tech import Violation, pya


class BrokenContact(ValueError):
    def __init__(self, label, reason, *, fault=None):
        self.label = label
        self.fault = fault
        super().__init__(fault.message if fault else f"{label}: {reason}")


class Geometry:
    def __init__(self, cell, label):
        self.cell = cell
        self.label = label
        self.dbu = cell.layout().dbu
        self.reviewed_points = None
        self.layers = {}
        self.islands = []

    def fail(self, terminal, reason):
        raise BrokenContact(f"{self.label}.{terminal}", reason)

    def layer(self, name):
        if name not in self.layers:
            index = self.cell.layout().find_layer(*schematic.TECH.layers[name])
            self.layers[name] = (pya.Region() if index is None else
                                 pya.Region(self.cell.begin_shapes_rec(index)).merged())
        return self.layers[name]

    @staticmethod
    def island(region, point):
        for polygon in region.each_merged():
            if polygon.inside(point):
                return pya.Region(polygon)
        return pya.Region()

    def exclusive(self, terminal, layer, region):
        """These islands must have distinct physical area at every occurrence."""
        for polygon in region.each_merged():
            self.islands.append((terminal, layer, None, polygon.dup()))

    def require(self, terminal, point, metal, cut, bottom, *, landing=None, subtract=None, role=None):
        """Find a surviving cut on the terminal's own two conductor islands.

        A shape on an unrelated pad or in the parent cell cannot stand in for
        a missing device contact. A redundant array only needs one live path.
        """
        pad = self.island(self.layer(metal), point)
        base = self.layer(bottom)
        if subtract:
            base = base - self.layer(subtract)
        conductor = self.island(base, point if landing is None else landing)
        if (pad & self.layer(cut) & conductor).is_empty():
            self.fail(terminal, f"{metal} lost its {cut} contact to {bottom}")
        if role:
            self.islands.append((terminal, bottom, role, next(conductor.each()).dup()))
        return conductor


def validate(top, project, state=None):
    """Check each master once, then its islands at every occurrence, including siblings."""
    check = getattr(schematic.process, "check_device_contacts", None)
    if not check:
        return
    cells, wrappers = {}, {}

    def visit(cell, spec, prefix):
        if cell.cell_index() in cells:
            return cells[cell.cell_index()]
        islands = []
        bound = schematic._instances(cell, spec)
        for uid, device, label in schematic._devices(spec):
            inst = bound.get(uid)
            if inst is None:
                raise ValueError(f"{prefix + label}: missing from the layout. Undo its deletion")
            if device_edit.changed(inst):
                continue  # LVS judges a device that the user changed.
            wrapper = inst.cell
            reverse = spec.get("fixed_terminals", {}).get(uid)
            key = wrapper.cell_index(), reverse
            if key not in wrappers:
                geometry = Geometry(wrapper, prefix + label)
                if reverse is not None:
                    geometry.reviewed_points = schematic.process.extract_static(device, geometry, reverse)
                check(device, geometry)
                wrappers[key] = geometry.islands
            for terminal, layer, role, polygon in wrappers[key]:
                islands.append((label + "." + terminal, layer, role, polygon.transformed(inst.cplx_trans)))
        for block in spec.get("blocks", []):
            inst = bound.get(schematic._uid(block["name"], "block"))
            if inst is None:
                raise ValueError(f"{prefix + block['name']}: missing from the layout. Undo its deletion")
            path = block["name"] + "/"
            for label, layer, role, polygon in visit(inst.cell, block["project"], prefix + path):
                islands.append((path + label, layer, role, polygon.transformed(inst.cplx_trans)))
        cells[cell.cell_index()] = islands
        return islands

    shared, exclusive = [], {}
    for item in visit(top, project, ""):
        label, layer, role, polygon = item
        if role is None:
            exclusive.setdefault(layer, []).append((label, polygon))
        else:
            shared.append(item)
    for layer, parts in exclusive.items():
        _validate_exclusive(state, layer, parts)
    _validate_roles(top, state, shared)


def _validate_exclusive(state, layer, parts):
    # Preserve multiplicity until the scan for coverage >= 2. Touching
    # edges have zero shared area. Look up the owners only on failure.
    coverage = pya.Region()
    for _, polygon in parts:
        coverage.insert(polygon)
    overlap = coverage.merged(2)
    if overlap.is_empty():
        return
    # Isolate one conflict even if a batch move collapsed many pairs.
    overlap = pya.Region(next(overlap.each()))
    bounds = overlap.bbox()
    first = None
    for label, polygon in parts:
        if not bounds.overlaps(polygon.bbox()):
            continue
        common = overlap & pya.Region(polygon)
        if common.is_empty():
            continue
        if first is None:
            first, overlap = label, common
            continue
        message = f"Device overlap: {first} and {label}. Separate the devices"
        if state is None:
            raise BrokenContact(label, f"Device overlap with {first}. Separate the devices")
        # The overlap can short other terminals even when the gate net
        # is the same. Retain that diagnostic for the affected devices.
        devices = {name.rpartition(".")[0] for name in (first, label)}
        nets = {state.pin(name).net for name in (first, label)}
        rule = "INVALID"
        for pin in state.anchors:
            if pin.label.rpartition(".")[0] in devices:
                owners = state.probe(pin.layer, pin.point)
                if len(owners) > 1:
                    rule, nets = "SHORT", owners
                    message = "Short: " + ", ".join(sorted(nets)) + " · " + message
                    break
        fault = Violation(rule, message, layer, common.bbox(), tuple(sorted(nets)))
        raise BrokenContact(label, message, fault=fault)


def _validate_roles(top, state, islands):
    if not islands:
        return
    # A dirty view has no trustworthy extraction yet. Read only the process
    # masks that define terminal roles, using the same rules as extraction.
    roles = state._conductors if state is not None else schematic.process.device_roles(Geometry(top, "").layer)
    required = {}
    for _, _, role, polygon in islands:
        if role not in required:
            required[role] = pya.Region()
        required[role].insert(polygon)
    # Allow adjoining material of the same role. A net probe alone can hit
    # adjacent contact metal even when the entire bottom conductor is gone.
    for role, region in required.items():
        missing = region - roles[role]
        if missing.is_empty():
            continue
        for label, layer, name, polygon in islands:
            if name != role:
                continue
            lost = pya.Region(polygon) & missing
            if lost.is_empty():
                continue
            reason = schematic.process.role_guidance(role)
            if state is None:
                raise BrokenContact(label, reason)
            pin = state.pin(label)
            owners = state.probe(pin.layer, pin.point)
            message = f"{label}: {reason}"
            if len(owners) > 1:
                nets = tuple(sorted(owners))
                message = "Short: " + ", ".join(nets) + " · " + message
                fault = Violation("SHORT", message, layer, lost.bbox(), nets)
            else:
                fault = Violation("INVALID", message, layer, lost.bbox(), (pin.net,))
            raise BrokenContact(label, reason, fault=fault)
