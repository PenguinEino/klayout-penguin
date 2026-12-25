# SPDX-License-Identifier: GPL-3.0-or-later
"""Placement status on schematic instance bindings, including batch ECO."""
from . import schematic

STAGE = 124
PENDING = "penguin:staged"


def staged(inst):
    return inst.property(STAGE) == PENDING


def release_moved(ed):
    """Pick up places its unit with the native Move, within the same Undo step."""
    if ed.internal or not ed.placing or not ed.project or not ed.moved():
        return
    before = {uid: trans for (cell, uid), _, trans in ed.placement if cell == ed.top.name}
    for inst in list(ed.top.each_inst()):
        uid = str(inst.property(schematic._ID))
        if uid in ed.placing and staged(inst) and before.get(uid, str(inst.cplx_trans)) != str(inst.cplx_trans):
            inst.delete_property(STAGE)


def stage(top, project, uids=None):
    units = schematic._instances(top, project)
    selected = units.values() if uids is None else [units[uid] for uid in uids]
    if any(inst.property(STAGE) is not None for inst in selected):
        raise ValueError("Placement property already in use")
    for inst in selected:
        inst.set_property(STAGE, PENDING)
