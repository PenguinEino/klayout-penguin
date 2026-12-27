# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep chosen nets or layers bright, dim or hide the rest, and name the metal.

Nothing is on the canvas until the user asks for it.

Display only: canvas states and markers. No layer property, configuration,
layout or undo record changes. Metal without exactly one known net has no name.
"""
from itertools import islice

from . import landmarks, overlap, spotlight, wording
from .tech import pya

DIM = 70  # Percent
KEY = "H"
MODES = "normal", "dim", "hide"
# Frame color and line style of each added net. The styles differ without color, too.
STYLES = (0x0072B2, 0), (0xD55E00, 2), (0x009E73, 1), (0xCC79A7, 3), (0x7A5C00, 4)
OUTLINES = 2000  # More metal keeps its brightness as an area without an outline.
NAMES = 200
SEARCH = 3000  # Shapes in the view. More are too small to carry a name.
CHAR, LINE = 9, 18  # Pixels of the canvas font, with a margin.


def outlines(state, name):
    """All metal of the net as (layer, polygon)."""
    return [(layer, poly) for layer in state.tech.routing for poly in state.region(name, layer).each()]


def labels(state, box, layers, pixel):
    """Names for the metal in the view that is large enough, with the center of its widest part.

    Metal without a net, or with several, is left out. pixel is in DBU.
    """
    result = []
    for layer in layers:
        shapes = list(islice(state._index[layer].each_touching(box), SEARCH + 1))
        if len(shapes) > SEARCH:
            continue
        for shape in shapes:
            size = shape.bbox()
            if min(size.width(), size.height()) < min(LINE, CHAR) * pixel or size.width() < CHAR * pixel:
                continue
            poly = shape.polygon
            owners = state.probe(layer, poly.point_hull(0))
            if len(owners) != 1:
                continue
            name, = owners
            width, height = (len(name) + 1) * CHAR * pixel, LINE * pixel
            parts = ([size] if poly.is_box() else
                     [p.bbox() for p in poly.decompose_trapezoids(pya.Polygon.TD_htrapezoids) if p.is_box()])
            parts = [part & box for part in parts]
            fits = [part for part in parts if part.width() >= width and part.height() >= height]
            if fits:
                result.append((name, layer, max(fits, key=lambda b: b.area()).center()))
                if len(result) >= NAMES:
                    return result
    return result


class NetFocus(pya.QObject):
    """Owned by the dock."""

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.nets, self.mode = [], "normal"
        self.marks, self.names = [], []
        self.view = self.canvas = self.shown = self.named = None
        self.timer = pya.QTimer()
        self.timer.singleShot = True
        self.timer.timeout += self._name

    # State

    def toggle(self, name):
        if not name:
            return
        if name in self.nets:
            self.nets.remove(name)
        else:
            self.nets.append(name)
        self.tick(force=True)
        self.panel.say(self.text())

    def show(self, names):
        """Exactly these nets. No names: none."""
        self.nets = list(names)
        self.tick(force=True)
        self.panel.say(self.text())

    def cycle(self):
        self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)]
        self.tick(force=True)
        self.panel.say(self.text())

    def clear(self):
        """Back to the normal display."""
        self.nets, self.mode = [], "normal"
        self.tick(force=True)

    @property
    def active(self):
        return bool(self.nets) or self.mode != "normal"

    def text(self):
        parts = []
        if self.nets:
            parts.append(wording.pick("強調: ", "Highlight: ") + ", ".join(self.nets))
        what = {"normal": ("層はすべて表示", "All layers"),
                "dim": ("ほかの層を暗く表示", "Other layers dimmed"),
                "hide": ("ほかの層を隠して表示", "Other layers hidden")}[self.mode]
        parts.append(wording.pick(*what))
        if self.active:
            parts.append(wording.pick("Esc で戻る", "Esc restores"))
        hint = spotlight.hint(self.view) if self.view is not None and self.active else ""
        return " · ".join(parts + [hint] * bool(hint))

    def layers(self, tech, layer):
        """The drawing layer and the stacks of its vias."""
        lit = {layer}
        for stack in tech.transitions.values():
            if layer in stack:
                lit.update(stack)
        return lit

    # Display

    def poll(self):
        """The dock timer. A display failure never stops the checks behind it."""
        try:
            self.tick()
        except Exception as exc:
            self._stale()
            pya.Logger.warn(f"Highlight unavailable · {exc}")

    def tick(self, *, force=False):
        """Follow the view, the extraction and the drawing layer."""
        ed = self.panel.ed
        view = ed.view if ed and not ed.view._destroyed() else None
        if view != self.view:
            self._leave()
            if view is not None:
                self._enter(view)
        if view is None:
            return
        if self.canvas is None:
            self._watch()
        if ed.dirty:
            self._stale()
            return
        layer = self._layer(ed)
        key = ed.base, tuple(self.nets), self.mode, layer
        if force:
            self.panel.relight()
        if force or self.shown is None or key[0] is not self.shown[0] or key[1:] != self.shown[1:]:
            self._stale()
            self.shown = key
            self._paint(ed, layer)
            self._name()
        self.panel.tracking.sync_visibility()

    def _layer(self, ed):
        it = ed.view.current_layer
        if it.at_end():
            return None
        source = it.current().source_layer, it.current().source_datatype
        # A port label is its own drawing layer. Lighting its metal instead
        # would hide the very text the user is editing.
        if source in ed.base.tech.labels.values():
            return source
        return next((k for k, spec in ed.base.tech.layers.items() if spec == source), None)

    def _enter(self, view):
        self.view = view
        view.on_viewport_changed += self._moved
        view.on_geometry_changed += self._stale
        view.on_current_layer_changed += self._changed
        view.on_layer_list_changed += self._layers
        view.on_current_layer_list_changed += self._layers
        view.on_cell_visibility_changed += self._hierarchy
        if hasattr(view, "on_hier_levels_changed"):
            view.on_hier_levels_changed += self._hierarchy

    def _hierarchy(self, *_):
        # This signal can run inside display state restoration or a history step.
        self.panel.tracking.visibility_changed(self.view, hierarchy=True)

    def _layers(self, *_):
        # Visibility may change without either the active layer or the
        # geometry changing. Never leave an outline over hidden metal.
        if self.active and self.shown is not None:
            self._stale()
        self.panel.tracking.visibility_changed(self.view)

    def _changed(self, *_):
        if self.mode != "normal":
            self.poll()  # Apply the new focus before another input reaches the view.

    def _watch(self):
        """The keys need the canvas, which can appear later than the view."""
        self.canvas = self.panel.tracking._canvas()
        if self.canvas is not None:
            self.canvas.installEventFilter(self)

    def _leave(self):
        self._stale()
        view, self.view = self.view, None
        if view is not None and not view._destroyed():
            view.on_viewport_changed -= self._moved
            view.on_geometry_changed -= self._stale
            view.on_current_layer_changed -= self._changed
            view.on_layer_list_changed -= self._layers
            view.on_current_layer_list_changed -= self._layers
            view.on_cell_visibility_changed -= self._hierarchy
            if hasattr(view, "on_hier_levels_changed"):
                view.on_hier_levels_changed -= self._hierarchy
            self._focus(view, [], 0)
        if self.canvas is not None and not self.canvas._destroyed():
            self.canvas.removeEventFilter(self)
        self.canvas = None

    def _stale(self, *_):
        """Never leave a mark beside metal that has moved."""
        self.timer.stop()
        self.panel.clear(self.marks)
        self.panel.clear(self.names)
        self.panel.spotlight.clear("net")
        self.shown = None

    def _moved(self, *_):
        if self.shown is not None:
            self.timer.start(120)

    def _focus(self, view, layers, percent):
        if hasattr(view, "set_layer_focus"):
            hidden = view.layer_focus() == 100
            view.set_layer_focus(layers, percent)
            if percent == 100 and overlap.picker is not None and view == overlap.picker.watched:
                overlap.picker.forget()
            if hidden or percent == 100:
                self.panel.tracking.visibility_changed(view)

    def _lit(self, ed, layer):
        """Names of the lit layers, or None without a focus."""
        if self.mode == "normal" or layer is None:
            return None
        return self.layers(ed.base.tech, layer)

    def _paint(self, ed, layer):
        lit = self._lit(ed, layer)
        if lit is None:
            self._focus(ed.view, [], 0)
        else:
            infos = [pya.LayerInfo(*ed.base.tech.layers.get(k, k)) for k in sorted(lit)]
            self._focus(ed.view, infos, 100 if self.mode == "hide" else DIM)
        if not self.nets:
            return
        visible, lit = self._visible(ed), []
        for i, name in enumerate(self.nets):
            color, style = STYLES[i % len(STYLES)]
            for layer, poly in outlines(ed.base, name):
                if layer not in visible:
                    continue
                shape = poly.to_dtype(ed.dbu)
                lit.append(shape)
                if len(lit) > OUTLINES:
                    continue
                marker = pya.Marker(ed.view)
                marker.color, marker.line_style, marker.line_width = color, style, 3
                marker.dither_pattern, marker.vertex_size = 1, 0
                marker.set(shape)
                self.marks.append(marker)
        self.panel.spotlight.show("net", ed.view, lit, DIM)

    @staticmethod
    def _visible(ed):
        """Names of the layers that the canvas shows."""
        shown = overlap.visible_layers(ed.view, ed.view.active_cellview_index)
        layout = ed.top.layout()
        return {name for name, spec in ed.base.tech.layers.items() if layout.find_layer(*spec) in shown}

    def _name(self):
        """Names for the current part of the layout."""
        self.panel.clear(self.names)
        ed = self.panel.ed
        if (self.shown is None or not self.active or not ed or ed.view != self.view
                or ed.dirty or ed.base is not self.shown[0]):
            return
        visible = self._visible(ed)
        layers = [k for k in ed.base.tech.routing if k in visible]
        lit = self._lit(ed, self.shown[3])
        if lit is not None:
            layers = [k for k in layers if k in lit]
        pixel = landmarks.pixel_size(ed) / ed.dbu
        for name, _, at in labels(ed.base, ed.view.box().to_itype(ed.dbu), layers, pixel):
            if self.nets and name not in self.nets:
                continue
            text = pya.DText(name, pya.DTrans(at.to_dtype(ed.dbu) - pya.DPoint()))
            text.halign, text.valign = pya.Text.HAlignCenter, pya.Text.VAlignCenter
            marker = pya.Marker(ed.view)
            marker.color, marker.line_width, marker.vertex_size = 0x303030, 1, 0
            marker.dither_pattern, marker.text_frame_enabled = 1, False
            marker.set(text)
            self.names.append(marker)

    # Keys

    def _drawing(self):
        from . import stock_preview
        hooks, ed = stock_preview.hooks, self.panel.ed
        return bool(hooks and (hooks.ed or hooks.native) or ed and ed.view.is_transacting())

    def eventFilter(self, obj, event):
        try:
            ev, qt = pya.QEvent, pya.Qt
            kind = event.type()
            if kind not in (ev.ShortcutOverride, ev.KeyPress) or obj != self.canvas:
                return False
            if event.key() == int(qt.Key_Escape):
                if self.active and not self._drawing():
                    self.clear()
                return False  # Keep native cancellation.
            shift = event.modifiers == qt.ShiftModifier
            if event.key() != ord(KEY) or not (shift or event.modifiers == qt.NoModifier):
                return False
            if kind == ev.ShortcutOverride:
                event.accept()
            elif not event.isAutoRepeat():
                if shift:
                    self.panel.call(self.pick)
                elif not self.panel.busy:
                    # Hiding a layer can synchronously change the selection.
                    # Let the normal callback complete a still-visible port.
                    self.cycle()
            return True
        except Exception as exc:
            pya.Logger.warn(f"Highlight key unavailable · {exc}")
            return False

    def pick(self):
        """Shift+H: the nets of the selection, else the one under the pointer.

        A highlight goes away wherever the pointer is, unless another net is meant.
        """
        ed = self.panel.require()
        if ed.dirty:
            # No net is known now. Taking the highlight away needs none.
            if self.nets:
                self.show([])
            return
        names, reason = self._selected(ed), ""
        if not names:
            names, reason = self._under_pointer(ed)
        # A name kept from another layout lights nothing here.
        lit = {name for name in self.nets if outlines(ed.base, name)}
        if lit and (not names or set(names) == lit):
            self.show([])
        elif names:
            self.show(names)
        else:
            self.panel.say(reason, True)

    def _selected(self, ed):
        """Nets of the selected wires, pads and labels. A device has no single net."""
        tech, names = ed.base.tech, set()
        specs = {spec: k for table in (tech.labels, tech.layers) for k, spec in table.items()}
        for path in ed.view.each_object_selected():
            if (path.is_cell_inst() or path.top != ed.top.cell_index()
                    or path.cv_index != ed.view.active_cellview_index):
                continue
            info, shape = ed.top.layout().get_info(path.layer), path.shape
            layer = specs.get((info.layer, info.datatype))
            if layer not in ed.base.tech.routing:
                continue
            if shape.is_text():
                point = shape.text.trans.disp.to_p()
            elif shape.is_box() or shape.is_polygon() or shape.is_path():
                point = shape.polygon.point_hull(0)
            else:
                continue
            owners = ed.base.probe(layer, path.trans() * point)
            if len(owners) == 1:
                names.update(owners)
        return sorted(names)

    def _under_pointer(self, ed):
        """(names, why there are none)"""
        tracking = self.panel.tracking
        if tracking.pointer is not None and tracking.pointer_view == ed.view:
            point = tracking.pointer.to_itype(ed.dbu)
            layer, routing = self._layer(ed), ed.base.tech.routing
            # The drawing layer first, then the top metal.
            visible = self._visible(ed)
            for k in [layer] * (layer in routing) + [k for k in reversed(routing) if k != layer]:
                if k in visible and ed.base.has_conductor(k, point):
                    owners = ed.base.probe(k, point)
                    if len(owners) == 1:
                        return list(owners), ""
                    if owners:
                        return [], wording.pick("短絡しているため、ネットを選べません", "Shorted metal has no single net")
                    return [], wording.pick("この金属のネットは決まっていません", "No net on this metal")
        if ed.view.has_selection():
            return [], wording.pick("選んだ物のネットは決まっていません。配線か端子を選んでください",
                                    "The selection has no single net. Select a wire or a pad")
        return [], wording.pick("ポインタの下に金属がありません", "No metal under the pointer")
