# SPDX-License-Identifier: GPL-3.0-or-later
"""Native placement trials. Never keep the editor's temporary DB handles."""
from . import editor, schematic, stock_delete, stock_draw
from .tech import Violation, pya


def _target(state, layer, point):
    owners = state.probe(layer, point)
    return "/".join(sorted(owners)) or ("unassigned" if state.has_conductor(layer, point) else "open")


def text(ed, layer, index, shape):
    label = shape.text
    point = label.trans.disp.to_p()
    summary = [f"Text {label.string} · origin {label.trans.to_s()} dbu"]
    marks = [pya.Box(point, point).enlarged(ed.base.grid * 4)]

    def insert(top, before):
        summary.append(f"{layer} → {_target(before, layer, point)}")
        cluster = before._cluster(layer, point)
        if cluster is not None and any(k == layer and name == label.string
                                       and before._cluster(k, pya.Point(x, y)) == cluster
                                       for k, x, y, name in before.process.texts):
            summary.append("existing label")
        marks.extend(poly.dup() for poly in before.layers[layer].each() if poly.inside(point))
        return stock_draw._insert(ed, top, [(layer, index, shape)], {})

    return _trial(ed, insert, summary, marks)


def pins(ed, master):
    """Named terminals of a placed cell, in its own coordinates."""
    result = [(a.label, a.layer, a.point) for a in editor._hierarchy_anchors(master, None, {})
              if a.layer and a.label != "wire"]
    if master.is_pcell_variant():
        result.extend((name, schematic.process.PORT_LAYER, point)
                      for name, point in schematic.process.pcell_landings(master).items())
    elif ed.project:
        for _, device, _ in schematic._devices(ed.project):
            if master.name == schematic.process.wrapper_name(device):
                result.extend((name, schematic.process.PORT_LAYER, p)
                              for name, p in schematic.process.points(device, ed.dbu).items())
                break
    return result


def instance(ed, array):
    cell = ed.top.layout().cell(array.cell_index)
    kind = "PCell" if cell.is_pcell_variant() else "Instance"
    origin = array.cplx_trans.disp.to_p()
    summary = [f"{kind} {cell.name} · origin {array.cplx_trans.to_s()} dbu"]
    marks = [pya.Box(origin, origin).enlarged(ed.base.grid * 4)]
    if array.is_regular_array():
        summary.append(f"{array.na}×{array.nb}")
    if ed.project:
        summary.append("unbound · Xschem → Update → Place")
    if ed.top.cell_index() in [cell.cell_index(), *cell.called_cells()]:
        return [Violation("INVALID", "Recursive hierarchy", "", marks[0])], summary, marks

    terminals = []

    def insert(top, before):
        master = top.layout().cell(array.cell_index)
        named = pins(ed, master)
        areas, targets = {}, set()
        for layer, pair in before.tech.layers.items():
            index = top.layout().find_layer(*pair)
            if index is None:
                continue
            local = pya.Region(master.begin_shapes_rec(index))
            if local.is_empty():
                continue
            area = areas[layer] = pya.Region()
            for trans in array.each_cplx_trans():
                area.insert(local.transformed(trans))
            if layer in before._neighbors:
                for k, poly, owners in before._touches(layer, area):
                    targets.add(k + " → " + ("/".join(sorted(owners)) or "unassigned"))
                    if len(marks) < 32:
                        marks.append(poly.dup())
                if layer in before.tech.routing:
                    for poly in area.each():
                        if len(marks) >= 48:
                            break
                        marks.append(poly.dup())
        summary.extend(sorted(targets) or ["no contact"])
        if named:
            for trans in array.each_cplx_trans():
                for name, layer, point in named:
                    p = trans * point
                    marks.append(pya.Box(p, p).enlarged(before.grid * 4))
                    terminals.append((name, layer, p))
                    if len(terminals) == 16:
                        break
                if len(terminals) == 16:
                    break
        top.insert(array)
        return areas

    def connected(current):
        # The pin may connect at a pad edge far from its reference point.
        for name, layer, point in terminals:
            summary.append(f"{name} → {_target(current, layer, point)}")

    return _trial(ed, insert, summary, marks, connected)


def _trial(ed, insert, summary, marks, connected=lambda current: None):
    fault, parent = stock_delete.assess_shapes(ed, insert, placement=connected)
    if parent:
        summary.append("parent")
    return [fault] if fault else [], summary, marks
