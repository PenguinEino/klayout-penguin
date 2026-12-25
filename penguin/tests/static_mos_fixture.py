# SPDX-License-Identifier: GPL-3.0-or-later
"""Single-contact TR-1um masters shared by binding and signoff tests."""
import pya
from penguin import editor

B = pya.Box


def shapes(cell, layer):
    return cell.shapes(cell.layout().layer(*editor.LAYERS[layer]))


def hand_mos(ly, model, nf=1):
    leaf = ly.create_cell("Hand" + model)
    active, tap = ("AN", "AP") if model == "NMOS" else ("AP", "AN")
    # Draw a wider diffusion, longer gate tail and relocated S/D contacts.
    half = nf * 2000
    shapes(leaf, active).insert(B(-half - 1500, -1700, half + 1500, 1700))
    for i in range(nf):
        center = -half + 2200 + i * 4000
        shapes(leaf, "GC").insert(B(center - 500, -3100, center + 500, 6200))
    shapes(leaf, "GC").insert(B(-half - 5000, 5200, half - 1300, 6200))
    contacts = [(-half + 200 + i * 4000, 0, None) for i in range(nf + 1)]
    contacts.extend([(-half - 5000, 5700, "GC"), (-half - 8000, 0, tap)])
    for x, y, base in contacts:
        square = B(x, y, x, y)
        shapes(leaf, "CO").insert(square.enlarged(500))
        shapes(leaf, "M1").insert(square.enlarged(1300))
        if base:
            shapes(leaf, base).insert(square.enlarged(1300))
    if model == "PMOS":
        leaf.transform(pya.Trans.M0)
        shapes(leaf, "WN").insert(leaf.bbox().enlarged(7000))
    return leaf
