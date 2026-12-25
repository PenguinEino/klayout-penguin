# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only selection targets. Electrical labels still participate in DRC."""
from . import air_lines, manual, schematic as sch
from .tech import pya


def terminals(ed):
    # editor.anchors appends arbitrary user text and tagged wires *after*
    # schematic.anchors. Even "label.X" can be a legal terminal ID.
    pins = sch.terminal_map(ed.project)
    return pins, ed.base.anchors[:sch.count_terminals(pins, ed.base.anchors)]


def port(ed, path, names):
    """Require a bound occurrence and its actual label, including the layer."""
    if not all(names):
        return None
    scope, cell = ed.project, ed.top
    for name in names:
        block = next((b for b in scope.get("blocks", []) if b["name"] == name), None)
        if not block:
            return None
        cell = sch._instances(cell, scope)[sch._uid(name, "block")].cell
        scope = block["project"]
    shape = path.shape
    uid = shape.property(sch._ID)
    # _ports validates the reviewed landing (including layer and position)
    # for imported labels, and the pad/label pair for generated ports.
    label = sch._ports(cell, scope).get(uid) if uid else None
    if label is not None and path.layer == label.layer and shape == label:
        net = next((p["net"] for p in scope["ports"] if sch._uid(p["name"], "port") == uid), label.text_string)
        return "/".join(names + ["port." + net])  # The label may differ in case.
    return None


def assigned(ed, anchor, pins):
    if anchor.label == "wire" or anchor in pins:
        return True
    # Older versions marked the labels that they bound. A raw electrical
    # label is evidence for short detection but not a schematic link.
    index = ed.top.layout().find_layer(*ed.base.tech.labels[anchor.layer])
    if index is None:
        return False
    return any(manual.is_manual(s) and s.text_string == anchor.net
               and s.text.trans.disp.to_p() == anchor.point
               for s in ed.top.shapes(index).each(pya.Shapes.STexts))


class LinkedNet:
    """Project a net onto independently identified physical components."""
    def __init__(self, ed, name):
        self.state = ed.base
        _, pins = terminals(ed)
        pins = set(pins)
        self.groups = {}
        self.regions = {}
        self.anchors = []
        for key, group in self.state._groups.get(name, {}).items():
            if self.state._owners[key] != {name}:
                continue
            linked = [a for a in group if assigned(ed, a, pins)]
            if linked:
                self.groups[key] = linked
                self.anchors.extend(linked)

    def flights(self, name):
        return [(name, link[1], link[2], air_lines.shape(link, self.state.grid))
                for link in air_lines.lines(self.state, self.groups)]

    def region(self, name, layer):
        if layer in self.regions:
            return self.regions[layer]
        result = pya.Region()
        for key in self.groups:
            net = self.state._circuit.net_by_cluster_id(key)
            result += self.state._ext.shapes_of_net(net, self.state._conductors[layer], True)
        self.regions[layer] = result
        return result

    def contains(self, layer, point):
        return self.state._cluster(layer, point) in self.groups
