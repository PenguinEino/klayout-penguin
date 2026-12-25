# SPDX-License-Identifier: GPL-3.0-or-later
"""Put units where a test needs them, through the checked move that Swap uses.

Not a feature of Penguin. The screen has Pick up, Swap and KLayout's own Move.
"""
from penguin import placement, schematic
from penguin.tech import pya


def place(ed, uids, x=0, y=0, gap=0, axis="X"):
    """A row or column that starts with its lower left corner at x, y."""
    def pose(selected):
        at, result = [x, y], []
        for inst in selected:
            box = inst.bbox()
            result.append(pya.Trans(at[0] - box.left, at[1] - box.bottom) * inst.trans)
            at[axis == "Y"] += (box.height() if axis == "Y" else box.width()) + gap
        return result

    placement.move(ed, uids, pose, "Place")


def shift(ed, uid, dx, dy=0):
    placement.move(ed, [uid], lambda selected: [pya.Trans(dx, dy) * selected[0].trans], "Shift")


def turn(ed, uid, op):
    """Rotate or flip about the center of the unit, on the grid."""
    def pose(selected):
        inst, grid = selected[0], ed.base.grid
        c = inst.bbox().center()
        trans = pya.Trans(c.x, c.y) * op * pya.Trans(-c.x, -c.y) * inst.trans
        return [pya.Trans(trans.rot, trans.is_mirror(), *(round(v / grid) * grid for v in (trans.disp.x, trans.disp.y)))]

    placement.move(ed, [uid], pose, "Turn")


def reflect(ed, source, target, axis, origin):
    """Make target the mirror image of source about the line axis = origin."""
    mirror = pya.Trans(2, True, 2 * origin, 0) if axis == "X" else pya.Trans(0, True, 0, 2 * origin)
    trans = mirror * schematic._instances(ed.top, ed.project)[source].trans
    placement.move(ed, [target], lambda _: [trans], "Reflect")
