# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw checked metal on a given net, without the mouse.

The dock had tools of its own for this until #193. Tests of the canvas use real
clicks instead. This is for the metal that a test needs around its subject.
"""
from penguin import editor, manual, occurrences, schematic, taps
from penguin.tech import pya

R = pya.Region


def path(points, width):
    return R(pya.Path(points, width).polygon())


def check(ed, net, additions, drc=True):
    """The faults of new metal, in the cell and in all its placements."""
    faults = ed.base.check(net, additions, drc=drc)
    faults.extend(occurrences.check(ed, additions, drc, net))
    return faults


def add(ed, net, additions):
    """Commit new metal by layer, or raise ValueError and leave the layout alone."""
    ed.fresh()
    ed.refresh()
    faults = check(ed, net, additions, ed.stops_drawing)
    if faults:
        raise ValueError(faults[0].message)
    with ed.change("draw " + net):
        editor.put(ed.top, net, additions)
        current = ed.read(before=ed.base)
        ed.guard.check_faults(current.new_issues(ed.base, ed.stops_drawing, all_blocking=True))


def wire(ed, net, layer, points, width):
    add(ed, net, {layer: path(points, width)})


def box(ed, net, layer, a, b):
    add(ed, net, {layer: R(pya.Box(a, b))})


def via(ed, net, layer, point):
    add(ed, net, ed.base.via(point, layer))


def contact(ed, net, point):
    add(ed, net, ed.base.contact(point))


def bind(ed, layer, point, name):
    """Name metal with the marked label of older versions, in place of the one at this point."""
    with ed.change("name " + name):
        labels = ed.top.shapes(ed.top.layout().layer(*ed.tech.labels[layer]))
        for old in [s for s in labels.each() if manual.is_manual(s) and s.text.trans.disp.to_p() == point]:
            old.delete()
        label = labels.insert(pya.Text(name, pya.Trans(point.x, point.y)))
        label.set_property(manual.MANUAL, manual.PREFIX + name)


def tap(ed, kind, net, center):
    """A bulk tie as older versions placed it."""
    process = schematic.process
    lib = pya.Library.library_by_name(ed.tech.name, ed.tech.name) or pya.Library.library_by_name(ed.tech.name)
    width = process.TAPS[kind].width
    layout = ed.top.layout()
    with ed.change("tap " + kind):
        index = layout.add_pcell_variant(lib, lib.layout().pcell_id(kind),
                                         dict(x=width, y=width, x0="c", y0="c", hole=False))
        inst = ed.top.insert(pya.CellInstArray(index, pya.Trans(center.x, center.y)))
        inst.set_property(taps.PROPERTY, taps._encoded(kind, net))
    return inst
