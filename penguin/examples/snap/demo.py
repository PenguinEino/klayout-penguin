# SPDX-License-Identifier: GPL-3.0-or-later
"""Start an unsaved TR-1um layout with a drawing tool of KLayout."""
import os

import pya
from penguin import editor, ui


dock = ui.panel
mode = os.environ["PENGUIN_SNAP_DEMO"]


def fixture(top):
    def metal(net, rect, layer="M1"):
        editor.put(top, net, {layer: pya.Region(rect)})

    if mode == "path":
        metal("A", pya.Box(-2000, 1000, 12000, 13000))
        metal("B", pya.Box(-5000, -12000, 900, -2000))
        return "M1", (3000, 6000), (3000, -10000), "黄色の十字をクリック → 真下の青い十字でダブルクリック"
    if mode == "diagonal":
        metal("A", pya.Box(-11500, -8500, -4500, -1500))
        return ("M1", (-8000, -5000), (2000, 5000),
                "左下の黄をクリック → 右上の青で 45° polygon と実効幅を確認してダブルクリック")
    if mode == "box":
        metal("A", pya.Box(-12000, -13000, 2000, -1000))
        metal("B", pya.Box(9000, -7000, 15000, 7000))
        return "M1", (2000, -1000), (0, 4000), "左の図形の右上角をクリック → 定規の左端をクリック"
    wells = top.shapes(top.layout().layer(*editor.LAYERS["WN"]))
    wells.insert(pya.Box(-6000, 4000, 6000, 16000))
    wells.insert(pya.Box(-6000, -24000, 6000, -14000))
    metal("A", pya.Box(10000, -3000, 14500, 0))
    return "WN", (0, 4000), (400, -2100), "上のウェルの下辺をクリック → 青い十字付近で WN.S7 12 µm を確認してクリック"


def launch():
    window = dock.window
    cv = window.create_layout("TR-1um", 1)
    view = window.current_view()
    top = cv.layout().create_cell("SNAP_" + mode.upper())
    cv.cell = top
    layer, start, end, hint = fixture(top)
    dock.add_editor(view, top)
    view.set_config("background-color", "#101827")
    view.set_config("edit-grid", "0.1")
    view.set_config("edit-snap-to-objects", "false")
    dock.mode.currentText = "Enforce"
    dock.protected.checked = dock.snap.checked = True
    if mode == "path":
        view.set_config("edit-path-width", "2")
    if mode == "diagonal":
        view.set_config("edit-connect-angle-mode", "diagonal")
        view.set_config("edit-path-width", "1.8")
        view.set_config("edit-path-ext-type", "flush")
    if mode == "box":
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = pya.DPoint(0, 4), pya.DPoint(6, 4)
        ruler.outline = pya.Annotation.OutlineDiag
        view.insert_annotation(ruler)
    window.showMaximized()
    pya.QApplication.processEvents()
    it = view.begin_layers()
    while not it.at_end():
        node = it.current()
        if (node.source_layer, node.source_datatype) == editor.LAYERS[layer]:
            view.current_layer = it
            break
        it.next()
    if it.at_end():
        dock.say("Layer missing · " + layer, True)
        return
    view.switch_mode("path" if mode == "diagonal" else mode)
    view.zoom_box({
        "path": pya.DBox(-9, -15, 15, 15),
        "diagonal": pya.DBox(-16, -12, 10, 12),
        "box": pya.DBox(-24, -14, 24, 14),
        "partial": pya.DBox(-20, -26, 20, 18),
    }[mode])
    for widget in pya.QApplication.allWidgets():
        if widget.isVisible() and widget.objectName == "canvas":
            widget.setFocus()
            break

    # Crosses are view markers. They provide no additional snap targets.
    ui._snap_demo_marks = []
    for i, (x, y) in enumerate((start, end)):
        color = 0xFFDE5A if i == 0 else 0x72AEFF
        for a, b in [(650, 0), (0, 650)]:
            dock.mark(ui._snap_demo_marks, pya.Edge(x-a, y-b, x+a, y+b), color)
    dock.say(hint)
    print(hint, flush=True)


# Wait for the main window and its plugins before selecting the native tool.
ui._snap_demo_timer = pya.QTimer(dock.window)
ui._snap_demo_timer.setSingleShot(True)
ui._snap_demo_timer.timeout += launch
ui._snap_demo_timer.start(250)
