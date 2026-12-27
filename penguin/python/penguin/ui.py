# SPDX-License-Identifier: GPL-3.0-or-later
"""The state of Penguin in one KLayout window, and what its commands do.

toolbar.py and bottom_line.py show it. There is no panel beside the canvas (#536).
"""
from pathlib import Path
import base64
import json
import os
import time
import traceback

import pya

from . import bottom_line, child_context, chip_reference, editor, explain_submission, feedback, kept_selection, keys
from . import net_focus, open_edits, passing, path_vias, pdk_grid, placement, port_pairs, ratsnest, rebuild, schematic, spotlight
from . import staging, streams, submission, toolbar, tour, tracking, unconnected, verify
from .wording import reason, say

panel = factory = None
TEAL, BLUE, GOLD, RED = 0x36E7BD, 0x5BBEFF, 0xFFBB47, 0xFF495B
VIOLET = 0xD08BFF


class Factory(pya.PluginFactory):
    def __init__(self):
        super().__init__()
        self.has_tool_entry = False  # Only watches the pointer. KLayout's own tools draw (#193).
        self.register(85000, "penguin", "Penguin")

    def create_plugin(self, manager, dispatcher, view):
        return Canvas()


class Canvas(pya.Plugin):
    def drag_cancel(self):
        super().drag_cancel()
        # MainWindow cancels drags in each view before Undo/Redo. Rearm
        # geometry notifications even for consecutive replays on one
        # layer with no intervening redraw or dock tick.
        if panel:
            view = self.view()
            for ed in panel.editors:
                if (ed.bridge and ed.dirty and not ed.view._destroyed() and ed.view == view
                        and not ed.top._destroyed() and not view.is_transacting()):
                    ed.top.layout().update()

    def mouse_moved_event(self, point, buttons, prio):
        if panel:
            panel.tracking.pointer_view = self.view()
            panel.tracking.pointer = point.dup()
            if not prio and hasattr(panel, "stock_hover"):
                panel.stock_preview.start.inside = True
                panel.stock_hover(point, buttons)
        return False

    def leave_event(self, prio):
        if panel and not prio and hasattr(panel, "stock_hover"):
            panel.stock_preview.start.left()
        return False


BEAT, SOON = 160, 15  # ms between two looks at the window, and after an edit.
REFUSED = "background: #8b271e; color: white;"


def close_gap(window):
    """The dock of earlier versions leaves its width to the list of layers. Give it to the canvas, once (#536)."""
    app = pya.Application.instance()
    state = base64.b64decode(app.get_config("window-state") or "")
    if "PenguinTR1um".encode("utf-16-be") in state and app.get_config("penguin-dock-gone") != "true":
        app.set_config("penguin-dock-gone", "true")  # Qt keeps the name of a missing dock in the state.
        docks = [w for w in window.children() if w is not None and w.objectName in ("lp_dock_widget", "lt_dock_widget")]
        window.resizeDocks(docks[:1], [max(w.minimumSizeHint.width for w in docks)], pya.Qt.Horizontal)


def live_edit(ed, active):
    # Canvas-local, transient opt-in. Never persist a draft in preferences.
    if not ed.view._destroyed() and (widget := ed.view.widget()) is not None:
        widget.setProperty("penguinLiveEdit", active)


def combo(items):
    box = pya.QComboBox()
    for item in items:
        box.addItem(item)
    return box


def check(text, state=True, key=None):
    """A check box. With a key, KLayout keeps the choice for the next start."""
    app = pya.Application.instance()
    button = pya.QCheckBox(text)
    button.checked = {"true": True, "false": False}.get(app.get_config(key), state) if key else state
    if key:
        button.toggled += lambda on: app.set_config(key, "true" if on else "false")
    return button


class Panel:
    def __init__(self, window):
        self.window = window
        self.editors = []
        self.ed = None
        self.native = self.native_notice = None
        self.rejection = None
        self.child = None
        self.lines, self.focus = [], []
        self.port_selection = port_pairs.Selection()
        # Nets in work, whether all others step back, and the only net on the canvas.
        self.active, self.dimmed, self.shown = frozenset(), False, ""
        self.flights = []  # (net, edge, marker) of the flight lines in self.lines.
        self._flight_source = None  # The extraction and its optional projection onto a schematic net.
        self.busy = False
        self.starting = 5  # Beats. Qt undoes a new width just after it has restored the window.
        self.view_pending = False
        self.new_layouts = []
        self.stock_preview = None
        self.jobs = {}
        self.verify_folders = {}
        self.verify_notes = {}
        self.verify_kinds = {}  # The last kind of check of each design, for Restart.
        self.report = self.owner = None
        self._report_generation = None
        self.report_seconds = 0  # What the runs behind the report have taken.
        self.other_half = None  # Design, report, files and seconds of the check that the running one leaves out.
        self.report_status = False
        self.unrefreshed_report = None
        self.buttons = {}  # Everything that can be pressed, by name.
        self.bottom = None
        # The texts for the bottom line. ``status`` is the full one, ``notice`` empty until there is
        # something to act on, ``results`` the state of the official checks.
        self.status = bottom_line.Text(self._message_changed, self.idle_text())
        self.notice = bottom_line.Text(self._message_changed)
        self.results = bottom_line.Text(self._verdict_changed, "Local checks only · Run DRC and LVS for the full decks")
        self.progress = bottom_line.Text(self._verdict_changed)
        self.widget = pya.QWidget()  # Never shown. It owns the timers, and choices that menu items set.
        self.scope = combo([])
        self.net = combo([])
        self.net.editable = True
        self.tech = editor.PROCESS
        self.context = child_context.Context(self)
        self.placement = placement.Placement(self)
        # Manual occurrence changes must not leave an old group title and
        # selection attached to a different Show target. Refresh is silent.
        self.context.choice.activated += lambda *_: self.placement.clear_group()
        self.mode = combo(editor.CHOICES)
        self.mode.currentText = editor.default_mode()
        self.snap = check("Smart snap", key="penguin-smart-snap")
        self.snap.toolTip = say("周りの図形と定規に吸い付きます。While drawing と Enforce では、違反しない位置へも合わせます。Ctrl（⌘ か control）を押している間は効きません。",
                                "Snap to geometry and rulers. While drawing and Enforce also correct clearance. Hold Ctrl (Command or control) to suspend it.")
        self.detour = check("Walk around", False)  # Not shown.
        self.lines_on = check("Flight lines", key="penguin-flight-lines")
        self.lines_on.toolTip = say("まだつながっていない端子どうしを線で結びます。", "Lines between terminals that are not connected yet.")
        self.details = check("Details", False, "penguin-details")
        self.details.toolTip = say("置ける範囲、動かせる範囲、つながる相手などの補助表示も出します。描いている間は A で切り替えます。",
                                   "Also show placeable areas, movable ranges, connected metal and other aids. A toggles this while drawing.")
        self.keep = check("Keep connected")  # Not shown. K toggles it while a wire section moves.
        self.keep_devices = False  # Wires do not follow a moved device (#193).
        self.protected = check("Protect edits")
        self.path_vias = None  # What the via choices are for while the stock Path draws.
        self.route_via = None  # They are among the options of Path.
        self.issues, self.listed = pya.QListWidget(), []  # In Findings.
        self._listed_issues = self._listed_notices = None
        self.issues.itemClicked += lambda *args: self.call(self.locate)
        from . import recovery, save_verify, saved_results
        self.restore = saved_results.Controller(self)
        self.on_save = save_verify.Controller(self)
        self.recovery = recovery.Controller(self)
        self.cells = child_context.Chooser(self)
        self.toolbar = toolbar.Toolbar(self)
        self.bottom = bottom_line.BottomLine(self)
        self.buttons["Findings"] = self.bottom.verdict
        self.details.toggled += self._message_changed
        self.lines_on.toggled += self._flight_lines
        self.mode.currentIndexChanged += lambda *_: self.settings(mode=self.mode.currentText)
        self.protected.toggled += lambda checked: self.settings(protect=checked)
        window.on_current_view_changed += self.view_changed
        if hasattr(window, "on_new_layout"):
            window.on_new_layout += self.new_layout
        self.keep.toggled += self.keep_changed
        path_vias.refresh(self, restart=True)
        self.net.activated += lambda *_: self.call(self.show_net)
        # KLayout also destroys its main window after -r, when Qt never
        # entered exec() and aboutToQuit is not emitted.
        window.destroyed += self.shutdown_verification
        self.timer = pya.QTimer(self.widget)
        self.timer.timeout += self._beat
        self.verification_timer = pya.QTimer(self.widget)
        self.verification_timer.timeout += self._verification_ready
        self.refreshing_dirty = False
        self.tracking = tracking.Tracking(self)
        self.passing = passing.Passing(self)
        self.outcome = None  # Editor, revision and text of the last Update.
        self.known = None, 0, None, None, None  # Editor, its last edit, and what was there before it.
        self.grid = pdk_grid.PdkGrid(window)
        self.spotlight = spotlight.Spotlight()
        self.net_focus = net_focus.NetFocus(self)
        self.tour, self.first = None, tour.First(self)
        self.update_progress()
        self.timer.start(BEAT)

    def _message_changed(self, *_):
        if self.bottom:
            self.bottom.show_message()

    def _verdict_changed(self, *_):
        if self.bottom:
            self.bottom.show_verdict()

    def _beat(self):
        if self.starting:
            self.starting -= 1
            if not self.starting:
                self.call(close_gap, self.window)
        waited = self.timer.interval
        if waited != BEAT:
            self.timer.start(BEAT if waited else SOON)
        if waited:
            self.call(self.tick)
            if self.tour is not None:
                self.call(self.tour.tick)
            elif self.first.waiting:
                self.first.tick()

    def hasten(self, *_):
        """The layout changes. Show soon what the edit leaves.

        The wait starts after the event of the edit, so that the canvas paints the edit first.
        """
        if self.timer.isActive() and self.timer.interval == BEAT:
            self.timer.start(0)

    @staticmethod
    def idle_text():
        return say("Path や Box で描けます。Enter で確定、Esc で取り消し", "Draw with Path or Box. Enter finishes, Esc cancels.")

    @staticmethod
    def nothing_open():
        return say("Schematic の Open .sch… で回路図を開くか、開いてあるレイアウトで Attach… を選びます",
                   "Open a schematic with Schematic > Open .sch, or choose Attach on an open layout")

    @staticmethod
    def no_schematic():
        return say("このレイアウトには回路図がありません。Open .sch で開いた回路から描くと使えます",
                   "This layout has no schematic. Start the drawing with Open .sch")

    def set_mode(self, mode):
        self.mode.currentText = mode

    def choose_cell(self):
        self.require_root()
        self.cells.open()

    def say(self, text, error=False, *, native=False, report=False, short=None, hint=""):
        """``short`` is what the bottom line shows without Details, by default the text.

        A text that only follows the pointer or a tool passes "", a violation ``feedback.short``.
        ``hint`` tells the keys of the tool, where the line has nothing else to say.
        """
        self.rejection_notice = None
        self.native_notice = str(text) if native else None
        self.report_status = report
        text = str(text)
        self.status.set(text=text, toolTip=text, styleSheet=REFUSED if error else "")
        short = ("" if native and not error else text) if short is None else short
        # The live text of a tool does not replace why the last click was refused.
        error = error or not short and bool(self.passing.short)
        short = short or self.passing.short
        self.notice.set(text=short or hint, toolTip=text if short or hint else "",
                        styleSheet=REFUSED if error and short else "")

    def amend(self, text):
        """Extend the full text. The short one stays."""
        self.status.set(text=text, toolTip=text)
        if self.notice.text:
            self.notice.toolTip = text

    def call(self, fn, *args):
        if self.busy:
            return
        self.busy = True
        try:
            fn(*args)
        except Exception as exc:
            if not isinstance(exc, (ValueError, RuntimeError, OSError)):
                traceback.print_exc()
            self.say(reason(exc), True)
        finally:
            self.busy = False
            if self.view_pending:
                self.view_pending = False
                self.call(self.sync_view)

    def require(self):
        if not self.ed or self.ed.view._destroyed() or self.ed.view != self.window.current_view():
            raise ValueError(self.nothing_open())
        cv = self.ed.view.active_cellview()
        if not cv.is_valid() or cv.cell != self.ed.top or cv.context_path:
            raise ValueError(say(f"{self.ed.top.name} を開いた所に戻してください",
                                 f"Return to the attached cell {self.ed.top.name} first"))
        return self.ed

    def whole(self):
        """The design, not a child cell on display. Asked before any file dialog."""
        ed = self.require()
        if ed.parent:
            raise ValueError(say(f"子セルを表示しています。Edit cell で {ed.parent.top.name} に戻してください",
                                 f"This is a child cell. Return to {ed.parent.top.name} with Edit cell"))
        return ed

    def add_editor(self, view, top, project=None, repair=None, *, fit=True):
        if view.is_transacting():
            raise ValueError("Finish the current edit before attaching a layout")
        cv = view.active_cellview()
        if cv.context_path or cv.cell != top:
            raise ValueError("Attach the design from its top cell")
        if cv.technology and cv.technology != editor.current(top).name:
            raise ValueError("Layout technology differs from " + cv.technology)
        for old in self.editors[:]:
            if old.view == view:
                if old.top != top:
                    raise ValueError("Return to the attached top cell first")
                if old.project and not project:
                    raise ValueError("Cannot discard a linked schematic with Attach")
                if old.project:
                    old.fresh()
        mode = next((old.mode for old in self.editors if old.view == view), None)
        ed = editor.Editor(view, top, project, dock=True, repair=repair, mode=mode)
        for old in self.editors[:]:
            if old.view == view:
                ed.projects = {**old.projects, **ed.projects}
                ed.set_protection(old.protect)
                self.forget_verification(old)
                old.close()
                self.editors.remove(old)
        # An inactive peer can emit its own selection signal during Undo. An
        # Edit cell child shares this view and has no callback of its own.
        ed.selection_callback = lambda *_: (self.selection_changed()
                                            if self.ed is ed or (self.ed and self.ed.parent is ed) else None)
        view.on_selection_changed += ed.selection_callback
        ed.geometry_callback = self.hasten
        view.on_geometry_changed += ed.geometry_callback
        ed.keep_connected, ed.keep_devices = self.keep.checked, self.keep_devices
        self.editors.append(ed)
        self.bind(ed)
        self.grid.apply(view)
        view.add_missing_layers()
        if fit:
            view.max_hier()
            view.zoom_fit()
        return ed

    def bind(self, ed):
        self.placement.clear_group()
        self.placement.dialog.hide()
        self.context.clear()
        self.ed = ed
        self.tech = ed.tech if ed else editor.PROCESS
        path_vias.refresh(self, restart=True)
        self.update_progress()
        self.scope.clear()
        if ed:
            root = ed.parent or ed
            self.scope.addItem(root.top.name)
            if root.project:
                def populate(project):
                    for sub in schematic.children(project):
                        if self.scope.findText(sub["cell"]) < 0:
                            self.scope.addItem(sub["cell"])
                            populate(sub)
                populate(root.project)
            self.scope.currentText = ed.top.name
        self.clear(self.focus)
        self.clear(self.lines)
        self.passing.end_refusal()
        self.passing.clear_frames()
        self.issues.clear()
        self.listed = []
        self._listed_issues = self._listed_notices = None
        self.net.clear()
        self.invalidate_report("No attached layout")
        self.count_issues()
        if ed:
            self.show_settings(ed)
            if hasattr(self, "stock_preview"):
                self.stock_preview.width.follow()
            if ed.missing and not ed.geometry_generation:
                # Extraction would only fail. Leave the explanation in place.
                self.unrefreshed_report = (ed, 0)
                self.say(rebuild.notice(ed), True)
                return
            self.refresh()
            self.say(self.idle_text(), short="")

    def require_root(self):
        if not self.ed:
            raise ValueError(self.nothing_open())
        root = self.ed.parent or self.ed
        if root.view != self.window.current_view():
            raise ValueError("Switch back to the active design")
        return root

    def switch_cell(self):
        root = self.require_root()
        name = self.scope.currentText
        cell = root.top.layout().cell(name)
        if cell is None or (cell != root.top and not schematic.child_project(root.project, name)):
            raise ValueError("Unknown schematic definition")
        self.cancel()
        if root.bridge and self.ed.top != cell:
            # A queued delivery belongs to the view being left.
            root.bridge.discard_probes()
        root.view.active_cellview().cell = cell
        root.view.max_hier()
        root.view.zoom_fit()
        self.tick()

    def view_context(self, view, *, sync=False):
        root = next((e for e in self.editors if not e.view._destroyed() and e.view == view
                     and not e.top._destroyed()), None)
        if root and sync:
            root.sync_project()
        cv = view.active_cellview() if view else None
        # Undo can delete the cell on display, e.g. after Clip Tool or New Cell.
        valid = cv and cv.is_valid() and cv.layout().is_valid_cell_index(cv.cell_index)
        cell = cv.cell if root and valid and not cv.context_path else None
        sub = None
        if root and cell and root.project and cell != root.top and cell.layout() == root.top.layout():
            sub = schematic.child_project(root.project, cell.name)
        if root and not sub and root.top != cell:
            root = None
        return root, cell, sub

    def active_editor(self, view):
        root, cell, sub = self.view_context(view, sync=True)
        if self.child and (not sub or self.child.parent != root or self.child.project != sub
                           or self.child.top != cell):
            self.child.close()
            self.child = None
        if sub:
            if self.child is None:
                self.child = editor.Editor(view, cell, sub, parent=root, dock=True)
                self.child.keep_connected, self.child.keep_devices = self.keep.checked, self.keep_devices
                self.child.mode = root.mode
                self.child.set_protection(root.protect)
            return self.child
        return root

    def new_layout(self, cv, initial):
        """File > New Layout has selected the initial cell and set the zoom."""
        if (not cv.is_valid() or cv.cell_index != initial or not cv.layout().is_valid_cell_index(initial)
                or cv.technology not in ("", editor.PROCESS.name)):
            return
        # A dialog can run inside another command. Follow its cellview even
        # if another tab comes to the front before that command returns.
        self.new_layouts.append((cv, cv.cell))
        if self.busy:
            self.view_pending = True
        else:
            self.call(self.sync_view)

    def attach_new(self, view, cv, top):
        if cv.context_path or cv.cell != top or cv.technology not in ("", editor.PROCESS.name):
            return
        self.retire_closed(view)
        # A panel has one protected design. A second cellview must not
        # take over its guard, schematic or verification results.
        for ed in self.editors:
            if ed.view == view:
                if ed.top != top:
                    self.say(say("このタブでは別のレイアウトを保護しています。作図支援を使うには新しいタブで開いてください。",
                                 "Another layout is protected in this panel. Open the layout in a new tab for drawing assistance."), True)
                return
        # Applying the default PDK replaces the layer list. Keep an
        # explicit layer chosen in the dialog even if its row has moved.
        layer = view.current_layer
        source = None if cv.technology or layer.at_end() else layer.current().source
        self.adopt_technology(view, cv)
        if cv.is_valid() and view == self.window.current_view() and cv == view.active_cellview() and cv.cell == top:
            self.add_editor(view, top, fit=False)
            if source:
                layer = view.begin_layers()
                while not layer.at_end():
                    if layer.current().source == source:
                        view.current_layer = layer
                        break
                    layer.next()

    def attach(self):
        view = self.window.current_view()
        if not view or not view.active_cellview().is_valid():
            raise ValueError(say("先に File → Open でレイアウトを開いてください。回路図から始めるなら Schematic の Open .sch… を選びます",
                                 "Open a layout with File > Open first. To start from a schematic, choose Schematic > Open .sch"))
        cv = view.active_cellview()
        project = repair = None
        if cv.filename():
            sidecar = streams.sidecar(cv.filename())
            if sidecar.exists():
                try:
                    project = schematic.load(sidecar, cv.cell)
                except (ValueError, RuntimeError) as exc:
                    project, repair = rebuild.reopen(sidecar, cv.cell, exc)
        self.adopt_technology(view, cv)
        self.add_editor(view, cv.cell, project, repair)
        if repair:
            self.say(rebuild.notice(repair, free=self.ed.free), True)

    @staticmethod
    def adopt_technology(view, cv):
        """A GDS or OASIS file does not name its technology.

        Without it KLayout offers no via to Path and picks its own colors.
        """
        if not cv.technology and not view.is_transacting() and not cv.context_path:
            name = editor.current(cv.cell).name
            if name in pya.Technology.technology_names():
                cv.technology = name

    def open_schematic(self):
        path = pya.FileDialog.get_open_file_name(editor.PROCESS.name + " schematic", "", "Xschem (*.sch)")
        if path:
            self.generate(str(path))

    def demo(self):
        tech = editor.PROCESS
        if not tech.demo_schematic:
            raise ValueError("Choose a schematic with Open .sch")
        self.generate(Path(os.environ["PDK_ROOT"]) / tech.name / tech.demo_schematic)

    def generate(self, path):
        return self.open_project(schematic.read(path))

    def guide(self):
        """The guide for new users. One that runs already comes to the front."""
        if self.tour is not None and self.tour.alive:
            return self.tour.show()
        self.tour = tour.Tour(self)
        tour.remember()

    def open_project(self, project, prepare=None):
        """A new tab with the devices of a schematic, not placed yet. ``prepare`` draws before Undo begins."""
        cv = self.window.create_layout(editor.PROCESS.name, 1)
        top = cv.layout().create_cell(project["cell"])
        cv.cell = top
        schematic.apply(top, project)
        staging.stage(top, project)
        if prepare:
            prepare(top, project)
        return self.add_editor(self.window.current_view(), top, project)

    def review(self):
        from . import eco_ui
        ed = self.require()
        if ed.parent:
            if ed.probe_bridge and ed.probe_bridge.modified:
                raise ValueError("Save the unsaved Xschem edits, then reload the review")
            # ECOs must be reviewed and committed against the owning project.
            self.scope.currentText = ed.parent.top.name
            self.switch_cell()
            if self.require() is not ed.parent:
                raise ValueError("Return to the top cell to review changes")
        self.cancel()
        if not hasattr(self, "eco"):
            self.eco = eco_ui.Dialog(self)
        self.eco.open()

    def update(self, incoming, selected_ids, renames=None):
        ed = self.require()
        if ed.parent or not ed.project:
            raise ValueError("Update the top-level schematic")
        ed.update(incoming, selected_ids, renames)
        # Refresh link may retire a dead Xschem session before the next
        # timer poll, even when the source and geometry hashes are unchanged.
        if self.job:
            self.stop_verify()
        self.bind(ed)
        pending = ed.project.get("pending", [])
        self.say(say("回路図の変更を反映しました", "Schematic updated")
                 + (say(f" · 残り {len(pending)} 件", f" · {len(pending)} pending") if pending else ""))
        self.outcome = ed, ed.revision, self.status.text

    def probe_prefix(self, ed):
        if not ed.parent:
            return ""
        item = self.context.current()
        if item and all(item.blocks) and ed.probe_bridge:
            prefix = "/".join(block["name"] for block in item.blocks)
            if ed.probe_bridge.scopes.get(prefix) == ed.top.name:
                return prefix + "/"
        return None

    def send_net(self, ed, name):
        if ed.probe_bridge:
            prefix = self.probe_prefix(ed)
            if prefix is not None:
                ed.probe_bridge.highlight(name, prefix)

    def launch(self):
        active = self.require()
        ed = active.parent or active
        if not ed.project:
            raise ValueError(self.no_schematic())
        if not ed.bridge:
            ed.bridge = schematic.Bridge(ed.project)
        ed.bridge.launch()
        self.say("Xschem linked · Probe a net in either window")

    def export(self):
        ed = self.whole()
        ed.fresh(allow_repair=ed.free)
        path = pya.FileDialog.get_save_file_name("Export layout", ed.top.name + ".gds",
                                                 "Stream files (*.gds *.oas)")
        if path:
            self.save(str(path))

    def save(self, path):
        ed = self.require()
        streams.export(ed, path)
        self.on_save.saved(ed)
        others = streams.left_out(ed)
        note = say(f" · {'、'.join(others)} は入っていません。残すには ファイル > 保存 を使ってください",
                   f" · Without {', '.join(others)}. File > Save keeps them") if others else ""
        self.say("Saved " + str(path) + note, bool(others))

    def show_settings(self, ed):
        # Updating either control emits its settings signal synchronously.
        mode_blocked = self.mode.blockSignals(True)
        protect_blocked = self.protected.blockSignals(True)
        try:
            self.mode.currentText = ed.mode
            self.protected.checked = ed.protect
        finally:
            self.protected.blockSignals(protect_blocked)
            self.mode.blockSignals(mode_blocked)

    def view_changed(self):
        # Retire the shared dock state immediately, even inside a command.
        if self.report is not None:
            self.invalidate_report("Verification not loaded")
        self.restore.cancel()
        if self.stock_preview is not None:
            self.stock_preview.clear()
        # A nested event loop can deliver a click before the command returns.
        # Show the target policy immediately, deferring the full editor bind.
        if self.busy:
            self.view_pending = True
            root, _, _ = self.view_context(self.window.current_view())
            if root:
                self.show_settings(root)
        else:
            self.call(self.sync_view)

    def sync_view(self):
        if self.new_layouts:
            view = self.window.current_view()
            self.new_layouts = [(cv, top) for cv, top in self.new_layouts if cv.is_valid() and not top._destroyed()]
            if view and not tracking.changing(view):
                for cv, top in self.new_layouts:
                    if cv == view.active_cellview():
                        self.new_layouts.remove((cv, top))
                        self.attach_new(view, cv, top)
                        break
        active = self.active_editor(self.window.current_view())
        if active != self.ed:
            group = (self.placement.shared_group(self.ed, active.top.name)
                     if active and self.ed and active.parent is self.ed else None)
            self.bind(active)
            if group:
                self.placement.receive(group, parent=True)
        return self.ed

    def settings(self, *, mode=None, protect=None):
        # Apply explicit input before binding can dispatch more events. Never
        # queue a write against whichever editor is current when a command ends.
        if protect is not None and protect != self.protected.checked:
            return  # A nested toggle or view change superseded this signal.
        root, _, _ = self.view_context(self.window.current_view())
        if root:
            if mode is not None and root.mode != mode:
                self.clear(self.focus)
                root.mode = mode
            if protect is not None:
                root.set_protection(protect)
            if self.child and self.child.parent is root:
                self.child.mode = root.mode
                self.child.set_protection(root.protect)
            self.show_settings(root)
            self.passing.clear_frames()
            self.say(root.mode if root.protect else "Native edits are unprotected", not root.protect,
                     short="" if root.protect else None)
        if self.busy:
            self.view_pending = True
        else:
            self.call(self.sync_view)

    def invalidate_report(self, text, *, hide=True):
        """``hide`` closes the list. While a check runs it stays, with what the editor knows by itself."""
        # Findings is modeless and may outlive a verification or layout.
        self.report = self.owner = None
        if self.report_status:
            self.say("")
        self.unrefreshed_report = None
        self.report_files = ()
        self.results.text = text
        if hasattr(self, "findings") and self.findings.report is not None:
            self.findings.clear(hide=hide)

    def count_issues(self):
        if hasattr(self, "findings"):
            self.findings.count_local()

    def _current_rows(self, ed):
        # Editor.refresh replaces both lists, even when every row keeps its
        # number and net but the marker or component count changes.
        return self._listed_issues is ed.issues and self._listed_notices is ed.notices

    def _list_local(self, ed):
        self.issues.clear()
        self._listed_issues, self._listed_notices = ed.issues, ed.notices
        self.listed = ed.issues + ed.notices
        for v in self.listed:
            self.issues.addItem(self.fault_text(v))
        self.count_issues()
        if self.report is None:
            extra, changed, loose = (sum(v.rule == rule for v in ed.notices)
                                     for rule in ("EXTRA", "CHANGED", unconnected.RULE))
            self.results.text = (f"{len(ed.issues)} local issues"
                                 + (f" · {extra} extra devices" if extra else "")
                                 + (f" · {changed} changed devices" if changed else "")
                                 + (f" · {loose} unconnected" if loose else "")
                                 + " · Full DRC and LVS pending")

    def refresh(self, *, for_display=False):
        ed = self.require()
        self.invalidate_report("Verification incomplete")
        rebuild.remember(ed)
        # Undo and Redo bring back what was there. Only an edit makes something new.
        edited = ed.passed and ed._history_state is None
        known = open_edits.troubles(ed) if edited else None
        prior, drawn = ed.surveyed, ed.drawn
        if edited:
            # KLayout reports a change of the dock again later. It is still the same edit.
            if self.known[:2] == (ed, ed.edits):
                known, prior, drawn = self.known[2:]
            self.known = ed, ed.edits, known, prior, drawn
        ed.refresh(for_display=for_display)
        self._list_local(ed)
        names = set(a.net for a in ed.base.anchors)
        if ed.project:
            names.update(schematic.nets(ed.project))
        chosen = self.net.currentText
        self.net.clear()
        self.net.addItems(sorted(names))
        if chosen in names or not ed.project:
            self.net.currentText = chosen
        self.context.refresh(ed)
        self.placement.update_rows()
        self.paint()
        self.passing.edited(ed, known, prior, drawn)

    def verify(self, kind):
        """The buttons DRC and LVS. The one that runs stops it."""
        if self.job:
            return self.stop_verify()
        ed = self.whole()
        if kind.reads_schematic and not ed.project:
            raise ValueError(self.no_schematic())
        self._begin(ed, kind)

    def submit(self):
        """The later checks of the shuttle. A chip without a schematic gets all of them except LVS."""
        if self.job:
            return self.stop_verify()
        self._begin(self.whole(), submission.Job)

    def _begin(self, ed, kind):
        self.ready(ed, kind)
        folder = self.verify_folders.get(ed) or pya.FileDialog.get_existing_dir(
            f"Save {editor.PROCESS.name} reports", str(Path.home()))
        if folder:
            self.run_verify(str(folder), kind)
            self.job.present = True

    @staticmethod
    def ready(ed, kind):
        """A damaged layout is what the explained result is for. DRC alone also takes any schematic."""
        if kind.reads_schematic:
            ed.fresh(allow_repair=True)
        else:
            ed.sync_project()

    @staticmethod
    def still(ed, report):
        """Raise unless the design can still be the one of this report. The caller compares the layout."""
        if verify.reads_schematic(report) or not ed.project:
            ed.fresh(allow_repair=not report["lvs_match"])
        else:
            ed.sync_project()

    @property
    def job(self):
        return self.jobs.get(self.ed)

    def update_progress(self):
        self.can_restart = self.restore.worker is None and self.ed in self.verify_folders
        root = self.ed and (self.ed.parent or self.ed)
        note = self.verify_notes.get(root, "")
        job = self.jobs.get(root)
        running = job and not (note and root is not self.ed)
        self.progress.text = job.progress() if running else note or self.on_save.progress(root)
        if not running and root not in self.on_save.runs:
            self.bottom.note(self.progress.text)
        self.toolbar.show()
        self.bottom.show()
        if hasattr(self, "findings"):
            self.findings.heads()

    def shutdown_verification(self, *_):
        # Views may already be gone. Retire ownership before reaping and
        # do not let an error on one process strand the remaining children.
        jobs = tuple(self.jobs.values())
        self.jobs.clear()
        self.on_save.shutdown()
        for job in jobs:
            try:
                job.cancel()
            except OSError:
                traceback.print_exc()

    def _verification_ready(self):
        """Look only for finished children between regular checks of the editor."""
        if self.busy:
            return
        pending = [job for job in self.jobs.values() if isinstance(job, verify.Job) and not job.result]
        if not pending:
            self.verification_timer.stop()
        elif self.timer.isActive() and any(job.ready() for job in pending):
            view = self.window.current_view()
            if view and view.is_transacting():
                return  # The regular timer still enforces timeouts during edits.
            self.call(self.tick)

    def forget_verification(self, ed):
        if self.restore.worker and self.restore.worker.owner is ed:
            self.restore.cancel()
        job = self.jobs.pop(ed, None)
        if job:
            job.cancel()
        self.verify_folders.pop(ed, None)
        self.verify_kinds.pop(ed, None)
        self.verify_notes.pop(ed, None)
        self.on_save.forget(ed)

    def stop_verify(self):
        ed = self.require()
        job = self.jobs.pop(ed, None)
        if not job:
            raise ValueError("No verification running for this design")
        job.cancel()
        self.withdraw(ed, "Verification cancelled · no result")
        self.say(f"Cancelled {job.progress()} · incomplete files in {job.directory}")
        self.update_progress()

    def withdraw(self, ed, text):
        """A run ends without a result. The other check that it left on display stays if it still holds."""
        if not self.holds(ed):
            self.invalidate_report(text, hide=False)

    def holds(self, ed):
        """Whether the report on display is about this very layout, and its files are as they were."""
        report = self.report
        if report is None or self.owner is not ed:
            return False
        try:
            self.still(ed, report)
            return (verify.same_source(ed.project, report) and verify.revision(ed.top) == report["layout_sha256"]
                    and submission.current_for(ed, report) and self.file_versions(report) == self.report_files)
        except (ValueError, RuntimeError, OSError):
            return False

    def restart_verify(self):
        ed = self.require()
        folder = self.verify_folders.get(ed)
        if not folder:
            raise ValueError("Choose a report folder with DRC or LVS first")
        if self.job:
            self.stop_verify()
        self.run_verify(folder, self.verify_kinds.get(ed, verify.Job))
        self.job.present = True

    def run_verify(self, folder, kind=None):
        if self.restore.worker:
            raise ValueError("Stop checking saved results first")
        ed = self.whole()
        if self.job:
            raise ValueError("A verification is already running")
        if ed.view.is_transacting():
            raise ValueError("Finish the edit before starting verification")
        kind = kind or verify.Job
        # DRC alone leaves the last LVS as it is, and the other way round. Not one from Open saved results.
        rest = None
        if self.report_seconds is not None and verify.completes(kind, self.report) and self.holds(ed):
            rest = verify.rest(kind, self.report)
        if rest is None:
            self.invalidate_report("Verification incomplete", hide=False)
        self.ready(ed, kind)
        if kind is submission.Job:
            job = kind(ed.top, ed.project, folder, chip_reference.beside(ed))
        else:
            job = kind(ed.top, ed.project, folder, defer=True)
            self.verification_timer.start(SOON)
        self.verify_kinds[ed] = kind
        self.jobs[ed] = job
        self.verify_folders[ed] = job.directory.parent
        self.verify_notes.pop(ed, None)
        self.other_half = rest and (ed, rest, self.file_versions(rest), self.report_seconds)
        if rest and rest != self.report:
            self.report, self.report_files = rest, self.other_half[2]
            self.results.text = verify.headline(rest)
            self.follow_findings()
        self.update_progress()
        self.say(f"Verifying {job.cell} · {job.directory}", short="")

    def check_job(self):
        # Poll background tabs too. Never install their reports in this tab.
        for ed, job in list(self.jobs.items()):
            try:
                if ed.bridge and ed.bridge.disconnected:
                    del self.jobs[ed]
                    job.cancel()
                    if ed is self.ed:
                        self.invalidate_report(say("Xschem が閉じられました · Update で確かめる",
                                                   "Xschem disconnected · review saved schematic with Update"))
                    continue
                if ed.view.is_transacting():
                    job.check_deadline()
                    continue
                self.poll_verification(ed, job)
            except Exception as exc:
                if self.jobs.get(ed) is not job:
                    continue
                del self.jobs[ed]
                job.cancel()
                if ed is self.ed:
                    self.withdraw(ed, "Outdated or failed · rerun DRC and LVS")
                    self.update_progress()
                    raise
                self.verify_notes[ed] = f"Verification failed · {exc}"
        self.update_progress()

    def poll_verification(self, ed, job):
        if isinstance(job, verify.Job) and not job.result and not job.ready():
            return
        project = json.loads(job.manifest.read_text(encoding="utf-8"))["project"] if job.reads_schematic else ed.project

        def validate(report=None):
            if self.jobs.get(ed) is not job:
                raise ValueError("Verification superseded")
            if report:  # Never publish a match for a device that the editor finds damaged.
                self.still(ed, report)
            else:
                self.ready(ed, job)
            if verify.revision(ed.top) != job.layout_hash or ed.project != project:
                raise ValueError(f"Layout or schematic changed during verification. Rerun in {job.directory.parent}")

        report = job.poll(validate)
        if report is None or self.jobs.get(ed) is not job:
            return
        if self.ed is not ed or ed.view != self.window.current_view():
            if "submission" in report or len(job.checks) == 1:  # Not among the saved results. Publish when this design is shown.
                self.verify_notes[ed] = say("検査が終わりました", "Check finished")
                return
            if self.ed and self.ed.parent is ed:  # The same tab, inside one of its cells.
                from .save_verify import finished_note
                self.verify_notes[ed] = finished_note(ed)
                return
            del self.jobs[ed]
            self.verify_notes[ed] = f"Finished in background · open saved results in {job.directory}"
            return
        self.report_seconds = time.monotonic() - job.started
        joined = self.joined(ed, report)
        self.publish(ed, joined, project, validate)
        if joined is not report:
            self.verify_kinds[ed] = verify.Job
        del self.jobs[ed]
        self.verify_notes.pop(ed, None)
        both = joined["drc_count"] is not None and joined["lvs_match"] is not None
        self.on_save.finished(ed, self.report_seconds if both else None)
        bad = bool(report["port_error"])
        self.say(report["port_error"] or report["directory"], bad, report=True, short=None if bad else "")
        if not self.follow_findings() and job.present and (
                report["drc_count"] or report["lvs_match"] is False or "submission" in report):
            self.show_findings()

    def joined(self, ed, report):
        """With the other check from before, if that one is about this very layout and its files are as they were."""
        half, self.other_half = self.other_half, None
        if half is None or half[0] is not ed:
            return report
        _, other, files, seconds = half
        try:
            whole = verify.join(other, report)
            self.still(ed, whole)
            if verify.same_source(ed.project, whole) and self.file_versions(other) == files:
                self.report_seconds += seconds
                return whole
        except (ValueError, RuntimeError, OSError):
            pass
        return report

    def publish(self, ed, report, project, validate):
        """Install a finished report, after the last checks that it is still about this design."""
        self.require()
        generation = ed.geometry_generation
        versions = self.file_versions(report)
        validate(report)
        # Live jobs have no worker stamp. Bind the initial snapshot to the
        # hashes the job actually verified before relying on it for display.
        for group in ("input_sha256", "report_sha256"):
            for path, digest in report[group].items():
                if verify.digest(path) != digest:
                    raise ValueError("Verification files changed before publication")
        self.check_publication(ed, report, versions, generation, project)
        self.owner = ed
        self.report = report
        self._report_generation = generation
        self.report_files = versions
        if ed.dirty and not report["lvs_match"]:
            self.unrefreshed_report = (ed, ed.geometry_generation)
        text = verify.headline(report)
        if "submission" in report:
            text = explain_submission.headline(report).format(report["drc_count"], verify.signoff.summary(report))
        self.results.text = text + unconnected.summary(ed, report)

    def check_publication(self, ed, report, versions, generation, project):
        # Run after cleanup, layout serialization and other callbacks that
        # can change files or switch tabs. Do not publish on a later tick.
        # The caller's freshness check precedes its revision() call, which
        # can run Qt events. Recheck the schematic after it, then the files.
        from .strict_audit import file_versions
        if (self.require() is not ed or ed.view.is_transacting()
                or ed.geometry_generation != generation):
            raise ValueError("Design changed before publication")
        try:
            self.still(ed, report)
        except ValueError as exc:
            raise ValueError(f"Schematic changed before publication · {exc}") from exc
        if (ed.project != project or not verify.same_source(ed.project, report)
                or ed.project and verify.reads_schematic(report) and schematic.stale(ed.project)):
            raise ValueError("Schematic changed before publication")
        if (any(os.path.lexists(Path(report["directory"]) / name) for name in (".incomplete", submission.MARKER))
                or not submission.current_for(ed, report) or file_versions(report) != versions):
            raise ValueError("Verification files changed before publication")
        if self.require() is not ed or ed.geometry_generation != generation:
            raise ValueError("Design changed before publication")

    @staticmethod
    def file_versions(report):
        from .strict_audit import file_versions
        return file_versions(report)

    def show_findings(self):
        from . import reports
        if not hasattr(self, "findings"):
            self.findings = reports.Dialog(self)
        self.findings.open()

    def follow_findings(self):
        """An open list takes the new report without closing, so the canvas keeps its size."""
        if not hasattr(self, "findings") or self.findings.dialog.isHidden():
            return False
        self.findings.open(again=True)
        return True

    @staticmethod
    def _focus_context(ed):
        return ed.base, ed.revision, id(ed.project), ed.parent and ed.parent.base

    def remember_rejection(self, root, marker):
        self.rejection = self.native or self.ed, root.geometry_generation, marker, root.view.mode_name()
        self.rejection_notice = self.status.text
        self.passing.refuse(self.notice.text)

    def end_refusal(self, short):
        """The pointer went on, or the time is over."""
        if self.rejection:
            owner, generation, marker, mode = self.rejection
            self.rejection = None
            if len(self.focus) == 1 and self.focus[0] is marker:
                self.clear(self.focus)
        if self.rejection_notice == self.status.text:
            native = self.native if self.native and not self.native.top._destroyed() else None
            self.say("Native · " + native.top.name if native else
                     self.idle_text() if self.ed else "", native=bool(native), short="")
        elif short and self.notice.text == short:
            self.say(self.status.text, short="")

    @staticmethod
    def warns(ed):
        """Only Notify, which stops no drawing, tells of a violation before the click."""
        return ed.mode == "Notify"

    def expire_rejection(self, root, scope):
        if not self.rejection:
            return
        # Another tool is a new action. The old arrows would point at a shape that is not there.
        owner, generation, marker, mode = self.rejection
        if (owner == (scope or self.ed) and root and generation == root.geometry_generation
                and mode == root.view.mode_name()):
            return
        self.rejection = None
        self.passing.end_refusal()
        # A probe or verification can replace either independently. Native
        # Descend has no active editor to clear the marker during refresh.
        if len(self.focus) == 1 and self.focus[0] is marker:
            self.clear(self.focus)
        if self.rejection_notice == self.status.text:
            if scope:
                self.say("Native · " + scope.top.name, native=True)
            else:
                self.say(self.idle_text() if self.ed else "", short="")

    def present_rejection(self, ed, *, immediate=None):
        if ed.parent and ed.parent.rejected:
            saved = ed.parent.native_fault
            contact = ed.parent.guard.child_contact
            if contact and contact.cell_index == ed.top.cell_index():
                ed.last_fault = contact.local
            elif saved and saved[0].top == ed.top:
                ed.last_fault = saved[1]
            else:
                ed.last_fault = None
            if ed.last_fault:
                ed.rejected = ed.last_fault.message
            else:
                fault = ed.parent.last_fault
                ed.rejected = ed.parent.top.name + " · " + ed.parent.rejected + self.location(ed.parent, fault)
            ed.parent.native_fault = ed.parent.last_fault = None
            ed.parent.rejected = ""
        if immediate is not None:
            # Already localized to this editor. Supersede any older parent
            # rejection waiting for the next timer interval.
            ed.last_fault = immediate
            ed.rejected = immediate.message
        marker = None
        if ed.rejected:
            fault = ed.last_fault
            self.say("Rejected · " + ed.rejected + self.location(ed, fault), True, short=feedback.short(fault))
            if fault and not fault.box.empty():
                self.clear(self.focus)
                self.mark_fault(self.focus, fault)
                marker = self.focus[-1]
                if immediate is not None and ed.dirty:
                    # This focus is newer than a pending refresh. A later
                    # change, even Undo + Redo, invalidates the hint.
                    ed.pending_focus = self._focus_context(ed)
            self.remember_rejection(ed.parent or ed, marker)
            ed.last_fault = None
            ed.rejected = ""
        return marker

    def sync_native(self, view):
        root = next((e for e in self.editors if e.view == view), None)
        scope = child_context.native(root) if root else None
        self.expire_rejection(root, scope)
        if scope != self.native:
            self.clear(self.focus)
            # Both the active-cell notice and the rejection belong to
            # this scope. Leave later messages from other actions alone.
            if self.native_notice == self.status.text or (self.native is None and scope):
                self.say("Native · " + scope.top.name if scope else "", native=bool(scope))
            self.native = scope
        # Ascend can beat the timer that publishes a rollback. Never
        # redraw a pending child marker on the next cell or occurrence.
        if root and root.native_fault and root.native_fault[0] != child_context.native(root, definition=True):
            root.last_fault = root.native_fault = None
            root.rejected = ""
        if scope and root.rejected:
            saved = root.native_fault
            fault = saved[1] if saved else None
            self.say("Rejected · " + (fault.message if fault else root.rejected)
                     + self.location(root, fault), True, native=True, short=feedback.short(fault))
            self.clear(self.focus)
            if fault and not fault.box.empty():
                feedback.fault(root, self.focus, fault, RED)
            self.remember_rejection(root, self.focus[-1] if self.focus else None)
            root.last_fault = root.native_fault = None
            root.rejected = ""
        return scope

    def refresh_dirty(self, ed):
        """Publish an outstanding extraction before drawing input or on the dock tick."""
        # A missing port can prevent local extraction. Keep the failed
        # official result for this geometry only, without marking it clean.
        if not ed.dirty or self.refreshing_dirty or self.unrefreshed_report == (ed, ed.geometry_generation):
            return
        bridge = ed.probe_bridge
        self.refreshing_dirty = True
        try:
            self.invalidate_report("Layout changed · full verification pending")
            held = self.tracking.released
            self.cancel()
            if held:
                self.tracking.resume(True)  # Ctrl is still down.
            # Leave the current focus in place, including a newer probe.
            # Never recreate an earlier marker or skip report invalidation.
            if ed.pending_focus != self._focus_context(ed):
                self.clear(self.focus)
            try:
                self.refresh(for_display=True)
            finally:
                # Failed extraction exits this tick before normal polling.
                # A successful Undo can already have a fresh probe waiting.
                if ed.dirty and bridge:
                    bridge.discard_probes()
            if ed.passed and not ed.rejected and not self.placement.pickup.active:
                left = open_edits.summary(ed) if ed.free else ""
                if left:
                    self.say(left, short="")
            ed.passed = False
        finally:
            self.refreshing_dirty = False

    def retire_closed(self, view):
        # All tabs share one manager. To take the check of a closed tab off it now would cancel what is held at the pointer.
        if view and tracking.changing(view):
            return
        for ed in self.editors[:]:
            if ed.view._destroyed() or ed.top._destroyed():
                self.forget_verification(ed)
                self.editors.remove(ed)
                ed.close()
                if ed is self.ed or not self.ed:
                    self.say("", short="")  # It told of the design that is gone.

    def tick(self):
        if self.refreshing_dirty:
            return
        if self.stock_preview is not None:
            self.stock_preview.sync_cancel()
        self.recovery.tick()
        self.restore.poll()
        view = self.window.current_view()
        self.grid.tick()
        self.retire_closed(view)
        ed = self.sync_view()
        self.check_job()
        if self.path_vias is not None:
            path_vias.refresh(self)  # Hides the choices after the Path tool.
        self.on_save.tick()
        if self.placement.pickup.active:
            self.placement.pickup.poll()
        if view and tracking.changing(view):
            return
        self.sync_native(view)
        # All tabs share one manager, even when the active tab has no editor.
        # Name the tab whose check stopped the edit or history step. Never draw a background fault on this canvas.
        for other in self.editors:
            if other.view != view and other.rejected:
                self.say("Rejected · " + editor.tab_reason(other)
                         + self.location(other, other.last_fault), True)
                other.rejected = ""
                other.last_fault = None
        if not ed:
            self.net_focus.poll()
            return
        ed.sync_project()
        bridge = ed.probe_bridge
        if ed.dirty:
            self.refresh_dirty(ed)
        elif not self._current_rows(ed):
            # A command such as an aborted Swap can read the edit before
            # this tick. Publish that extraction without running it again.
            if self.report is not None and self._report_generation != ed.geometry_generation:
                self.invalidate_report("Layout changed · full verification pending")
            self._list_local(ed)
        self.net_focus.poll()
        if self.outcome:
            owner, revision, text = self.outcome
            if ed is owner and ed.revision != revision:  # Undo took the update back.
                self.outcome = None
                if self.status.text == text:
                    self.say(self.idle_text(), short="")
        self.present_rejection(ed)
        if ed.kept_selection is not None and kept_selection.restore(ed):
            self.selection_changed()
        # Consume without replay while drawing or while extraction is stale.
        # Preserve the current viewport, selection and Findings marker.
        if bridge and (ed.dirty or self.placement.pickup.active):
            bridge.discard_probes()
        elif bridge:
            prefix = self.probe_prefix(ed)
            name = bridge.poll(prefix)
            term = bridge.poll_terminal(prefix)
            inst = bridge.poll_instance(prefix)
            group = bridge.poll_instances()
            if name is not None or term or inst:
                self.placement.clear_group()
            if name is not None:
                self.net.currentText = name
                self.show_net(send=False)
            if term:
                self.show_instance(term)
            if inst:
                self.paint()
                from . import probe
                probe.focus(self, inst, instance=True)
            if group is not None:
                self.placement.receive(group, parent=not ed.bridge)
        if self.report:
            try:
                unchanged = (self.file_versions(self.report) == self.report_files
                             and submission.current_for(ed, self.report))
            except OSError:
                unchanged = False
            if not unchanged:
                self.invalidate_report("Files changed · rerun DRC and LVS")
        owner = ed.parent or ed
        if owner.project and owner.project.get("pending"):
            self.outdated(say("反映していない回路図の変更あり · Update で確かめる",
                              "Schematic changes pending · review Update"))
        if bridge and bridge.disconnected:
            self.outdated(say("Xschem が閉じられました · Update で確かめる",
                              "Xschem disconnected · review saved schematic with Update"))
        elif owner.project and (schematic.stale(owner.project) or (bridge and bridge.modified)):
            gone = schematic.missing(owner.project)
            self.outdated(say(f"回路図 {gone.name} がありません · 元の場所に戻す",
                              f"Schematic {gone.name} is missing · put it back") if gone else
                          say("回路図が変わっています · Update で反映する",
                              "Schematic changed · save and update"))

    def outdated(self, text):
        """The schematic is not the one of the layout. DRC alone does not depend on it."""
        self.bottom.note(text)
        if self.report is None or verify.reads_schematic(self.report):
            self.invalidate_report(text)

    @staticmethod
    def fault_text(fault):
        return fault.message if fault.message.startswith(fault.rule + " ") else fault.rule + "  " + fault.message

    @staticmethod
    def location(ed, fault):
        if not fault or fault.box.empty():
            return ""
        pt = fault.box.center().to_dtype(ed.dbu)
        return f" · {fault.layer} ({pt.x:.12g}, {pt.y:.12g}) µm"

    def clear(self, items):
        if items is self.lines:
            self.flights = []
            self._flight_source = None
        while items:
            marker = items.pop()
            if not marker._destroyed():
                marker._destroy()

    def mark(self, items, shape, color, width=2, fill=False):
        m = pya.Marker(self.ed.view)
        m.color = color
        m.line_width = width
        m.dither_pattern = 3 if fill else 1
        m.set(shape.to_dtype(self.ed.dbu))
        items.append(m)
        return m

    def mark_fault(self, items, fault, color=RED, others=()):
        if fault.box.empty():
            return
        feedback.fault(self.ed, items, fault, color, others=others)

    def fly(self, net, edge, shape):
        """``edge`` is the gap between the metal, ``shape`` what to draw for it in µm."""
        self.lines.append(ratsnest.Line(self.ed.view, shape, self.level(net)))
        self.flights.append((net, edge, self.lines[-1]))

    def level(self, net):
        if net in self.active or net in self.net_focus.nets or net == self.shown:
            return ratsnest.LIT
        return ratsnest.BACK if self.dimmed or self.active or self.net_focus.nets else ratsnest.REST

    def emphasize(self, nets=(), dim=False):
        """Bring out the open connections of these nets, or treat all alike again."""
        self.active, self.dimmed = frozenset(nets), dim
        self.relight()

    def relight(self):
        for net, _, line in self.flights:
            if not line._destroyed():
                line.level = self.level(net)

    def _flight_lines(self, *_):
        """Replace only flight lines. Keep a selected net's highlighting, even while the lines are off."""
        if self.flights:
            for _, _, line in self.flights:
                line._destroy()
            self.lines[:] = [m for m in self.lines if not m._destroyed()]
            self.flights = []
        e = self.ed
        if (self.lines_on.checked and self._flight_source and e and not e.dirty
                and self._flight_source[0] is e.base and not e.view._destroyed()
                and e.view == self.window.current_view()):
            for net, a, b, shape in self._flight_source[1].flights(self.shown or None):
                self.fly(net, pya.Edge(a, b), shape.to_dtype(e.dbu))
        if self.stock_preview is not None:
            self.stock_preview.repaint_flights()

    def paint(self, name="", *, linked=None):
        e = self.ed
        if not e or e.dirty:
            self.clear(self.lines)
            return
        self.clear(self.lines)
        self.shown = name
        state = linked or e.base
        self._flight_source = e.base, state
        self._flight_lines()
        if name:
            for layer in self.tech.routing:
                for poly in state.region(name, layer).each():
                    self.mark(self.lines, poly, BLUE, 2)
            for a in state.anchors:
                if a.net == name and a.label != "wire":
                    self.mark(self.lines, pya.Box(a.point, a.point).enlarged(e.base.grid * 15), TEAL, 3)

    def show_net(self, *, send=True):
        ed = self.require()
        if ed.dirty:
            raise ValueError("Refresh or repair the layout before probing")
        name = self.net.currentText
        self.clear(self.focus)
        from .probe_targets import LinkedNet
        linked = LinkedNet(ed, name) if ed.project and name in schematic.nets(ed.project) else None
        self.paint(name, linked=linked)
        if send:
            self.send_net(ed, name)
        state = linked or ed.base
        box = pya.Box()
        if name:
            for layer in self.tech.routing:
                box += state.region(name, layer).bbox()
        for a in state.anchors:
            if a.net == name:
                box += a.point
        if not box.empty():
            ed.view.zoom_box(box.to_dtype(ed.dbu).enlarged(8))
            self.say("Probe · " + name)

    def selection_changed(self, *_):
        from . import probe
        if self.port_selection.busy:
            return  # Our own completion of this very selection.
        self.call(self.port_selection.complete, self.ed)
        if hasattr(self, "stock_selection"):
            self.stock_selection()
        self.call(probe.selection, self)

    def show_instance(self, name):
        from . import probe
        ed = self.require()
        # A refused move can follow a commit before the dock timer runs.
        # Refresh the matching pending display before a new explicit probe.
        if ed.dirty and ed.pending_focus == self._focus_context(ed) and not ed.view.is_transacting():
            self.refresh(for_display=True)
        probe.focus(self, name)

    def locate(self):
        ed = self.require()
        # A gesture may already have settled the geometry while the old rows are
        # still on screen. The next refresh can give this row to another issue.
        if ed.dirty or not self._current_rows(ed):
            return
        row = self.issues.currentRow
        if 0 <= row < len(self.listed):
            issue = self.listed[row]
            self.clear(self.focus)
            if not issue.box.empty():
                ed.view.zoom_box(issue.box.to_dtype(ed.dbu).enlarged(8))
                self.mark_fault(self.focus, issue)
            hint = " · Select an editable edge with Partial" if issue.edges else ""
            self.say(self.fault_text(issue) + self.location(ed, issue) + hint + " · Full check: DRC and LVS",
                     short=feedback.short(issue))
            if issue.nets:
                self.net.currentText = issue.nets[0]
                self.send_net(ed, issue.nets[0])

    def cancel(self):
        self.tracking.reset()
        if self.ed:
            self.paint()

    def keep_changed(self, checked):
        for ed in (*self.editors, self.child):
            if ed is not None:
                ed.keep_connected = checked


def select_whole_devices():
    """A click takes the whole device, not one mask inside it.

    Set once, also over an older settings file. Afterwards the choice in
    KLayout's setup (Selection, top level only) belongs to the user.
    """
    app = pya.Application.instance()
    if app.get_config("penguin-whole-devices") != "set":
        app.set_config("edit-top-level-selection", "true")
        app.set_config("penguin-whole-devices", "set")


def install():
    global panel, factory
    if factory is None:
        factory = Factory()
        panel = Panel(pya.MainWindow.instance())
        select_whole_devices()
        keys.install()
