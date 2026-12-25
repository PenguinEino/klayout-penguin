# SPDX-License-Identifier: GPL-3.0-or-later
"""Passive, synchronous first-leg samples. Nothing here supplies an edit target."""
from time import perf_counter

import pya

from . import ui


def settings(view):
    layer = view.current_layer
    return (None if layer.at_end() else layer.current().layer_index(),
            *(view.get_config(name) for name in (
                "edit-path-width", "edit-path-ext-type", "edit-path-ext-var-begin",
                "edit-path-ext-var-end", "combine-mode", "edit-grid", "grid-micron")))


def _caps(view, width, dbu):
    kind = view.get_config("edit-path-ext-type")
    if kind == "flush":
        return 0, 0, False
    if kind in ("square", "round"):
        return width // 2, width // 2, kind == "round"
    if kind == "variable":
        a, b = (float(view.get_config("edit-path-ext-var-" + end)) for end in ("begin", "end"))
        if min(a, b) >= 0:
            pair = pya.DPoint(a, b).to_itype(dbu)
            return pair.x, pair.y, False
    return None


def _crowded(work, layer, box):
    # Reject expensive samples before merging whole polygons. Include the
    # adapter's wide-metal context and cap the unindexed anchor scan too.
    halo = max(work.tech.halo_um, sum(work.tech.wide.get(layer, ())))
    window = box.enlarged(work._u(halo))
    remaining = 256
    if len(work._missing) > remaining:
        return True
    for shapes in work._raw.values():
        for shape in shapes.each_touching(window):
            remaining -= shape.polygon.num_points()
            if remaining < 0:
                return True
    return False


def paint(panel, guides, ed, layer, at, width_um, check):
    work = ed.base
    # Only adapter routing layers have a width and space to sample. A
    # well, diffusion or opening keeps its ordinary check at commit.
    if layer not in work.tech.routing or layer not in work.rules:
        return f"Trial ? · {layer} checked at commit"
    width = pya.DPoint(width_um, 0).to_itype(ed.dbu).x
    caps = _caps(ed.view, width, ed.dbu)
    if width <= 0 or not caps:
        return "Trial ? · width or ends untested"
    pitch = work.grid
    length = (2 * max(width, work.rules[layer].width) + pitch - 1) // pitch * pitch
    reach = length + max(width, *caps[:2])
    if _crowded(work, layer, pya.Box(at, at).enlarged(reach)):
        return "Trial ? · dense area untested"

    # A native local check cannot be interrupted. Don't start another one
    # after the hover budget, or schedule anything against a future view.
    deadline = perf_counter() + .015
    labels = []
    for name, dx, dy in (("+X", 1, 0), ("−X", -1, 0), ("+Y", 0, 1), ("−Y", 0, -1)):
        end = at + pya.Vector(dx * length, dy * length)
        if perf_counter() >= deadline:
            labels.append(name + " ?")
            continue
        path = pya.Path([at, end], width, *caps)
        faults, _ = check(ed, work, layer, pya.Region(path.polygon()), trial=True)
        fault = min(faults, key=lambda f: (f.rule != "SHORT", f.rule == "UNKNOWN"), default=None)
        if fault:
            # Enforce rejects a local DRC error at commit, as a short is
            # rejected in every protected mode. Missing ownership stays open.
            blocked = fault.blocking or ed.stops_drawing
            color = ui.RED if blocked and fault.rule != "UNKNOWN" else ui.GOLD
            reason = fault.rule + (" " + "/".join(fault.nets) if fault.nets else "")
        else:
            color, reason = ui.BLUE, "·"
        panel.mark(guides, pya.Edge(at + pya.Vector(dx * (width // 2), dy * (width // 2)), end),
                   color, 2)
        labels.append(name + " " + reason)
    scope = "contacts only" if ed.mode == "Post Edit" else "local"
    return f"Trial {length * ed.dbu:g} µm ({scope}) " + "  ".join(labels) + "  45° ?"
