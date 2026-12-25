# SPDX-License-Identifier: GPL-3.0-or-later
"""A private copy of one placed device, as "Make editable copy" of an older version left it."""
from penguin import device_copy, schematic as sch


def make(ed, uid):
    ed.sync_project()
    ed.refresh()
    inst = sch._instances(ed.top, ed.project)[uid]
    source, layout = inst.cell, ed.top.layout()
    name = layout.unique_cell_name(source.name + "_edit")
    with ed.change("make editable copy"):
        local = layout.create_cell(name)
        local.copy_shapes(source)
        local.copy_instances(source)
        local.flatten(False)
        inst.cell_index = local.cell_index()
        inst.set_property(device_copy.ORIGIN, device_copy._origin(inst))
    return name
