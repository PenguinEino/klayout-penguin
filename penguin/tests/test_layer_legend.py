# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise Qt's layer decorations with a real, visible TR-1um layer tree."""
import pya

from penguin import ui


panel = ui.panel
window = panel.window
window.resize(1400, 1200)
window.show()
panel.demo()
for _ in range(4):
    pya.QApplication.processEvents()

tree, = (w for w in pya.QApplication.allWidgets() if w.objectName == "layer_tree" and w.isVisible())
assert tree.viewport.height > 0 and not tree.isColumnHidden(0)
view = panel.require().view


def icon():
    index = tree.model.index(0, 0, pya.QModelIndex())
    result = index.data(int(pya.Qt.DecorationRole))
    assert not result.isNull()
    return result


def pixels(item):
    return item.pixmap(item.availableSizes()[0]).toImage()


def toggle():
    layer = view.begin_layers().current()
    layer.visible = not layer.visible
    for _ in range(3):
        pya.QApplication.processEvents()


original = icon()
toggle()
changed = icon()
assert pixels(original) != pixels(changed), "Visibility change left the layer icon stale"
toggle()
restored = icon()
assert pixels(original) == pixels(restored), "Layer icon did not recover"
for _ in range(32):
    tree.viewport.repaint()
    assert icon().cacheKey() == restored.cacheKey(), "Identical icons keep acquiring new cache keys"
print("Layer tree redraw reused icons and reflected both visibility changes")
