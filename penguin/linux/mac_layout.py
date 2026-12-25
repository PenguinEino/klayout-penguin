# SPDX-License-Identifier: GPL-3.0-or-later
"""Give the canvas the size it has on macOS, before a suite starts.

The suites point at pixels of a window of a fixed size. What the docks leave for the
canvas decides how far one pixel reaches. Qt widens its widgets by 96/72 on macOS only, so
elsewhere the docks are narrower and the same pointer step is another distance.
These are the measured macOS sizes. They only ever widen a widget.
"""
import pya

WIDTH = {"hp_dock_widget": 186, "lt_dock_widget": 148}

for widget in pya.QApplication.allWidgets() if pya.MainWindow.instance() else ():
    name = widget.objectName
    if name in WIDTH:
        widget.setMinimumWidth(WIDTH[name])
    elif name == "main_frame":
        for bar in widget.children():
            if isinstance(bar, pya.QTabBar_Native):
                bar.setMinimumHeight(36)
