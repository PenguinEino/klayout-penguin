# SPDX-License-Identifier: GPL-3.0-or-later
"""Private, static geometry for a single schematic device occurrence."""
from functools import lru_cache
import re

from . import schematic as sch
from .tech import pya


# GDS and OASIS preserve instance properties. Cell properties alone would
# lose the link to the source model in a GDS round trip.
ORIGIN = 125
_PREFIX = "penguin:copy:"
_SUFFIX = "_edit"
_COPY_NAME = re.compile(r"_edit(?:\$[0-9]+)?$")


def is_copy(inst):
    return str(inst.property(ORIGIN)).startswith(_PREFIX) or bool(_COPY_NAME.search(inst.cell.name))


def bindings(top):
    """Stable instance provenance for the sidecar, independent of cell indices."""
    layout = top.layout()
    for index in [top.cell_index(), *top.called_cells()]:
        cell = layout.cell(index)
        for inst in cell.each_inst():
            origin = inst.property(ORIGIN)
            if isinstance(origin, str) and origin.startswith(_PREFIX):
                yield cell.name, origin


def _origin(inst):
    return f"{_PREFIX}{inst.cell.name}:{inst.property(sch._ID)}"


def _unique_path(cell):
    while True:
        parents = list(cell.each_parent_inst())
        if not parents:
            return
        if len(parents) != 1 or parents[0].child_inst().is_regular_array():
            raise ValueError(f"{cell.name} is shared or arrayed. Editing it would change other occurrences.")
        cell = cell.layout().cell(parents[0].parent_cell_index())


def _region(cell, pair):
    index = cell.layout().find_layer(*pair)
    return pya.Region() if index is None else pya.Region(cell.begin_shapes_rec(index))


@lru_cache(maxsize=64)
def _reference(adapter, library, dbu, parameters):
    # Keep only detached reference polygons. Never cache validation of a
    # working cell: it can change in a native transaction or via undo.
    layout = pya.Layout()
    layout.dbu = dbu
    master = adapter.wrapper(layout, library, dict(parameters))
    return {name: _region(master, pair).merged() for name, pair in sch.TECH.layers.items()}


class ModelMismatch(ValueError):
    pass


def model_and_metal(cell, device):
    """Check model layers and return the PDK reference and actual port metal."""
    # Never use a similarly named cell from the working layout as the
    # reference. A static stream can have plausible pins but a different W/L.
    parameters = tuple((k, device[k]) for k in ("model", "kind", "w", "l", "nf") if k in device)
    expected = _reference(sch.process, sch._library(), cell.layout().dbu, parameters)
    for name, pair in sch.TECH.layers.items():
        if name != sch.process.PORT_LAYER and not (expected[name] ^ _region(cell, pair)).is_empty():
            raise ModelMismatch(f"{device['name']}: {name} differs from the generated model. "
                             "All layers except terminal metal must exactly match.")
    return expected, _region(cell, sch.TECH.layers[sch.process.PORT_LAYER])


def require_match(inst, device, *, changed=False):
    cell = inst.cell
    source = sch.process.wrapper_name(device)
    suffix = _COPY_NAME.search(cell.name)
    if (not suffix or inst.property(ORIGIN) != _origin(inst) or not cell.is_leaf() or
            cell.is_library_cell() or cell.is_pcell_variant()):
        raise ValueError(f"{device['name']}: invalid editable copy or origin property")
    if cell.name[:suffix.start()] != source:
        raise ValueError(f"{device['name']}: changing the model or dimensions would overwrite "
                         "the editable copy. Keep its original parameters or regenerate in a separate layout.")
    _unique_path(cell)
    if not changed:
        model_and_metal(cell, device)


def rebind(inst, target):
    """Keep the original cell and change its ownership only on approved rename."""
    copied = is_copy(inst)
    inst.set_property(sch._ID, target)
    if copied:
        inst.set_property(ORIGIN, _origin(inst))
