# SPDX-License-Identifier: GPL-3.0-or-later
"""INV_X1 and NAND2 from bare PCells of the PDK, as one draws them in a stock KLayout.

One N well around all PMOS, one tap each for the well and the substrate, and
one contact on every gate. Coordinates are in micrometers.
"""
import pya
from penguin import editor, schematic

ROW = 28  # The PMOS above the NMOS.
PLACES = {
    "INV_X1": dict(M2=(0, 0), M7=(0, ROW)),
    "NAND2": dict(M3=(0, 0), M2=(12, 0), M7=(0, ROW), M1=(12, ROW)),
}
PORTS = {
    "INV_X1": dict(A=(-10, 9), Y=(10, 9), VDD=(4, 45), GND=(-2, -10)),
    "NAND2": dict(A=(-10, 9), B=(5, 9), Y=(20, 9), VDD=(4, 45), GND=(-2, -10)),
}
WIRES = {
    "INV_X1": dict(A=[[(-10, 9), (-1.7, 9)]], Y=[[(2, ROW), (2, 0)], [(2, 9), (10, 9)]],
                   VDD=[[(-2, ROW), (-2, 40), (4, 40), (4, 45)]], GND=[[(-2, 0), (-2, -10), (4, -10)]]),
    "NAND2": dict(A=[[(-10, 9), (-1.7, 9)]], B=[[(5, 9), (10.3, 9)]],
                  Y=[[(2, ROW), (2, 19), (14, 19)], [(14, ROW), (14, 0)], [(14, 9), (20, 9)]],
                  VDD=[[(-2, ROW), (-2, 40), (10, 40), (10, ROW)], [(4, 40), (4, 45)]],
                  GND=[[(-2, 0), (-2, -10), (4, -10)]], net1=[[(2, 0), (10, 0)]]),
}


def layer(top, name):
    return top.shapes(top.layout().layer(*editor.LAYERS[name]))


def at(x, y, dbu):
    # DTrans(0, 28) with integers would be a rotation and a mirror flag.
    return pya.Trans(pya.DVector(x, y).to_itype(dbu))


def place(top, spec):
    """Devices and ports only. This is what the schematic knows."""
    schematic.apply(top, spec, plain=True)
    arrange(top, spec)


def arrange(top, spec):
    """The same for a cell that has its devices already, such as the child of a block."""
    dbu = top.layout().dbu
    bound = schematic._instances(top, spec)
    for uid, _, label in schematic._devices(spec):
        x, y = PLACES[spec["cell"]][label]
        bound[uid].trans = at(x, y, dbu)
    for index in (top.layout().layer(*pair) for pair in (editor.LAYERS["M1"], editor.LABELS["M1"])):
        for shape in top.shapes(index).each():
            port = next(p for p in spec["ports"] if schematic._uid(p["name"], "port") == shape.property(schematic._ID))
            x, y = PORTS[spec["cell"]][port["net"]]
            here = shape.text.trans.disp if shape.is_text() else shape.bbox().center() - pya.Point()
            shape.transform(pya.Trans(pya.DVector(x, y).to_itype(dbu) - here))


def finish(top, spec, *, well=True, taps=True, body=(4, 40)):
    """The well, the taps, the gate contacts and the wires, all drawn by hand."""
    layout, name = top.layout(), spec["cell"]
    library = schematic._library()

    def cell(kind, x, y):
        variant = layout.add_pcell_variant(library, library.layout().pcell_id(kind), {})
        top.insert(pya.CellInstArray(variant, at(x, y, layout.dbu)))

    columns = sorted({x for x, _ in PLACES[name].values()})
    if well:
        layer(top, "WN").insert(pya.DBox(-11, 15.5, max(columns[-1] + 11, body[0] + 7), 47))
    if taps:
        cell("cont_n", *body)
        cell("cont_p", 4, -10)
    for x in columns:
        layer(top, "GC").insert(pya.DBox(x - .5, 2, x + .5, ROW - 6))
        layer(top, "GC").insert(pya.DBox(x - 1.7, 7.7, x + .5, 10.3))
        cell("cont_g", x - 1.7, 9)
    for paths in WIRES[name].values():
        for points in paths:
            layer(top, "M1").insert(pya.DPath([pya.DPoint(*p) for p in points], 1.8, .9, .9))
