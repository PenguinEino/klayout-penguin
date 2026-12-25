# SPDX-License-Identifier: GPL-3.0-or-later
"""Via definitions that let the stock Path change the layer.

A PDK can lack a KLayout ViaType. The process adapter already knows each
landing, so offer it as a PCell from a separate library. The PDK itself stays
as it is, and a PDK that brings its own via for the same metals has priority.
"""
import re
from types import SimpleNamespace

from .physical import Rule
from .tech import _adapters, pya

_libraries = {}
# Called with (technology, name). Returns the cuts per side for the next via.
# KLayout opens a menu for two choices, so the dock keeps the selection.
side_for = None


def full_name(name, side):
    return name if side == 1 else f"{name} {side}x{side}"


def split(tech, kind):
    """Return ``(landing name, cuts per side)``, or None for a foreign via."""
    if kind in tech.transitions:
        return kind, 1
    match = re.fullmatch(r"(.+) (\d+)x\2", kind)
    if match and match[1] in tech.transitions:
        return match[1], int(match[2])
    return None


def array(process, name, side):
    """The array of the dock's Route with this many cuts per side."""
    lower = process.tech.transitions[name][0]
    widest = process._u(1000)  # The process limits this to its widest wire.
    return next((v for v in process.route_vias(lower, widest) if (v.landing, v.side) == (name, side)), None)


def _process(tech, dbu):
    """Only what route_vias needs. There is no layout to extract yet."""
    rules = {k: Rule(round(w / dbu), round(s / dbu)) for k, (w, s) in tech.widths_spaces.items()}
    return tech.rules_type(SimpleNamespace(tech=tech, dbu=dbu, grid=tech.grid(dbu), rules=rules, layers={}))


class _Landing(pya.PCellDeclaration):
    """The cuts with the landing that the dock and the checks use.

    KLayout offers the size of both wire ends. The wires bring that metal
    themselves, so the via has no such parameters. Each change of one would
    be a further undo step.
    """

    def __init__(self, tech, name):
        super().__init__()
        self.tech, self.name = tech, name

    def get_parameters(self):
        via = pya.PCellParameterDeclaration("via", pya.PCellParameterDeclaration.TypeString, "Via", self.name)
        via.hidden = True
        return [via]

    def display_text(self, parameters):
        return parameters[0] if parameters else self.name

    def via_types(self):
        lower, cut, upper = self.tech.transitions[self.name]
        side = side_for(self.tech, self.name) if side_for else 1
        via = pya.ViaType(full_name(self.name, side), f"{lower} – {upper} ({cut} {side}×{side})")
        via.bottom, via.cut, via.top = (pya.LayerInfo(*self.tech.layers[k]) for k in (lower, cut, upper))
        via.bottom_grid = via.top_grid = self.tech.grid_um
        return [via]

    def produce(self, layout, layers, parameters, cell):
        found = split(self.tech, parameters[0])
        single = {k: pya.Region(pya.DBox(-half, -half, half, half).to_itype(layout.dbu))
                  for k, half in self.tech.landings[self.name]}
        choice = array(_process(self.tech, layout.dbu), *found) if found and found[1] > 1 else None
        if found is None or found[0] != self.name or found[1] > 1 and choice is None:
            raise ValueError(f"Unknown via {parameters[0]}")
        for layer, region in (choice.geometry(single) if choice else single).items():
            cell.shapes(layout.layer(*self.tech.layers[layer])).insert(region)


def _provided(tech):
    """Pairs of metals for which another library already has a via."""
    pairs = set()
    for ident in pya.Library.library_ids():
        library = pya.Library.library_by_id(ident)
        names = library.technologies()
        if names and tech.name not in names:
            continue
        for name in library.layout().pcell_names():
            for via in library.layout().pcell_declaration(name).via_types():
                pairs.add(tuple((v.layer, v.datatype) for v in (via.bottom, via.top)))
    return pairs


def ensure(tech):
    """Register the vias of one process once, before the first native edit."""
    if tech.name in _libraries:
        return
    provided = _provided(tech)
    library = pya.Library()
    library.description = f"Vias for {tech.name}"
    library.technology = tech.name
    for name, (lower, _, upper) in tech.transitions.items():
        if (tech.layers[lower], tech.layers[upper]) not in provided:
            library.layout().register_pcell(name, _Landing(tech, name))
    if library.layout().pcell_names():
        library.register(f"Penguin {tech.name}")
    _libraries[tech.name] = library


def install():
    from .tr1um import TR1UM
    for tech in (TR1UM, *_adapters.values()):
        ensure(tech)
