# SPDX-License-Identifier: GPL-3.0-or-later
"""Non-modal Xschem change review bound to one schematic revision."""
from copy import deepcopy

from . import eco, eco_nets, editor, schematic, verify
from .tech import pya
from .wording import reason


def _impact(top, project, cell, old):
    master = top.layout().cell(cell)
    wires = labels = 0
    for _, shapes in editor.layers(master, {k: editor.LAYERS[k] for k in editor.ROUTING}):
        for shape in shapes.each():
            if editor.tag(shape, editor.NET) == old:
                wires += 1
    for _, shapes in editor.layers(master, editor.LABELS):
        labels += sum(s.text_string == old for s in shapes.each(pya.Shapes.STexts))
    yield f"{cell}: {wires} tagged wires, {labels} labels"

    def visit(parent, spec, path, trans):
        instances = schematic._instances(parent, spec)
        for block in spec.get("blocks", ()):
            name = block["name"]
            inst = instances[schematic._uid(name, "block")]
            pose = trans * inst.cplx_trans
            child = block["project"]
            if child["cell"] == cell:
                yield f"{path}{name}  {pose}  ·  keep {spec['cell']}/{block['pins'][old]}"
            else:
                yield from visit(inst.cell, child, path + name + "/", pose)

    yield from visit(top, project, "", pya.ICplxTrans())


class Dialog:
    def __init__(self, dock):
        self.dock = dock
        self.dialog = pya.QDialog(dock.window)
        self.dialog.resize(660, 410)
        col = pya.QVBoxLayout(self.dialog)
        self.subtitle = pya.QLabel()
        self.subtitle.wordWrap = True
        col.addWidget(self.subtitle)
        self.items = pya.QListWidget()
        self.items.selectionMode = pya.QAbstractItemView.ExtendedSelection
        col.addWidget(self.items, 1)
        row = pya.QHBoxLayout()
        self.group = pya.QComboBox()
        row.addWidget(self.group, 1)
        self.related = self._button(row, "Select dependencies", self.select_group)
        col.addLayout(row)
        row = pya.QHBoxLayout()
        self.pair = pya.QComboBox()
        row.addWidget(self.pair, 1)
        self.link = self._button(row, "Pair rename", self.approve)
        self.reset = self._button(row, "Reset pairs", self.unpair)
        col.addLayout(row)
        self.hint = pya.QLabel()
        self.hint.wordWrap = True
        col.addWidget(self.hint)
        row = pya.QHBoxLayout()
        self.reload = self._button(row, "Reload", self.open)
        self.all = self._button(row, "All", self.items.selectAll)
        self.none = self._button(row, "None", self.items.clearSelection)
        row.addStretch()
        self.cancel = self._button(row, "Cancel", self.dialog.reject)
        self.button = self._button(row, "Apply selected", self.apply)
        col.addLayout(row)

    def _button(self, row, text, callback):
        button = pya.QPushButton(text)
        button.clicked += lambda *_: self.dock.call(self._run, callback)
        row.addWidget(button)
        return button

    def _run(self, callback):
        try:
            callback()
        except Exception as exc:
            self.hint.text = reason(exc)
            raise

    def _editor(self):
        ed = self.dock.require()
        if not ed.project:
            raise ValueError("Open a schematic before reviewing changes")
        if ed.bridge and ed.bridge.modified:
            raise ValueError("Save the unsaved Xschem edits, then reload the review")
        return ed

    def open(self):
        ed = self._editor()
        incoming = schematic.read(ed.project["source"])
        candidates = eco.rename_candidates(ed.project, incoming)
        self.ed = ed
        self.before = deepcopy(ed.project)
        self.incoming = incoming
        self.candidates = candidates
        self.dialog.windowTitle = "Schematic changes · " + incoming["cell"]
        self.unpair()
        self.dialog.show()
        self.dialog.raise_()

    def unpair(self):
        self.renames = {}
        self._render()

    def approve(self):
        index = self.pair.currentIndex
        if index < 0:
            raise ValueError("Select two corresponding instances")
        old, new = self.options[index]
        self.renames[old] = new
        self._render()

    def select_group(self):
        ids = self.dependencies[self.group.currentIndex]
        for i, change in enumerate(self.changes):
            self.items.item(i).setSelected(change.id in ids)

    def _render(self):
        self.options = []
        self.pair.clear()
        used = {(cell, new) for (cell, _), new in self.renames.items()}
        for key, choices in self.candidates.items():
            cell, old = key
            for new in choices:
                if key not in self.renames and (cell, new) not in used:
                    self.options.append((key, new))
                    self.pair.addItem(f"{cell}    {old} → {new}")
        self.pair.enabled = self.link.enabled = bool(self.options)
        self.reset.enabled = bool(self.renames)
        self.changes = eco.diff(self.before, self.incoming, self.renames)
        self.items.clear()
        self.group.clear()
        self.dependencies = []
        previews = {}
        for cell, old, new, ids, valid in eco_nets.port_groups(self.before, self.incoming, self.changes):
            title = f"{cell} / {old} → {new}"
            if valid:
                self.group.addItem(title)
                self.dependencies.append(ids)
            else:
                title += " · blocked: conflicting port identity or rewire"
            lines = [title, *_impact(self.ed.top, self.before, cell, old)]
            for c in self.changes:
                if c.kind == "port" and c.id in ids:
                    previews[c.id] = "\n".join(lines)
        self.review_revision = verify.revision(self.ed.top) if previews else None
        self.group.setVisible(bool(self.dependencies))
        self.related.setVisible(bool(self.dependencies))
        for c in self.changes:
            self.items.addItem(previews.get(c.id, f"{c.cell} / {c.name}    {c.kind}    {c.detail}"))
        if self.changes:
            self.subtitle.text = (f"{len(self.changes)} changes. Select rows to apply. "
                                  "Unapplied changes keep signoff disabled.")
            self.hint.text = ("Pair a rename to retain the original placement. "
                              "Separate removal and addition create a new placement."
                              if self.options else "Review the selection before applying changes.")
            self.button.text = "Apply selected"
        else:
            self.subtitle.text = "No device, placement or connection changes."
            self.hint.text = "Refresh the saved schematic revision without editing the layout."
            self.button.text = "Refresh link"

    def apply(self):
        ed = self._editor()
        if ed is not self.ed or ed.project != self.before:
            raise ValueError("Attached project changed. Reload this review")
        if self.review_revision and self.review_revision != verify.revision(ed.top):
            raise ValueError("Layout changed after review. Reload to check all callers")
        if schematic.stale(self.incoming):
            raise ValueError("Schematic changed after review. Reload to see the latest changes")
        selected = [c.id for i, c in enumerate(self.changes) if self.items.item(i).isSelected()]
        if self.changes and not selected:
            raise ValueError("Select one or more changes")
        self.dock.update(self.incoming, selected, self.renames)
        if ed.project.get("pending"):
            self.before = deepcopy(ed.project)
            self.candidates = eco.rename_candidates(self.before, self.incoming)
            self.renames = {k: v for k, v in self.renames.items() if v in self.candidates.get(k, [])}
            self._render()
            self.dialog.show()
        else:
            self.dialog.accept()
