# SPDX-License-Identifier: GPL-3.0-or-later
"""Bulk ties placed by older versions. A marker records intent, never net ownership."""
from collections import Counter

import pya

from . import schematic
from .physical import Anchor

PROPERTY = 117
_PREFIX = "penguin:tap1:"


def _encoded(kind, net):
    value = _PREFIX + kind + ":" + net
    if not net or not net.isascii() or not net.isprintable() or len(value) > 126:
        raise ValueError("Use a printable bulk net name within the GDS property limit")
    return value


def identity(inst):
    value = inst.property(PROPERTY)
    if not isinstance(value, str) or not value.startswith(_PREFIX):
        return None
    kind, _, net = value[len(_PREFIX):].partition(":")
    if kind not in getattr(schematic.process, "TAPS", ()) or value != _encoded(kind, net):
        raise ValueError("Invalid tap property")
    return kind, net


def witness(inst, tag):
    kind, net = tag
    t = inst.cplx_trans
    if inst.is_regular_array() or t.mag != 1 or t.angle % 90:
        raise ValueError("Unsupported tap transform")
    schematic.process.check_tap_cell(inst.cell, kind)
    return Anchor(net, None, t * pya.Point(), kind)


def validate(state, top):
    for a in state.witnesses:
        error = schematic.process.tap_integrity(state, a, top)
        if error:
            raise ValueError(error.message)


def check_retained(previous, current, moved):
    def keys(state):
        return Counter((a.net, a.label) if moved else a for a in state.witnesses)
    if keys(previous) != keys(current):
        raise ValueError("Standalone tap identity changed. Undo the edit")
