# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-probe KLayout native selections, Xschem instance paths and physical pins."""
from . import manual, schematic as sch
from .tech import pya
from .probe_targets import LinkedNet, port, terminals


def _instances(cell, project, name):
    """Find the selected logical instance, respecting repeated child transforms."""
    head, _, rest = name.partition("/")
    local = sch._instances(cell, project)
    if not rest:
        for uid, item, label in sch._devices(project):
            # A device that is missing from the layout has nothing to show.
            if head in (item["name"], item.get("array"), label) and uid in local:
                yield local[uid].bbox()
    for block in project.get("blocks", []):
        if head not in (block["name"], block.get("array")):
            continue
        inst = local.get(sch._uid(block["name"], "block"))
        if inst is None:
            continue
        if not rest:
            yield inst.bbox()
        else:
            for box in _instances(inst.cell, block["project"], rest):
                yield inst.cplx_trans * box


def choose(dock, choices):
    if not hasattr(dock, "pins"):
        dock.pins = Dialog(dock)
    dock.pins.open(set(choices))
    dock.say("Choose a terminal · " + ", ".join(dock.pins.rows))


def focus(dock, name, *, instance=False, physical=False):
    """Mark and zoom all physical copies of a logical terminal or instance."""
    ed = dock.require()
    if not ed.project:
        return
    ed.fresh()
    if ed.dirty:
        raise ValueError("Refresh or repair the layout before probing")
    pins, anchors = terminals(ed)
    if isinstance(name, tuple):
        choose(dock, [a.label for a in anchors if a.net in name])
        return
    if instance:
        prefix, _, local = name.rpartition("/")
        scope = ed.project
        for part in prefix.split("/") if prefix else ():
            scope = next(b["project"] for b in scope["blocks"] if b["name"] == part)
        members = [name[:-len(local)] + i["name"] for i in scope["devices"] + scope.get("blocks", [])
                   if i.get("array") == local]
        if members:
            choose(dock, [key for key, pin in pins.items() if any(
                pin.startswith(member + "/") or pin.rpartition(".")[0] == member for member in members)])
            return
    dock.clear(dock.focus)
    bounds = pya.Box()
    logical = not physical and name in pins.values()
    for anchor in anchors:
        if not instance and name == (pins[anchor.label] if logical else anchor.label):
            dock.net.currentText = anchor.net
            area = pya.Box(anchor.point, anchor.point).enlarged(20 * ed.base.grid)
            dock.mark(dock.focus, area, 0xFFBB47, 3)
            bounds += area
    if bounds.empty():
        for box in _instances(ed.top, ed.project, name):
            dock.mark(dock.focus, box, 0xFFBB47)
            bounds += box
    else:
        dock.paint(dock.net.currentText, linked=LinkedNet(ed, dock.net.currentText))
    if not bounds.empty():
        ed.view.zoom_box(bounds.to_dtype(ed.dbu).enlarged(10))
        dock.say("Probe · " + name)


def selection(dock):
    """Called on native selection changes. Ignore transient and multiple choices."""
    ed = dock.ed
    if not ed or not ed.project or not ed.probe_bridge or ed.view._destroyed() or ed.view.is_transacting():
        return
    if ed.view != dock.window.current_view() or ed.dirty or ed.probe_bridge.modified:
        return
    if sch.stale((ed.parent or ed).project):
        return
    # Deselecting or extending a selection also supersedes an undelivered
    # highlight. Leave the independent Xschem-to-layout queue alone.
    ed.probe_bridge.cancel_highlight()
    prefix = dock.probe_prefix(ed)
    if prefix is None or ed.view.selection_size() != 1:
        return
    path = next(ed.view.each_object_selected(), None)
    if path is None or path.top != ed.top.cell_index() or path.cv_index != ed.view.active_cellview_index:
        return
    ed.fresh()
    names = [sch.instance_name(step.inst()) for step in path.each_inst()]
    if path.is_cell_inst():
        if names and all(names):
            ed.probe_bridge.highlight_instance(prefix + "/".join(names))
        return
    info = ed.top.layout().get_info(path.layer)
    layer = next((k for k, pair in ed.base.tech.layers.items() if pair == (info.layer, info.datatype)), None)
    shape = path.shape
    if shape.is_text():
        key = port(ed, path, names)
        if key:
            ed.probe_bridge.highlight_terminal(prefix + key)
            return
        layer = next((k for k, pair in ed.base.tech.labels.items()
                      if pair == (info.layer, info.datatype)), None)
        point = path.trans() * shape.text.trans.disp.to_p()
        if (layer and not names and manual.is_manual(shape)
                and ed.base.probe(layer, point) == {shape.text_string}):
            dock.send_net(ed, shape.text_string)
        else:
            dock.say(f"Unassigned label · {shape.text_string} · {layer or info}")
        return
    if layer not in ed.base.tech.routing or not (shape.is_box() or shape.is_polygon() or shape.is_path()):
        return
    area = shape.polygon.transformed(path.trans())
    _, pins = terminals(ed)
    choices = [a.label for a in pins if a.layer == layer and area.inside(a.point)]
    point = area.point_hull(0)
    nets = ed.base.probe(layer, point)
    if len(nets) > 1:
        choose(dock, [a.label for a in pins if a.net in nets])
    elif len(choices) > 1:
        choose(dock, choices)
    elif choices:
        ed.probe_bridge.highlight_terminal(prefix + choices[0])
    elif nets:
        net, = nets
        if LinkedNet(ed, net).contains(layer, point):
            dock.send_net(ed, net)
        else:
            dock.say(f"Unassigned conductor · {layer}")


class Dialog:
    def __init__(self, dock):
        self.dock = dock
        self.dialog = pya.QDialog(dock.window)
        self.dialog.resize(460, 440)
        col = pya.QVBoxLayout(self.dialog)
        self.search = pya.QLineEdit()
        self.search.placeholderText = "Filter by path, terminal or net"
        self.search.textChanged += lambda *_: self.filter()
        col.addWidget(self.search)
        self.items = pya.QListWidget()
        self.items.itemDoubleClicked += lambda *_: dock.call(self.show)
        col.addWidget(self.items, 1)
        self.button = pya.QPushButton("Show terminal")
        self.button.clicked += lambda *_: dock.call(self.show)
        col.addWidget(self.button)

    def open(self, choices):
        ed = self.dock.require()
        if not ed.project:
            raise ValueError("Open a schematic to inspect terminals")
        ed.fresh()
        if ed.dirty:
            raise ValueError("Refresh or repair the layout before probing")
        self.generation = ed.geometry_generation
        self.bridge = ed.probe_bridge
        self.prefix = self.dock.probe_prefix(ed)
        self.ed = ed
        self.project = ed.project
        labels, anchors = terminals(ed)
        self.terminals = [(a.label, f"{a.label}    {a.net}    {a.layer}    {labels[a.label]}")
                          for a in anchors if a.label in choices]
        self.dialog.windowTitle = "Terminals · " + ed.top.name
        self.search.clear()
        self.filter()
        self.dialog.show()
        self.dialog.raise_()

    def filter(self):
        self.items.clear()
        self.rows = []
        query = self.search.text.strip().casefold()
        for label, text in self.terminals:
            if query in text.casefold():
                self.rows.append(label)
                self.items.addItem(text)

    def show(self):
        if self.dock.require() is not self.ed:
            raise ValueError("Reopen the terminal list in this layout")
        self.ed.sync_project()
        # An occurrence can retain its terminal ID while an ECO rewires it.
        if self.ed.project is not self.project:
            raise ValueError("Select again after a schematic change")
        self.ed._require_idle()
        if (self.ed.probe_bridge is not self.bridge
                or self.dock.probe_prefix(self.ed) != self.prefix):
            raise ValueError("Select again after reconnecting")
        if self.ed.geometry_generation != self.generation:
            raise ValueError("Select again after a layout change")
        index = self.items.currentRow
        if index < 0:
            raise ValueError("Select a terminal")
        label = self.rows[index]
        focus(self.dock, label, physical=True)
        prefix = self.dock.probe_prefix(self.ed)
        if self.ed.probe_bridge and prefix is not None:
            self.ed.probe_bridge.highlight_terminal(prefix + label)
