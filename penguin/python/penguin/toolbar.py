# SPDX-License-Identifier: GPL-3.0-or-later
"""The buttons of Penguin at the right end of KLayout's own toolbar (#536).

They are ordinary menu items, so KLayout draws them like Move and Ruler, and Setup can
hide them or give them keys. What is rarely used is in Tools > Penguin. No text here
changes, so the toolbar keeps its size whatever Penguin does.
"""
from pathlib import Path

from . import editor, submission, tour, verify
from .tech import pya
from .wording import say

ICONS = Path(__file__).with_name("icons")  # <name>.svg is the drawing, the PNG files are what Qt loads.
BAR, TOOLS = "@toolbar", "tools_menu.penguin"
SUBMISSION = "Submission check"


class Command:
    """One menu item. It can be pressed like a button."""
    def __init__(self, toolbar, menu, name, title, run, *, icon=None, checkable=False, tip=""):
        self.toolbar, self.run, self.tip = toolbar, run, tip
        self.action = action = pya.Action()
        action.title = title
        if icon:
            action.icon = str(ICONS / f"{icon}_24px.png")
        action.checkable = checkable
        action.tool_tip = tip or title.rstrip("…")
        action.on_triggered = self._pressed
        toolbar.menu.insert_item(f"{menu}.end", name, action)

    def _pressed(self):
        self.toolbar.panel.call(self.run)
        self.toolbar.show()  # Qt has toggled a check mark, whatever came of it.

    def click(self):
        self.toolbar.show()  # A layout may have been opened since the last beat.
        if self.enabled:
            self.action.trigger()

    @property
    def enabled(self):
        return self.action.is_enabled()

    @property
    def checked(self):
        return self.action.is_checked()

    def show(self, enabled=True, checked=False, tip=""):
        action = self.action
        if action.is_enabled() != enabled:
            action.enabled = enabled
        if action.checkable and action.is_checked() != checked:
            action.checked = checked
        tip = tip or self.tip
        if tip and action.tool_tip != tip:
            action.tool_tip = tip


class Toolbar:
    def __init__(self, panel):
        self.panel, self.menu = panel, panel.window.menu()
        self.buttons = panel.buttons
        self.menu.insert_separator(f"{BAR}.end", "penguin_group")
        schematic = self._drop("penguin_schematic", "Schematic",
                               say("回路図を開く、つなぐ、書き出す", "Open, link and export the schematic"))
        self._item("Open .sch", schematic, "open", "Open .sch…", panel.open_schematic)
        self._item("Attach", schematic, "attach", "Attach…", panel.attach)
        self._item("Update", schematic, "update", "Update", panel.review)
        self._item("Xschem", schematic, "xschem", "Open in Xschem", panel.launch)
        self.menu.insert_separator(f"{schematic}.end", "file_group")
        self._item("Edit cell…", schematic, "cell", "Edit cell…", panel.choose_cell)
        self._item("Export", schematic, "export", "Export…", panel.export)
        self._item(SUBMISSION, schematic, "submission", SUBMISSION, panel.submit,
                   tip=say("DRC と LVS に続けて、提出先と同じように製造用の層を作り、もう一度検査します。",
                           "After DRC and LVS, generate the mask layers as the shuttle does and check them too."))
        self._item("Place", BAR, "penguin_place", "Place", panel.placement.open, icon="place",
                   tip=say("回路図の素子を置く", "Place the devices of the schematic"))
        self._item("DRC", BAR, "penguin_drc", "DRC", lambda: panel.verify(verify.DrcJob), icon="drc", checkable=True,
                   tip=say("公式の DRC だけを実行", "Run the official DRC alone"))
        self._item("LVS", BAR, "penguin_lvs", "LVS", lambda: panel.verify(verify.LvsJob), icon="lvs", checkable=True,
                   tip=say("公式の LVS だけを実行", "Run the official LVS alone"))
        assist = self._drop("penguin_assist", "Assist", say("描くときの助け", "Help while drawing"))
        self.modes = {mode: self._item(mode, assist, f"mode_{k}", mode, lambda mode=mode: panel.set_mode(mode),
                                       checkable=True) for k, mode in enumerate(editor.CHOICES)}
        self.menu.insert_separator(f"{assist}.end", "aid_group")
        self.menu.insert_separator("tools_menu.end", "penguin_group")
        self.menu.insert_menu("tools_menu.end", "penguin", "Penguin")
        self.boxes = []
        for menu, name, box in ((assist, "snap", panel.snap), (assist, "lines", panel.lines_on),
                                (assist, "details", panel.details), (TOOLS, "protect", panel.protected),
                                (TOOLS, "on_save", panel.on_save.box)):
            self.boxes.append((self._item(box.text, menu, name, box.text, box.toggle, checkable=True,
                                          tip=box.toolTip), box))
            box.toggled += lambda *_: self.show()
        self.menu.insert_separator(f"{assist}.end", "guide_group")
        self._item("Guide", assist, "guide", tour.words("menu"), panel.guide)
        self._item("Open saved results", TOOLS, "saved", "Open saved results…", panel.restore.toggle, checkable=True)
        self._item("Demo", TOOLS, "demo", "Demo", panel.demo)
        panel.mode.currentIndexChanged += lambda *_: self.show()

    def _item(self, key, *args, **options):
        self.buttons[key] = command = Command(self, *args, **options)
        return command

    def _drop(self, name, title, tip):
        """A button that only opens its menu, like its arrow."""
        action = pya.Action()
        action.title, action.tool_tip = title, tip
        action.icon = str(ICONS / f"{title.lower()}_24px.png")
        action.on_triggered = lambda: self.button(title).showMenu()
        self.menu.insert_menu(f"{BAR}.end", name, action)
        return f"{BAR}.{name}"

    def button(self, title):
        """KLayout makes new buttons whenever a menu item comes or goes."""
        bar = next(w for w in self.panel.window.children() if w is not None and w.objectName == "toolbar")
        return next(w for w in bar.children() if w is not None and w.inherits("QToolButton") and w.text == title)

    def show(self):
        """Grey what cannot run now, and hold down what runs."""
        panel = self.panel
        view = panel.window.current_view()
        opened = view is not None and view.active_cellview().is_valid()
        # Until Attach nobody knows whether there is a schematic. The button then says what to do.
        root = panel.ed and (panel.ed.parent or panel.ed)
        linked = opened and (root is None or bool(root.project))
        alone = "" if linked or not opened else panel.no_schematic()
        for key in ("Attach", "Edit cell…", "Export"):
            self.buttons[key].show(opened)
        for key in ("Update", "Xschem", "Place"):
            self.buttons[key].show(linked, tip=alone)
        job, restoring = panel.job, panel.restore.worker is not None
        running = () if job is None else (SUBMISSION,) if isinstance(job, submission.Job) else job.checks
        for key in ("DRC", "LVS", SUBMISSION):
            possible = opened if key != "LVS" else linked
            again = say("もう一度押すと止まります", "Press again to stop") if key in running else ""
            self.buttons[key].show(key in running or possible and not restoring and job is None, key in running,
                                   again or (alone if key == "LVS" else ""))
        self.buttons[SUBMISSION].action.title = f"Stop {SUBMISSION.lower()}" if SUBMISSION in running else SUBMISSION
        self.buttons["Open saved results"].show(restoring or opened and job is None, restoring)
        for mode, command in self.modes.items():
            command.show(checked=panel.mode.currentText == mode)
        for command, box in self.boxes:
            command.show(checked=box.checked)
