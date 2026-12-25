# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only drawing feedback. Never supply geometry to the commit hooks."""

from . import dimension
from .wording import pick


_KINDS = {"space": ("間隔", "space"), "notch": ("切り欠き", "notch"), "width": ("幅", "width"),
          "cut width": ("幅", "width"), "enclosure": ("包囲", "enclosure")}


def short(fault):
    """The violation in signs and numbers, such as ``M1 間隔 = 1.1  ≥ 1.4``. None without a fault."""
    if fault is None:
        return None
    if fault.rule == "SHORT" and fault.nets:
        return pick("短絡 ", "Short ") + " × ".join(fault.nets)
    if not fault.limit:
        return fault.message if fault.rule in fault.message else f"{fault.rule} · {fault.message}"
    sign, wanted, now = fault.limit
    name = fault.layer + (" " + pick(*_KINDS[fault.kind]) if fault.kind in _KINDS else "")
    wanted = dimension.number(wanted)
    # Rounded marker points can hide a deficit. Then only the limit is certain.
    now = None if now is None or dimension.number(now) == wanted else dimension.number(now)
    return f"{name} = {now}  {sign} {wanted}" if now is not None else f"{name}  {sign} {wanted}"


def reason(panel, faults, *, ed=None):
    if ed is None:
        ed = panel.ed
    if any(f.blocking for f in faults):
        why = "Resolve connectivity or protection first"
    elif not ed.snaps or not panel.snap.checked:
        why = "Auto correction needs While drawing or Enforce, and Smart snap"
    else:
        why = "No verified snap for this gesture"
    return related(faults, faults[0]) + " · " + why + " · Full check: DRC and LVS"


def related(faults, first):
    # Keep connectivity first while surfacing concurrent dimension failures.
    # Two pairs of edges often break one rule by the same amount.
    seen, told = {(first.rule, first.kind)}, {first.message}
    details = []
    for fault in faults:
        key = fault.rule, fault.kind
        if fault.edges and key not in seen and fault.message not in told:
            seen.add(key)
            told.add(fault.message)
            details.append(" · " + fault.message)
            if len(details) == 2:
                break
    return "".join(details)


def fault(ed, items, first, color, trans=None, others=()):
    """Draw ``first`` as a dimension, and only a dot for each of the ``others``."""
    if first.box.empty() and not first.edges:
        return
    items.append(dimension.Figure(
        ed.view, first, lambda s: trans * s if trans is not None else s.to_dtype(ed.dbu),
        color=color, base=ed.base, others=others,
        scale=trans.mag / ed.dbu if trans is not None else 1))


def comparison(panel, items, before, after):
    """Paint only after the tool confirms the exact replacement in cell DBU.

    The replacement breaks no rule. What the original broke is neither drawn nor told.
    """
    from .ui import GOLD, TEAL
    if not panel.details.checked:
        return ""
    for shapes, color, width in ((before, GOLD, 3), (after, TEAL, 2)):
        for poly in shapes:
            panel.mark(items, poly, color, width)
    return "Gold before → green after"
