# SPDX-License-Identifier: GPL-3.0-or-later
"""What a native paste ghost depends on besides the layout and schematic."""
from . import wording
from .tech import pya

_JAPANESE = {
    "Protect edits was turned off": "Protect edits がオフになりました",
    "the view or cell changed": "タブかセルが切り替わりました",
    "the layout or schematic changed": "レイアウトか回路図が変わりました",
    "the protected layout is unavailable": "保護中のレイアウトを確認できません",
    "the view changed": "タブが切り替わりました",
    "the cell changed": "セルが切り替わりました",
    "the schematic changed": "回路図が変わりました",
    "the layout changed": "レイアウトが変わりました",
    "the layer list or technology changed": "レイヤ一覧か technology が変わりました",
    "a library changed": "ライブラリが変わりました",
}


def cancelled(reason):
    return wording.pick(f"貼り付けを中止しました · {_JAPANESE[reason]} · 何も置いていません。もう一度貼り付けてください",
                        f"Paste cancelled · {reason} · nothing was placed. Paste again.")


def layers(view, index, wanted):
    """Transformations of the layer list entries that show each pasted layer.

    KLayout can place a ghost only while each of its layers keeps exactly the
    entry it started with. Hiding, coloring or reordering entries is harmless.
    """
    found = {layer: set() for layer in wanted}
    it = view.begin_layers()
    while not it.at_end():
        node = it.current()
        if not node.has_children() and node.cellview() == index and node.layer_index() in found:
            found[node.layer_index()].update(str(t) for t in node.trans)
        it.next()
    return found


def libraries():
    return sorted(pya.Library.library_ids())


class Origin:
    """The state at the first ghost. changed() names what cancelled it."""
    def __init__(self, view, layer_indices):
        self.view = view
        self.index = view.active_cellview_index
        self.wanted = sorted(set(layer_indices))
        self.layers = layers(view, self.index, self.wanted)
        self.libraries = libraries()
        # Set for the rest of the event that changed the layer list. Loading
        # a technology replaces the whole list and cancels the ghost at once.
        self.touched = False

    def placeable(self):
        return layers(self.view, self.index, self.wanted) == self.layers

    def changed(self):
        if self.touched:
            return "the layer list or technology changed"
        if libraries() != self.libraries:
            return "a library changed"
        return ""
