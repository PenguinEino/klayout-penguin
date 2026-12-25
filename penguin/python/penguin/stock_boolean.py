# SPDX-License-Identifier: GPL-3.0-or-later
"""Preview native combine operations without changing the live shapes or history."""
from . import stock_delete, stock_draw, ui
from .tech import pya


def _delta(background, removed, scratch):
    old, new = pya.Region(), pya.Region(scratch)
    for shape in removed:
        old.insert(shape.polygon)
    # Mask can delete area outside the tool that another, untouched
    # shape still covers. Only scan the bounds of the changed pieces.
    increase, decrease = new - old, old - new
    if decrease.is_empty():
        return increase, decrease
    sources = set(removed)
    retained = pya.Region()
    for shape in background.each_overlapping(decrease.bbox()):
        if shape not in sources and (shape.is_box() or shape.is_polygon() or shape.is_path()):
            retained.insert(shape.polygon)
    return increase, decrease - retained


def _split(before, result, net):
    groups = before._groups.get(net, {})
    if len(result._groups[net]) > len(groups):
        return True
    # One cut can also rejoin a different island. Compare surviving
    # terminals of each old component even if the count is unchanged.
    for anchors in groups.values():
        sites = {result._cluster(a.layer, a.point) for a in anchors}
        if len(sites - {None}) > 1:
            return True
    return False


def _check(ed, layer, index, removed, added):
    faults = []

    def replay(top):
        return stock_draw._apply(ed, top, layer, index, removed, added)

    def review(before, result, issues):
        faults.extend(issues)
        if result is not None:
            faults.extend(v for v in result.report()
                          if v.rule == "OPEN" and _split(before, result, v.nets[0]))

    fault, _ = stock_delete.assess_shapes(ed, replay, preview=review)
    if fault and fault not in faults:
        faults.insert(0, fault)
    return faults


def show(hook, polygon, mode, trans):
    ed, layer, index = hook.ed, hook.layer, hook.draw_index
    summary = f"{layer} · {mode}"
    if not hasattr(pya.EditorHooks, "preview_boolean"):
        hook._show([], summary + " · preview unavailable · update edt")
        return
    scratch = pya.Shapes()
    background = ed.top.shapes(index)
    removed = pya.EditorHooks.preview_boolean(background, polygon, mode, scratch)
    added = list(scratch.each())
    if not removed and not added:
        hook._show([], summary + " · no affected shapes")
        return

    increase, decrease = _delta(background, removed, scratch)
    faults = []
    if layer not in ed.base.tech.layers or ed.top.layout().find_layer(*ed.base.tech.layers[layer]) != index:
        summary += " · unverified layer"
    else:
        try:
            faults = _check(ed, layer, index, removed, added)
        except Exception as exc:
            summary += f" · unverified · {exc}"
        if ed.mode == "Post Edit":
            summary += " · DRC deferred"
    hook._show(faults, summary + " · +blue −violet", trans)
    for region, color in ((increase, ui.BLUE), (decrease, ui.VIOLET)):
        for piece in region.each():
            marker = pya.Marker(ed.view)
            marker.color, marker.line_width = color, 2
            marker.set(trans * piece)
            hook.markers.append(marker)
