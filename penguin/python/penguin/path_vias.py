# SPDX-License-Identifier: GPL-3.0-or-later
"""Choose the cuts of the next via while the stock Path draws.

A row below the width in the Tool Options of Path lists the arrays that fit the wire,
largest first. A new width or layer starts again with the largest one.
"""
from . import native_via, wording
from .tech import pya


def options(ed, layer, value):
    """One choice for each number of cuts. A Path keeps its own width."""
    sides = {}
    for via in ed.base.process.route_vias(layer, value):
        sides.setdefault((via.landing, via.side), via)
    return list(sides.values())


def _state(panel):
    ed = panel.ed
    if (not ed or ed.view._destroyed() or not ed.base or ed.view != panel.window.current_view()
            or ed.view.mode_name() != "path"):
        return None
    it = ed.view.current_layer
    info = None if it.at_end() else (it.current().source_layer, it.current().source_datatype)
    layer = next((k for k in ed.base.tech.routing if ed.base.tech.layers[k] == info), None)
    return ed, layer, panel.stock_preview.width.on(ed, layer) if layer else 0


def _find(widget, name):
    """The first shown widget of this name. Each tab has its own Tool Options, and one of them is shown."""
    for child in widget.children():
        if child is None or not child.isWidgetType() or child.isHidden():
            continue
        if child.objectName == name:
            return child
        if found := _find(child, name):
            return found
    return None


def _place(panel):
    """Put the row into the page of this tab. KLayout keeps the page only while Path is active."""
    row = getattr(panel, "via_row", None)
    if row is None or row._destroyed():  # A closed tab takes its page along.
        panel.via_row = row = pya.QWidget()
        row.objectName = "penguin_via"
        line = pya.QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(pya.QLabel(wording.pick("ビア", "Via")))
        panel.route_via = box = pya.QComboBox()
        box.toolTip = wording.pick("V で置くビアのカットの数と、パッドの大きさ（µm）", "Cuts and pads (µm) of the via that V places")
        box.setSizePolicy(pya.QSizePolicy.Ignored, pya.QSizePolicy.Fixed)
        box.setMinimumWidth(120)
        line.addWidget(box, 1)
    options = next((w for w in panel.window.children() if w is not None and w.objectName == "eo_dock_widget"), None)
    page = options and _find(options, "EditorOptionsPath")
    inside = page and _find(page, "scrollAreaWidgetContents")
    if inside and all(w is None or w.objectName != "penguin_via" for w in inside.children()):
        # Below the width and the extensions, at the top of the space that is left.
        inside.layout.addWidget(row, inside.layout.rowCount() - 1, 0, pya.Qt.AlignTop)
    row.show()


def refresh(panel, restart=False):
    """Show the choices for the stock Path. Return False for any other tool."""
    state = _state(panel)
    if state == panel.path_vias and not restart:
        return state is not None
    panel.path_vias = state
    if state is None:
        panel.via_options = []
        if panel.route_via and not panel.route_via._destroyed():
            panel.via_row.hide()
            panel.route_via.clear()
        return False
    _place(panel)
    ed, layer, value = state
    panel.via_options = options(ed, layer, value) if layer else []
    panel.route_via.clear()
    for via in panel.via_options:
        pads = " / ".join(f"{k} {2*r*ed.dbu:g}" for k, r in via.pads.items())
        panel.route_via.addItem(f"→ {via.target} · {via.side}×{via.side} · {pads}")
    if not panel.via_options:
        panel.route_via.addItem(wording.pick("この層で使えるビアはありません", "No via for this layer"))
    panel.route_via.enabled = bool(panel.via_options)
    return True


def side_for(panel, tech, name):
    """Cuts per side for the via that KLayout is about to place."""
    if not refresh(panel):
        return 1
    ed, layer, value = panel.path_vias
    if ed.base.tech is not tech:
        return 1
    index = panel.route_via.currentIndex
    chosen = panel.via_options[index] if 0 <= index < len(panel.via_options) else None
    if chosen and chosen.landing == name:
        return chosen.side
    # A via as the first point can start from a layer that is not current.
    lower = tech.transitions[name][0]
    value = max(value, panel.stock_preview.width.on(ed, lower))
    return next(v.side for v in options(ed, lower, value) if v.landing == name)


def install(panel):
    native_via.side_for = lambda tech, name: side_for(panel, tech, name)
