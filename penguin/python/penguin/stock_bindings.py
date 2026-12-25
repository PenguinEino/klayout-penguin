# SPDX-License-Identifier: GPL-3.0-or-later
"""Reject clipboard bindings that cannot be placed in this schematic definition."""
from . import editor, schematic
from .tech import Violation, pya


def assess(ed, layers, property_ids):
    return conflict(ed, layers, property_ids), False


def conflict(ed, layers, property_ids):
    if not ed.project or len(layers) != len(property_ids):
        return None
    incoming = set()
    for index, pid in zip(layers, property_ids):
        uid = pya.Layout.properties_hash(pid).get(schematic._ID)
        if isinstance(uid, str) and uid.startswith(schematic._PREFIX):
            incoming.add((index, uid))
    if not incoming:
        return None
    top = ed.top
    # Validate the destination now, including changes since the last dock
    # refresh. Neither a matching master nor the source project proves a clash.
    schematic.anchors(top, ed.project)
    instances = schematic._instances(top, ed.project)
    ports = schematic._ports(top, ed.project)
    layer = schematic.process.PORT_LAYER
    pin = top.layout().find_layer(*editor.LABELS[layer])
    metal = top.layout().find_layer(*editor.LAYERS[layer])
    for uid, inst in instances.items():
        if (-1, uid) in incoming:
            name = schematic.instance_name(inst)
            return Violation("INVALID", f"{name} already bound in {top.name} · duplicate ID {uid}",
                             layer, inst.bbox())
    # Match _instances even for imports from a different design. A missing
    # active instance is not a foreign ID. There is no target to highlight.
    active = schematic._active_instance_ids(ed.project)
    for index, uid in sorted(incoming):
        if index == -1 and uid not in active:
            return Violation("INVALID", f"{uid} is not in the schematic for {top.name}", "", pya.Box())
    # A reviewed static landing can have a label but no pad ID.
    for index in (pin, metal):
        if index is not None:
            for shape in top.shapes(index).each():
                uid = shape.property(schematic._ID)
                if uid in ports and (index, uid) in incoming:
                    net = ports[uid].text_string
                    return Violation("INVALID", f"Port {net} already bound in {top.name} · duplicate ID {uid}",
                                     layer, shape.bbox(), (net,))
