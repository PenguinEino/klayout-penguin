# SPDX-License-Identifier: GPL-3.0-or-later
"""Previews and preflight for KLayout's built-in interactive editor.

EditorHooks supplies temporary shapes, not durable database objects. Copy the
geometry during the callback. Guard.validate remains the authority at commit.
"""
import weakref

import pya

from . import (device_edit, editor, feedback, native_snap, partial_band, paste_ghost, paste_snap, path_trials, path_vias,
               box_keepout, path_keepout, path_start, path_walk, polygon_keepout, path_width, schematic, stock_candidate, stock_via, ui)
from . import ahead, move_guides, net_guides, placeable_ui
from . import snap_pick, twisted, unconnected, wording
from .snap_contacts import contacts as _path_contacts, preserves as _keeps_contacts
from .tech import Violation
from .wording import pick

hooks = None


def _off_grid(path, pitch):
    """Can no straight wire through these points be on the grid? An odd width has its center between two steps."""
    odd = path.width % (2 * pitch) == pitch
    return path.width % pitch or any(v % pitch and not (odd and 2 * v % pitch == 0)
                                     for p in path.each_point() for v in (p.x, p.y))


def _incomplete(polygon):
    # During drawing, KLayout supplies an uncompressed hull even for the
    # first edge. Merging such a horizontal segment in Region.area() can
    # trap in native code. Keep every non-collinear hull for the real check,
    # including self-crossings whose signed areas happen to cancel out.
    if polygon.num_points_hull() < 3:
        return True
    points = polygon.each_point_hull()
    a = next(points)
    b = next((p for p in points if p != a), None)
    return b is None or all((p.x - a.x) * (b.y - a.y) == (p.y - a.y) * (b.x - a.x)
                            for p in points)


def _repeated_tip(shown, actual, polygon):
    """Compare two detached paths. Leave the native record alone."""
    # Return at the last click may append exactly one copy of the tip.
    # Compare the entire spine, width, extensions and cap style on a detached
    # value, then also check the actual outline used by the native writer.
    if shown[0] != "path" or actual[0] != "path":
        return False
    path = actual[1]
    if path.num_points() < 3 or path.num_points() != shown[1].num_points() + 1:
        return False
    points = list(path.each_point())
    if points[-1] != points[-2] or points[-2] == points[-3]:
        return False
    path.points = points[:-1]
    return path == shown[1] and polygon == path.polygon()


def _same_add(ed, layer, shown, shape):
    """May this confirmed addition skip the preliminary replay?"""
    actual = stock_candidate.shape_value(shape)
    exact = shown == actual
    if not exact and not _repeated_tip(shown, actual, shape.polygon):
        return False
    base = ed.base
    if not base.matches(ed.top, editor.anchors(ed.top, None), identities=True):
        return False
    if exact:
        return True
    # Retain the detached replay for crossings, changes to devices and
    # anything that could join two islands, including unnamed conductors.
    region = pya.Region(shape.polygon)
    if twisted.faults(layer, region) or base.unknown_labels or not base.off_devices(layer, region):
        return False
    hits = _path_contacts(base, layer, region)
    if len(hits) > 1:
        return False
    for cluster, owners, *_ in hits:
        if cluster is None or len(owners) > 1 or not base.off_device(cluster):
            return False
    return not _check(ed, base, layer, region)[0]


def _check(ed, work, layer, region, *, trial=False):
    # Stock tools insert untagged shapes. The dock's selected net is NOT
    # stamped onto them. Only electrical contact can supply their ownership.
    if region.is_empty() or region.area() == 0:
        return [], f"{layer} · incomplete shape"
    if layer not in work.rules:
        if layer in work.layers:
            faults, note = device_edit.check(work, layer, region, ed.mode != "Post Edit")
            return device_edit.unconfirmed(ed, faults), note
        return [], f"{layer} · check at commit only"
    work = work.whole.joined_by({layer: region})
    nets = set()
    for _, _, owners in work._touches(layer, region):
        nets.update(owners)
    for a in work._missing:
        if (a.layer == layer and any(poly.inside(a.point) for poly in region.each())
                and not (a.other and nets & {a.net, a.other})):
            nets.add(a.net)
    if not nets and unconnected.candidate(work, layer, region):
        return unconnected.check(ed, work, layer, region, trial)
    if not nets:
        faults = [Violation("UNKNOWN", f"No net on this {layer} candidate · connect before finishing",
                            layer, region.bbox())]
        if ed.mode != "Post Edit" and region.strange_polygon_check().is_empty():
            faults.extend(device_edit.pending(work, layer, work.local_drc({layer: region})))
        return faults, ""
    # Pick a deterministic reference when shorted. check() locates the
    # conflicting contact(s), including adjacent layers and point contacts.
    net = min(nets)
    adds = {layer: region}
    drc = ed.mode != "Post Edit"
    faults = work.check(net, adds, drc, provisional=trial, drawing=True)
    faults = device_edit.pending(work, layer, device_edit.unconfirmed(ed, faults))
    if not trial and not any(f.blocking for f in faults):
        from . import occurrences
        faults.extend(occurrences.check(ed, adds, drc, net=net, native=True))
    name = " / ".join(sorted(work.names)) or net  # Two of them beside an undecided MOS
    return faults, f"{layer} · {name}" + device_edit.note(work, layer, region) if len(nets) == 1 else ""


class _PasteStart:
    """What a native paste ghost replaced, kept until the selection can return."""
    def __init__(self, cv, selected, indices, replaced):
        self.view, self.cell = cv.view(), cv.cell
        self.revision = self.cell.property(editor.REVISION)
        self.cells = self.cell.layout().cells()
        self.paths = self.view.object_selection if selected else []
        self.objects = [self._describe(path) for path in self.paths]
        self.ended = self.changed = self.reported = False
        self.origin = paste_ghost.Origin(self.view, indices)
        # Pasting again over a ghost starts without a selection. Keep the one
        # the first ghost replaced. KLayout itself no longer knows it.
        self.inherited = bool(not self.paths and replaced and replaced.paths
                              and replaced.view == self.view and replaced.cell == self.cell)
        if self.inherited:
            self.paths, self.objects = replaced.paths, replaced.objects

    @staticmethod
    def _describe(path):
        return path.layer, str(path.shape), [str(step.inst()) for step in path.each_inst()]

    def shown(self):
        cv = self.view.active_cellview()
        return (cv.is_valid() and not self.cell._destroyed() and cv.cell == self.cell
                and not cv.context_path)

    def selection(self):
        # An edit can reuse the slot of a deleted object. Never select
        # its replacement.
        valid = all(path.is_valid(self.view) for path in self.paths)
        return self.paths if valid and [self._describe(p) for p in self.paths] == self.objects else []


class Preview(pya.EditorHooks):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.tracking = panel.tracking
        self.native = self.ed = self.move = self.work = self.placement = None
        self._paste_ed = self._paste_baseline = None
        # Set from the first native ghost until end_paste_preview. Survives
        # clear() so the final placement check can name why it stopped.
        self._paste_live = self._paste_final = False
        # KLayout cancels a ghost before it edits the layout or switches the
        # view. Judge the result once that event is over. Escape changes
        # nothing, so a later unrelated edit or switch is never blamed.
        self._paste = self._replaced = None
        self._paste_timer = pya.QTimer()
        self._paste_timer.singleShot = True
        self._paste_timer.timeout += self._settle_paste
        # Duplicate selects the hovered object in the same event. That is
        # not a selection to return to.
        self._selecting = False
        self._select_timer = pya.QTimer()
        self._select_timer.singleShot = True
        self._select_timer.timeout += self._selected
        panel.stock_selection = self._selection_changed
        self.faults, self.markers = [], []
        self.aim = None  # Where the pointer asked to go in the current drawing.
        self.guides, self.ghosts = [], []
        self.quiet = False  # A skipped gap is no correction to compare.
        self.band = partial_band.Band(panel)
        self.follow_marks = []
        self._rest = pya.QTimer()
        self._rest.singleShot = True
        self._rest.timeout += self._rested
        self.flight = move_guides.Guides(panel)
        self.ahead = ahead.Ahead()
        self.via_marks, self._via_place = [], None
        self.via_back = None  # Where a via waited on its wire, see stock_via.
        self.via_at = None  # The kind and place of the via that a click would add.
        self.path_notice = self.path_drawn = None
        self.area = placeable_ui.Placeable(self)
        self.placed = []  # The fixed points of an orthogonal drawing. A corner after them follows the pointer.
        self.walk = path_walk.Walk(self)
        self.steer = path_keepout.Steer(self)
        self._paste_snap = paste_snap.PasteSnap(self.steer)
        self.corner, self.vertex = box_keepout.Corner(self), polygon_keepout.Vertex(self)
        self.width = path_width.PathWidth(self)
        self.start = path_start.PathStart(self)
        self.guides_net = net_guides.NetGuides(self)
        self.width_probe = self.axis_input = None
        self.guide_mode = self.guide_text = self.trial_context = None
        self.trial_work = None
        panel.stock_hover = self.hover
        panel.clear_native_snap = self._snap_changed
        panel.snap.toggled += self._snap_changed
        panel.details.toggled += self._details_changed
        self.message = self.pending = self.snapped = self.clean_add = None
        self.answers = {}
        self._batch = self._final_batch = None
        self._veto = self._veto_marker = self._veto_notice = None
        self._shape_checks = ()
        self._pending_drawing = None
        self.refusals = 0
        panel.stock_preview = self
        if not hasattr(self, "shape_cancelled"):
            # Older overlays can only observe the QAction before Cancel.
            panel.window.menu().action("edit_menu.cancel").on_triggered += self._cancel_drawing
        panel.window.on_current_view_changed += self._view_changed
        panel.timer.timeout += self._tick
        panel.mode.currentIndexChanged += self._mode_changed
        panel.protected.toggled += self.clear

    def _active(self, ed, *, move=False):
        if (ed is None or ed.internal or not ed.protect
                or ed.view._destroyed() or ed.top._destroyed()
                or ed.view != self.panel.window.current_view()):
            return False
        cv = ed.view.active_cellview()
        if not cv.is_valid() or cv.layout() != ed.top.layout():
            return False
        if cv.context_path:
            # Native Descend has no dock editor. Keep the attached root's
            # guard and coordinate space for Move only.
            return (move or self.move is not None) and cv.ctx_cell() == ed.top and ed in self.panel.editors
        return ed == self.panel.ed and cv.cell == ed.top

    def _tick(self):
        path_vias.refresh(self.panel)
        if self.via_marks and not (self._veto_notice and self.panel.status.text == self._veto_notice[1]):
            # The suggestion belongs to the visible reason.
            self.panel.clear(self.via_marks)
        if self.native and self.native != self.panel.native:
            self.clear()
        ed = self.ed or self._paste_ed
        if ed and not self._active(ed):
            self.clear()
        if self.trial_work and (self.panel.ed is None or self.trial_work[0] is not self.panel.ed.base):
            self.trial_work = None
        if self.guide_mode:
            ed = self.panel.ed
            if (not self._active(ed) or self.guide_mode != ed.view.mode_name()
                    or self.trial_context and (ed.dirty or self.trial_context !=
                                               (ed.base, path_trials.settings(ed.view)))):
                self._clear_guides()
        self.panel.call(self.start.follow)

    def _mode_changed(self, *_):
        # Re-evaluate a live rubber band after the dock has applied the mode.
        # Do not replay a pointer from another view or start a new gesture.
        drawing = (self.message and self._active(self.ed)
                   and self.ed.view.mode_name() in ("box", "path", "polygon"))
        self._erase()
        if drawing:
            self.tracking.refresh()

    def _details_changed(self, on):
        """Everything that is not needed for the click appears and goes at once."""
        self.area.switch(on)
        self.band.repaint()
        self.guides_net.repaint()
        if self.flight.lines and self._active(self.ed):
            self._fly()

    def _snap_changed(self, *_):
        # A click at the same pixel must not reuse an obsolete path and its marks.
        self.walk.key = self.steer.key = None
        # Move, Partial and Paste cache alignments across repeated queries
        # at one position. Hiding a child doesn't change the layer list.
        self._paste_snap.spacing.seen = None
        if self.move is not None:
            for spacing in (self.move.spacing, self.move.section):
                if spacing is not None:
                    spacing.seen = None
        self._clear_guides()
        self.panel.clear(self.ghosts)
        self.pending = self.snapped = None
        self.answers = {}
        if self.message and self.panel.status.text == self.message:
            self.panel.say("Move the pointer to preview", short="")

    def _clear_guides(self, *_):
        self.start.clear()
        self.panel.clear(self.guides)
        if self.guide_text and self.panel.status.text == self.guide_text:
            self.panel.say(self.panel.idle_text(), short="")
        self.guide_text = self.guide_mode = self.trial_context = None

    @staticmethod
    def _current_layer(ed):
        current = ed.view.current_layer.current()
        info = current.source_layer, current.source_datatype
        return next((k for k, v in ed.base.tech.layers.items() if v == info), None)

    def first_path_point(self, ed, point):
        """For the square at a resting pointer. Leaves guides and messages alone."""
        self.width.apply()
        layer = self._current_layer(ed)
        return self._first_point(ed, "path", layer, point)[0] if layer in ed.base.tech.routing else None

    def _first_point(self, ed, mode, layer, point):
        """Where the first click goes, what it means or None, and the snap choices. Draws nothing."""
        at = native_snap.hover_grid(ed, point)
        if not self.panel.snap.checked or not ed.snaps or self.tracking.released:
            return at, None, None
        return self._start(ed, ed.base, mode, layer, at, native_snap.pitches(ed))

    def _start(self, ed, work, mode, layer, p, steps):
        path = mode == "path"
        near = self._near(ed, layer, p, steps, wire=self._wire(ed, layer) if path else None, sides=None if path else ())
        if self.steer.covers(ed, layer):
            return self.steer.start(ed, work, layer, p, near, steps, mode)
        keeps = None
        if layer not in work.tech.routing and not self.tracking.cycling:
            from . import alignment
            keeps = alignment.keeping(ed, layer, p)
        choices = self.ordered(ed, layer, near, free=keeps)
        return *native_snap.start_point(work, layer, p, steps, choices), choices

    def _wire(self, ed, layer, width=0, anchor=None):
        """The wire of a Path for drawing_snap. Its ends mean the metal below and not the nearest edge."""
        if layer not in ed.base.tech.routing:
            return None
        width = width or self.width.on(ed, layer)
        return width, anchor, native_snap.polygon_mode(ed) != "ortho"

    def _near(self, ed, layer, p, steps, **options):
        """Everything that pulls the pointer of this motion."""
        from . import drawing_snap
        return drawing_snap.Near(ed, layer, p, steps, self.tracking.motion(p), **options)

    def ordered(self, ed, layer, near, borders=((), ()), free=None):
        """The choices with the best one first, or with the one that N and T have picked."""
        return self.tracking.order(ed, ed.view.mode_name(), layer, near.here,
                                   near.choices(borders, free, self.tracking.cycling))

    def _open(self, area):
        """Landmarks in the area that is closed to the drawing do not count. N and T still reach them."""
        if area is None or self.tracking.reference or self.tracking.cycling:
            return None
        return lambda q: not area.hits(q)

    def _landmarks(self, ed, layer, choices, at, own=None):
        """The marks of what the pointer has snapped to. On the other layers those of the first choice only."""
        if not self.tracking.released:
            from . import landmarks
            if own is None and ed.view.mode_name() in ("box", "polygon"):
                own = pya.Box(at, at)  # A corner. Its sides follow.
            wire = None
            if ed.view.mode_name() == "path":
                wire = layer, self.width.on(ed, layer), None
            everything = self.panel.details.checked and layer in ed.base.tech.routing
            landmarks.paint(ed, self.guides, choices, at, everything, own, wire)

    def _distances(self, shape):
        """Dimensions to the metal at the minimum spacing, for a shape in work."""
        ed = self.ed
        if ed.snaps and self.panel.snap.checked and not self.tracking.released and self.aim is not None:
            from . import snap_marks
            wire, pads = self.steer.drawing(), None
            if self.via_at and shape.is_path() and [*shape.path.each_point()][-1] == self.via_at[1]:
                pads = stock_via.landing(self.work or ed.base, *self.via_at)
            snap_marks.drawn(ed, self.work or ed.base, self.guides, self.layer, shape, self.aim, native_snap.pitches(ed),
                             self.steer.border() if wire else None, (self.steer if wire else self.vertex).slant(shape),
                             self.steer.result.path if wire and self.steer.result else None, pads)

    def _start_distances(self, ed, layer, at):
        """The same before the first click, for the end of the wire or the corner that would begin here."""
        mode = ed.view.mode_name()
        if layer in ed.base.tech.routing and mode in ("path", "box", "polygon"):
            from . import snap_marks
            snap_marks.started(ed, ed.base, self.guides, layer, at,
                               self.width.on(ed, layer) if mode == "path" else 0, native_snap.pitches(ed))

    def hover(self, point, buttons):
        """Passive canvas tracker. No editor session, transaction or selection."""
        if self.ed or self._paste_ed:
            return
        self._clear_guides()
        ed = self.panel.ed
        if not self._active(ed) or ed.dirty or ed.view.is_transacting():
            return
        mode = ed.view.mode_name()
        if mode not in ("path", "box", "polygon") or ed.view.get_config("combine-mode") not in ("", "add"):
            return
        try:
            self.tracking.arm()
            self.width.apply()
            it = ed.view.current_layer
            if it.at_end():
                return
            # An unused layer is only on display and has no layout index yet.
            current = it.current()
            layer = self._current_layer(ed)
            if layer not in ed.base.tech.routing:
                self.area.unjudged(ed, layer or current.source)
                if mode == "path":
                    self.start.show(ed, point)
                if layer is None or mode == "path":
                    return
            self.guide_mode = mode
            # The physical check still sees hidden metal. Do not redraw its
            # centre or width as a first point on a hidden drawing layer.
            from . import landmarks
            if not landmarks.visible(ed.view, current):
                return
            at, choice, choices = self._first_point(ed, mode, layer, point)
            kind = ""
            if choices is not None:
                self._landmarks(ed, layer, choices, at)
                self._start_distances(ed, layer, at)
                if choice:
                    kind = self.tracking.accept(choice)
            detail = [mode.title(), layer]
            if mode == "path":
                self.width.at(ed, at)
                self.start.show(ed, point, at)
                width = float(ed.view.get_config("edit-path-width"))
                half = round(width / (2 * ed.dbu))
                if half > 0 and self.panel.details.checked:
                    self.panel.mark(self.guides, pya.Box(at, at).enlarged(half), ui.TEAL, 2, True)
                detail.append(f"Width {width:g} µm")
            if mode == "path" and self.steer.covers(ed, layer):
                self.area.wait(ed, self.steer)  # The area depends on the net at the first point.
            elif layer in ed.base.tech.routing:
                self.area.hover(ed, mode, layer, float(ed.view.get_config("edit-path-width")) if mode == "path" else 0)
            if kind:
                detail.append(kind)
            if self.area.text:
                detail.append(self.area.text)
            if not self.panel.details.checked:
                self.guide_text = " · ".join(detail)
                self.panel.say(self.guide_text, short="")
            elif self.guides or layer not in ed.base.tech.routing:
                detail.append(f"({at.x*ed.dbu:g}, {at.y*ed.dbu:g}) µm")
                if mode == "path":
                    self.trial_context = ed.base, path_trials.settings(ed.view)
                    detail.append(path_trials.paint(self.panel, self.guides, ed, layer, at, width, _check))
                self.guide_text = " · ".join(detail)
                self.panel.say(self.guide_text, short="")
        except (RuntimeError, ValueError, AttributeError) as exc:
            self._clear_guides()
            self.panel.say(f"Snap guides unavailable · {exc}", True)

    def _invalidated(self, *_):
        # Geometry signals can arrive before Guard.validate, e.g. on a
        # pending paste. Discard the extraction, not the move transaction.
        self.work = None
        if hasattr(self.move, "invalidate"):
            self.move.invalidate()
        self._erase()

    def _begin(self, cv, *, move=False, paste=False):
        self.sync_cancel()
        self._pending_drawing = None
        self.clear()
        self.panel.clear(self.via_marks)
        self.panel.passing.clear_frames()
        ed = self.panel.ed
        if move and cv.is_valid() and cv.context_path:
            ed = next((e for e in self.panel.editors if e.view == self.panel.window.current_view()), None)
        if not self._active(ed, move=move) or cv != ed.view.active_cellview():
            return False
        if ed is self.panel.ed and (ed.rejected or (ed.parent and ed.parent.rejected)):
            self._veto_marker = self.panel.present_rejection(ed)
        # A command such as Duplicate may have no hover message to replace
        # the last veto. A foreign binding can have no marker at all.
        if self._veto_notice:
            owner, text = self._veto_notice
            if owner() is ed and self.panel.status.text == text:
                self.panel.say(self.panel.idle_text(), short="")
            self._veto_notice = None
        # Don't carry a rejected location into the next drag. Other focus
        # (e.g. a schematic probe in between) belongs to the user.
        if len(self.panel.focus) == 1 and self.panel.focus[0] is self._veto_marker:
            self.panel.clear(self.panel.focus)
        self._veto_marker = None
        # A floating clipboard has no editor session. The native provider
        # must still be able to ask can_defer_paste before placement.
        if paste:
            self._paste_ed = ed
        else:
            self.ed = ed
        ui.live_edit(ed, True)
        self.base = ed.base
        ed.view.on_geometry_changed += self._invalidated
        ed.view.on_cellview_changed += self.clear
        return True

    def _erase(self, *_):
        self.path_notice = self.path_drawn = None
        self.ahead.stop()
        self.area.clear()
        self.guides_net.clear()
        self.width_probe = self.axis_input = None
        self.band.clear()
        self._rest.stop()
        self.panel.clear(self.follow_marks)
        self.flight.clear()
        self._clear_guides()
        self.panel.clear(self.ghosts)
        self.panel.clear(self.markers)
        self.faults = []
        self._paste_baseline = None
        self._batch = self._final_batch = None
        if self.message and self.panel.status.text == self.message:
            self.panel.say(self.panel.idle_text(), short="")
        self.message = self.pending = self.snapped = self.clean_add = None
        self.answers = {}

    def clear(self, *_):
        self._shape_checks = ()
        self._clear_guides()
        if self.native:
            self.native = None
            self._erase()
        ed = self.ed or self._paste_ed
        if ed is None:
            return
        ui.live_edit(ed, False)
        self.ed = self._paste_ed = self.work = self.base = None
        self._veto = None
        if not ed.view._destroyed():
            ed.view.on_geometry_changed -= self._invalidated
            ed.view.on_cellview_changed -= self.clear
        self._erase()
        if self.move is not None:
            self.move.close()
        self.move = self.placement = None
        self.tracking.unfollow()

    def _show(self, faults, summary, trans=None, comparison=None, *, pending=True):
        ed = self.native.parent if self.native else (self.ed or self._paste_ed)
        self.panel.clear(self.ghosts)
        self.panel.clear(self.markers)
        grid = ed.base.process.grid_rule
        self.faults = sorted(faults, key=lambda f: (f.rule != "SHORT", not f.blocking, f.later, f.rule == grid))
        label, short = f"Native · {ed.mode}", ""
        if summary:
            label += " · " + summary
        if self.faults:
            first = self.faults[0]
            passes = ed.free and (self.move is not None or self._paste_ed is not None)  # Nothing is refused.
            def is_error(fault):
                return not passes and (fault.blocking or
                                       ed.stops_drawing and fault.rule != "OPEN" and not fault.later)

            move_blocked = getattr(self.move, "preview_blocked", None)
            blocked = is_error(first) if move_blocked is None else move_blocked
            # A refused click shows its reason in present_rejection. Nothing red follows the pointer.
            drawn = self.move is None and self._paste_ed is None
            if drawn and self.panel.warns(ed) and not first.later and first.rule != "OPEN":
                short = feedback.short(first)
                feedback.fault(ed, self.markers, first, ui.RED, trans, self.faults[1:8])
            detail = first.message if first.rule in first.message else f"{first.rule} · {first.message}"
            label += " · " + detail + self.panel.location(ed, first)
            if not passes:
                label += feedback.reason(self.panel, self.faults, ed=ed)
        else:
            blocked = False
            if comparison:
                changed = feedback.comparison(self.panel, self.ghosts, *comparison)
                label = changed + " · " + label if changed else label
            if pending:
                label += " · pending commit"
            if ed.mode == "Post Edit" and "DRC deferred" not in label:
                label += " · DRC deferred"
            if "unavailable" in label or "commit only" in label:
                label += " · Full check: DRC and LVS"
                short = wording.pick("ここは未検査", "Not checked here")
        if self.move is not None and self.band.text:
            label += " · " + self.band.text
        if self.move is None and self.guides_net.text:
            label += " · " + self.guides_net.text
        if self.move is None and self.area.text:
            label += " · " + self.area.text
        pickup = self.panel.placement.pickup
        self.message = label
        self.panel.say(label, blocked, short=short, hint=pickup.note() if pickup.active else "")

    def append(self, text):
        """Add one remark to the live message, once per message."""
        if self.message and self.panel.status.text == self.message and text not in self.message:
            self.message += " · " + text
            self.panel.amend(self.message)

    def begin_create_shapes(self, cellview, layer):
        view = self.panel.window.current_view()
        if not self._begin(cellview):
            scope = self.panel.sync_native(view)
            if (not scope or not scope.parent.protect or scope.parent.internal
                    or cellview != view.active_cellview()):
                return
            self.native = scope
            self.panel.clear(self.panel.focus)
            self.panel.say("Native · " + scope.top.name, native=True)
        if view.mode_name() not in ("box", "polygon", "path", "text") or (self.native and view.mode_name() == "text"):
            self.clear()
            return
        try:
            self.steer.touched = {}
            self.draw_index = layer.layer_index()
            info = cellview.layout().get_info(self.draw_index)
            pair = info.layer, info.datatype
            # A native Descend has no dock editor. Its layers belong to the root.
            tech = (self.native.parent if self.native else self.ed).base.tech
            labels = view.mode_name() == "text"
            table = tech.labels if labels else tech.layers
            self.layer = next((name for name, spec in table.items() if spec == pair), info.to_s())
            if labels and pair not in table.values():
                # Ordinary annotations do not name conductors.
                self.clear()
        except Exception as exc:
            self.clear()
            self.panel.say(f"Native layer preview unavailable · {exc}", True)

    def _prepare(self):
        ed = self.ed
        ed.fresh()
        if self.work is None or self.base is not ed.base:
            # Undo notifications and the 160 ms dock refresh are not
            # synchronized with the first motion in a new gesture.
            checked = ed.settle()
            self.base = ed.base
            binding = schematic.instance_name if ed.project else None
            base = self.base
            if not checked and not base.matches(ed.top, ed.anchors(), binding):
                base = ed.read()
            self.work = base

    def tie(self, points, metal=None):
        """See the layout as the drawing does that these fixed points and this fixed metal belong to, see Physical.joined.

        The last point is the pointer. What it is on belongs to the drawing too, unless that is another net.
        """
        base = self.work.whole
        self.work = base
        if not base._open or self.layer not in base.tech.routing or not points:
            return
        *fixed, pointer = points
        keys = {base._cluster(self.layer, p) for p in fixed}
        if metal is not None:
            keys.update(base._cluster(k, p.point_hull(0)) for k, p, _ in base._touches(self.layer, pya.Region(metal)))
        self.work = base.joined(keys)
        below = base._cluster(self.layer, pointer)
        if below in base._owners and not (pointed := base.joined([*keys, below])).shorted:
            self.work = pointed

    def meet(self, polygon, far):
        """Take what this shape reaches first, if all of it together is a short. Tells whether that changes anything.

        ``far`` gives the place of a region on the way of the drawing.
        """
        work, layer, region = self.work, self.layer, pya.Region(polygon)
        if not self.contradicts(polygon):
            return False
        hits = {work._cluster(k, p.point_hull(0)): pya.Region(p) for k, p, _ in work._touches(layer, region)}
        for key in sorted((key for key in hits if work._owners.get(key)), key=lambda key: far(hits[key])):
            closer = self.work.joined([key])
            if closer.shorted:
                break
            self.work = closer
        return self.work is not work

    def contradicts(self, polygon):
        """Would this shape connect what cannot be one net, whichever way round the MOS on it are?"""
        base = self.work.whole
        seen = base.joined_by({self.layer: pya.Region(polygon)})
        if not seen.shorted:
            return False
        # Metal that is shorted already goes on with one of its nets, see open_edits.
        return not base.tolerates_shorts or any(min(seen.names) not in base._owners[key] for key in seen.tied)

    def _tie_shape(self, shape):
        """The same for what the native tool shows now."""
        base = self.work.whole
        if not base._open:
            return
        routed = (self.walk if self.panel.detour.checked else self.steer).result
        if shape.is_path():
            if routed is None or routed.path != shape.path:
                points = list(shape.path.each_point())
                fixed = shape.path.dup()
                fixed.points = points[:-1]
                self.tie(points, fixed.polygon() if len(points) > 2 else None)
            return
        clicks = list(self.area.points) if self.area.tool == self.ed.view.mode_name() else []
        self.work = base
        if clicks and self.aim is not None:
            self.tie([*clicks, self.aim.to_itype(self.ed.dbu)],
                     pya.Path(clicks, 2 * base.grid).polygon() if len(clicks) > 1 else None)
            if shape.is_box() == (self.area.tool == "box") and not _incomplete(shape.polygon):
                self.meet(shape.polygon, lambda metal: min((e.distance_abs(clicks[-1]) for e in metal.edges().each()), default=0))

    def judged(self, polygon):
        """_check() of a new polygon on the active layer, once per motion.

        A motion asks for the same one again when it shows what it snapped to. The
        answers last as long as pending does, so no edit can come in between.
        """
        if polygon not in self.answers:
            self.answers[polygon.dup()] = _check(self.ed, self.work, self.layer, pya.Region(polygon))
        faults, summary = self.answers[polygon]
        return list(faults), summary

    def _path_outline(self, path):
        """Only replace off-grid outlines containing a true diagonal, and those that cover themselves."""
        if self.layer not in self.work.tech.routing or path.num_points() < 2:
            return None
        points = list(path.each_point())
        if any(a == b for a, b in zip(points, points[1:])):
            # Enter at the last click repeats that point.
            points = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
            path = path.dup()
            path.points = points
        pitch = self.work.grid
        raw = path.polygon()
        polygon, widths = raw, None
        # What does not fit the grid or the rules is refused as it is, and never replaced (#409).
        # Only changing the diagonal's geometry needs Smart snap. Folding
        # identical metal into one outline is independent of the pointer.
        if (self.panel.snap.checked and path.width >= self.work.rules[self.layer].width and not _off_grid(path, pitch)
                and any(a.x != b.x and abs(a.x - b.x) == abs(a.y - b.y) for a, b in zip(points, points[1:]))
                and any(p.x % pitch or p.y % pitch for p in raw.each_point_hull())):
            from . import path_grid
            polygon, widths = path_grid.polygon_with_widths(path, pitch, self.work.rules[self.layer].width)
        clean = twisted.untwisted(polygon)
        if clean is None and widths is None:
            return None
        polygon = clean or polygon
        region = pya.Region(polygon)
        before = _path_contacts(self.work, self.layer, pya.Region(raw))
        if before != _path_contacts(self.work, self.layer, region):
            # Keep a genuine corrected short visible and subject to the
            # ordinary commit veto. Otherwise retain the native Path.
            faults, _ = _check(self.ed, self.work, self.layer, region)
            if not any(f.rule == "SHORT" for f in faults):
                raise ValueError("correction changes electrical contacts")
        return polygon, widths or [path.width]

    def path_polygon(self, path, view_trans):
        """Native Add asks again at commit. Never reuse the last hover."""
        self.path_notice = None
        self.path_drawn = path.dup()
        self.width_probe = self.axis_input = None
        ed = self.ed
        if self._active(ed):
            self.width.wire(ed, path)
        if not self._active(ed) or not ed.snaps:
            return pya.Polygon()
        try:
            self._prepare()
            corrected = self._path_outline(path)
            if corrected:
                polygon, widths = corrected
                if widths == [path.width]:
                    return polygon  # Only the overlap with itself is gone.
                actual = "/".join(f"{width * ed.dbu:.5g}" for width in widths)
                self.path_notice = polygon.dup(), f"45° polygon · {path.width * ed.dbu:g} → {actual} µm"
                return polygon
        except (ValueError, RuntimeError) as exc:
            self.path_notice = None, f"45° grid correction unavailable · {exc}"
        return pya.Polygon()

    def path_route(self, path, view_trans):
        """Optional hook that adds the bends around an obstacle."""
        return (self.walk if self.panel.detour.checked else self.steer).route(path)

    def constrain(self, tool, target, grid, shape, view_trans):
        """Optional Penguin edt extension. Older libraries only call create_shape."""
        if tool == "polygon-fixed":  # The corners after an Undo or Redo within the drawing
            if self._active(self.ed):
                self.area.clicked("polygon", shape)
            return pya.DVector()
        if tool == "placed":  # May an orthogonal drawing move the last point? See keeps_points in edtShapeService.
            self.placed = []
            if not self._active(self.ed):
                return pya.DVector()
            self.placed = list(shape.path.each_point())
            from . import landmarks
            loose = self.ed.snaps and self.panel.snap.checked
            return pya.DVector(8 if loose else 1.5, 4) * landmarks.pixel_size(self.ed)
        if not tool.startswith(stock_via.TOOL) or self.via_at:
            self._clear_guides()  # The end of the wire has been here just before its via. Its marks are still true.
        self.via_at = None
        self.pending = self.snapped = None
        self.answers = {}
        self.corner.area = self.vertex.area = None
        ed = self.ed
        if tool != "path-width":
            self.aim = pya.DPoint(target.x, target.y)
        # The width is no correction. It follows the layer in every mode, see path_width.
        if not self._active(ed) or tool != "path-width" and not (ed.snaps and self.panel.snap.checked):
            return pya.DVector()
        try:
            if self.move is not None:
                if self.tracking.released:
                    return pya.DVector()
                if hasattr(self.move, "constrain"):
                    delta = self.move.constrain(tool, target, grid)
                    if getattr(self.move, "limits", None) and self.faults:
                        self._show(self.faults, self.move.limits)
                    if getattr(self.move, "exact", None) and not self.faults:
                        self._show([], self.move.exact)
                        self._move_guides()
                    elif getattr(self.move, "exact", None) and all(
                            f.rule in ed.base.process.completion_rules for f in self.faults):
                        # Keep a pending completion marker beside the landmark.
                        self._show(self.faults, self.move.exact)
                        self._move_guides()
                    elif not delta.x and not delta.y:
                        self._move_guides()  # Already there. No other motion follows.
                    return delta
                return pya.DVector()
            if tool in ("move", "partial"):
                return pya.DVector()  # The preview of this edit has failed. There is no shape to draw.
            self._prepare()
            if tool.startswith(stock_via.TOOL):
                if not shape.is_path() or self.tracking.released:
                    return pya.DVector()
                kind, end = tool[len(stock_via.TOOL):], self.guides[:]
                shift = stock_via.constrain(self, kind, shape.path, grid)
                if shift.x or shift.y:
                    self._clear_guides()
                elif len(self.guides) > len(end):  # There is no place for it, which is all that counts.
                    del self.guides[:len(end)]
                    self.panel.clear(end)
                *_, at = shape.path.each_point()
                self.via_at = kind, at + shift
                return view_trans * shift
            if tool == "path-width":
                self.width_probe = shape.path.dup() if shape.is_path() else None
                self.axis_input = None
                if self.layer in self.work.tech.routing:
                    least = self.work.rules[self.layer].width
                    # The minimum, and whether the width stays below it because the user wants that.
                    return pya.DVector(least * ed.dbu, self.width.on(ed, self.layer) < least)
                return pya.DVector()
            if tool.endswith("-start"):
                self.work = self.work.whole
            elif shape.is_path() or shape.is_box() or shape.is_polygon():
                self._tie_shape(shape)
            if self.tracking.released:
                return pya.DVector()
            if tool == "path-axis":
                if (self.layer not in self.work.tech.routing or not shape.is_path()
                        or shape.path.num_points() != 2):
                    return pya.DVector()
                from . import landmarks
                self.axis_input = shape.path.dup()
                a, b = shape.path.each_point()
                dx, dy = abs(a.x - b.x), abs(a.y - b.y)
                if min(dx, dy) > min(round(snap_pick.ENTER * snap_pick.pixel(ed)), max(dx, dy) // 5):
                    return pya.DVector()
                q = native_snap.aligned(b, native_snap.pitches(ed, grid))
                q = pya.Point(a.x, q.y) if dx < dy else pya.Point(q.x, a.y)
                if q == b:
                    return view_trans * q - target
                contact = self.work._cluster(self.layer, b)
                if q == a or contact is not None and contact != self.work._cluster(self.layer, q):
                    return pya.DVector()
                # path-first receives only the projected Path. Check the
                # entire swept side and both caps while raw intent is available.
                projected = shape.path.dup()
                projected.points = [a, q]
                before = _path_contacts(self.work, self.layer, pya.Region(shape.polygon))
                if before != _path_contacts(self.work, self.layer, pya.Region(projected.polygon())):
                    return pya.DVector()
                return view_trans * q - target
            if (tool.startswith("polygon") and tool != "polygon-start" and not self.tracking.reference
                    and self.tracking.cycled_point is None and view_trans == pya.CplxTrans(ed.dbu)):
                point = view_trans.inverted() * target
                stop = self.vertex.vertex(tool, shape, point, native_snap.pitches(ed, grid))
                if stop is not None:
                    at = view_trans * stop[1]
                    # The outline may still be illegal at the closing edge. A later click changes it.
                    if stop[0] is not None and self._replay_snap(shape.polygon, stop[0]):
                        self.snapped = stop[0], at, self.tracking.accept(stop[2])
                        self.quiet = True
                        self._landmarks(ed, self.layer, [stop[2]], stop[2].point)
                    return at - target
            if tool == "polygon-free":
                return pya.DVector()  # The other corrections do not know the closing corner.
            if tool.endswith("-start") or tool == "polygon-edge":
                if self.layer not in self.work.tech.layers:
                    return pya.DVector()
                point = view_trans.inverted() * target
                steps = native_snap.pitches(ed, grid)
                if tool == "polygon-edge":
                    q, choice, choices = self._first_edge(shape.box, point, steps)
                else:
                    q, choice, choices = self._start(ed, self.work, tool.partition("-")[0], self.layer, point, steps)
                if choice:
                    self.tracking.accept(choice)
                self._landmarks(ed, self.layer, choices, q)
                if tool != "polygon-edge":
                    self._start_distances(ed, self.layer, q)
                return view_trans * q - target
            try:
                corrected = self._path_outline(shape.path) if shape.is_path() else None
            except ValueError:
                # The free end can still snap onto a legal ray. The final
                # outline callback reports why a correction was unavailable.
                corrected = None
            polygon = corrected[0] if corrected else shape.polygon
            if (tool == "box" and (not shape.box.width() or not shape.box.height())
                    and not self.tracking.reference and not self.tracking.cycling):
                point = view_trans.inverted() * target
                return view_trans * self.corner.line(shape.box, point, native_snap.pitches(ed, grid)) - target
            if _incomplete(polygon):
                return pya.DVector()
            faults, summary = self.judged(polygon)
            # The drawing service sends its actual result right after this
            # callback. Reuse the check only for identical native geometry.
            mode = "any"
            if tool in ("polygon-forward", "polygon-reverse", "polygon-constrained"):
                mode, tool = tool, "polygon"
            elif tool.startswith("polygon"):
                mode = native_snap.polygon_mode(ed)
            # Preserve the original rubber band for feedback only. The width
            # probe carries the configured caps but no free endpoint.
            requested = polygon
            if shape.is_path():
                path = self.axis_input if tool == "path-first" and self.axis_input is not None else shape.path
                if self.width_probe is not None and self.width_probe.width != path.width:
                    original = self.width_probe.dup()
                    original.points = list(path.each_point())
                    path = original
                requested = path.polygon()
                self.width_probe = self.axis_input = None
            self.pending = polygon.dup(), faults, summary, requested.dup()
            if (tool in ("box", "path", "path-first", "polygon") and self.layer in self.work.tech.layers
                    and abs(view_trans.mag - ed.dbu) <= 1e-12 and not view_trans.is_mirror()
                    and view_trans.angle == 0):
                adjusted = self._drawing_snap(tool, target, grid, shape, view_trans, faults, mode)
                # All endpoint repairs were ranked and checked alongside guides.
                return adjusted if adjusted is not None else pya.DVector()
            drawing = "path" if tool == "path-first" else tool
            for delta, proposed in native_snap.suggestions(ed, self.work, self.layer, drawing, target,
                                                           grid, shape, view_trans, faults, mode):
                before = _path_contacts(self.work, self.layer, pya.Region(shape.polygon))
                if not _keeps_contacts(self.work, self.layer, before, pya.Region(proposed)):
                    continue
                if not self._replay_snap(polygon, proposed):
                    continue
                at = [view_trans.inverted() * p for p in (target, target + delta)]
                if not self.vertex.closes(tool, *at):
                    continue
                reason = faults[0].rule if self.work.process.correction_minimum(faults[0]) else "DRC"
                self.snapped = proposed, target + delta, reason
                return delta
            if not faults and tool.startswith("polygon-close") and self.layer in self.work.tech.layers:
                return self._closing_snap(tool, target, grid, shape, view_trans, mode)
        except Exception as exc:
            self.panel.say(f"Native snap unavailable · {exc}", True)
        return pya.DVector()

    def _first_edge(self, extent, point, steps):
        """As _start() for the second click of a Polygon. The direction of the edge stays."""
        ed, work, layer = self.ed, self.work, self.layer
        start = pya.Point(extent.left + extent.right - point.x, extent.bottom + extent.top - point.y)
        mode = native_snap.polygon_mode(ed)
        free = self._open(self.vertex.area)
        if layer not in work.tech.routing and not self.tracking.cycling:
            from . import alignment
            free = alignment.keeping(ed, layer, point)
        choices = [c for c in self.ordered(ed, layer, self._edge_near(point, steps, start), free=free)
                   if native_snap.polygon_first(mode, extent, point, c.point)]
        q, choice = native_snap.start_point(work, layer, point, steps, choices)
        # The common-grid fallback can also turn a diagonal.
        return (q, choice, choices) if native_snap.polygon_first(mode, extent, point, q) else (point, None, choices)

    def _edge_near(self, point, steps, last, **options):
        """What pulls the pointer of a Polygon whose last edge starts at ``last``, or at None if it moves as well."""
        from . import drawing_snap
        ed, clicks = self.ed, self.area.points if self.area.tool == "polygon" else ()
        own = [(p, "Start", 0) for p in clicks[:1] if last is None or p != last]
        if last is not None and not drawing_snap.bound(ed, last, point):
            own.append((last, None, 0))
            last = None
        return self._near(ed, self.layer, point, steps, anchor=last, own=own, **options)

    def _replay_snap(self, original, proposed, choice=None):
        ed, work, layer = self.ed, self.work, self.layer
        if not work.process.needs_snap_replay(layer, original.bbox() + proposed.bbox()):
            return True
        if ed.parent or ed.stale or work.whole is not ed.base:
            return False
        # Island ownership is checked first. At pads also retain each
        # individual landing, even when several share a net or cluster.
        before = native_snap.contacts(work, layer, pya.Region(original))
        after = native_snap.contacts(work, layer, pya.Region(proposed))
        if before != after:
            if not choice or choice.axis or choice.source != layer or not before < after:
                return False
            for hit in after - before:
                if hit[0] != layer or not (hit[1].inside(choice.point) if len(hit) == 2
                                           else hit[1] == choice.point):
                    return False
        layout = editor.trial(ed)
        top = layout.cell(ed.top.cell_index())
        top.shapes(layout.find_layer(*ed.base.tech.layers[layer])).insert(proposed)
        return not ed.read(top).violations_since(ed.base, drc=True)

    def _skip_gap(self, tool, target, shape, trans, point, fixed, steps, faults, mode, choices, area=None):
        """Pass over the illegal gap in front of metal. See gap_snap."""
        from . import gap_snap, landmarks
        work, layer = self.work, self.layer
        # The raw pointer can be off the manufacturing grid. Every stop is on it.
        faults = [f for f in faults if f.rule != work.process.grid_rule]
        gaps = {f.kind for f in faults} & {"space", "notch"}
        if faults and not gaps or any(f.blocking and f.rule != "UNKNOWN" for f in faults):
            return None
        if not faults and any(c.point != point and not c.axis and c.source and c.source != layer for c in choices):
            return None  # A pin or via under the pointer goes before the edge of a gap.
        near = native_snap.aligned(point, steps)
        if shape.is_path():
            sides = [gap_snap.leg(list(shape.path.each_point())[-2], near, shape.path.width)]
        else:
            sides = gap_snap.corner(fixed, near) if fixed is not None else []
        if not sides or None in sides:
            return None
        reach = gap_snap.rim(self.ed)
        raw = pya.Region(shape.polygon)
        nets = area.owns if area else frozenset(n for _, _, owners in work._touches(layer, raw) for n in owners)
        if not faults and not any(gap_snap.stops(work, nets, layer, s, steps[s.axis], reach, True) for s in sides):
            return None
        before = _path_contacts(work, layer, raw)
        nearest = not shape.is_path() and gaps == {"notch"}
        for delta, touched in gap_snap.proposals(work, nets, layer, sides, steps, nearest=nearest, reach=reach,
                                                   calm=not faults):
            q = near + delta
            trial = native_snap.endpoint(tool, shape, point, q, mode, self._path_outline)
            if trial is None or _incomplete(trial):
                continue
            region = pya.Region(trial)
            if not gap_snap.accepts(work, layer, before, _path_contacts(work, layer, region), touched):
                continue
            landing = landmarks.Candidate(touched[0], "Edge", source=layer) if touched else None
            if (any(not f.later for f in self.judged(trial)[0])
                    or not self._replay_snap(shape.polygon, trial, landing)):
                continue
            # A landmark with a source has to exist, or tracking drops the whole gesture.
            choice = (next((c for c in choices if c.point == q and c.source and faults and touched), None)
                      or landmarks.Candidate(q, gap_snap.label(touched) + " " + layer))
            if touched:
                self._landmarks(self.ed, layer, [choice], choice.point)
            self.snapped = trial, trans * q, self.tracking.accept(choice)
            self.quiet = not nearest
            return trans * q - target
        return None

    def _closing_snap(self, tool, target, grid, shape, trans, mode):
        from . import alignment
        ed, work, layer = self.ed, self.work, self.layer
        point = trans.inverted() * target
        before = _path_contacts(work, layer, pya.Region(shape.polygon))
        for choice, trial in alignment.closing(tool, shape, point, mode, ed, layer,
                                               native_snap.pitches(ed, grid), self.tracking.motion(point)):
            region = pya.Region(trial)
            if (not self.vertex.closes(tool, point, choice.point)
                    or not _keeps_contacts(work, layer, before, region) or self.judged(trial)[0]
                    or not self._replay_snap(shape.polygon, trial)):
                continue
            self._landmarks(ed, layer, [choice], choice.point)
            self.snapped = trial, trans * choice.point, self.tracking.accept(choice)
            return trans * choice.point - target
        return pya.DVector()

    def _drawing_snap(self, tool, target, grid, shape, trans, faults, mode):
        from . import landmarks
        ed, work, layer = self.ed, self.work, self.layer
        point = trans.inverted() * target
        steps = native_snap.pitches(ed, grid)
        # Another shape can still complete these. They do not stop a snap.
        faults = [f for f in faults if not f.later]
        corner = any(f.corner for f in faults)
        repairs = None
        routing = layer in work.tech.routing
        if faults and routing:
            repairs = []
            drawing = "path" if tool == "path-first" else tool
            reason = faults[0].rule if work.process.correction_minimum(faults[0]) else "DRC"
            for delta, _ in native_snap.suggestions(ed, work, layer, drawing, target, grid,
                                                    shape, trans, faults, mode):
                repairs.append((trans.inverted() * (target + delta), reason))
        anchor = None
        if shape.is_path():
            anchor = list(shape.path.each_point())[-2]
        elif shape.is_polygon() and mode in ("polygon-forward", "polygon-reverse"):
            hull = list(shape.polygon.each_point_hull())
            if hull.count(point) == 1:
                i = hull.index(point) + (-1 if mode == "polygon-forward" else 1)
                anchor = hull[i % len(hull)]
        elif shape.is_polygon() and self.area.points and native_snap.polygon_mode(ed) == "ortho":
            anchor = self.area.points[-1]
        fixed = None
        if tool == "box" and shape.is_box():
            box = shape.box
            fixed = pya.Point(box.left + box.right - point.x, box.bottom + box.top - point.y)
        sides = None if shape.is_path() else ()
        if not routing and not shape.is_path():
            from . import layer_borders
            sides = layer_borders.sides(shape, point, fixed, ed.base.process.snap_width(layer, shape.bbox()))
        options = {"repairs": repairs or (), "sides": sides}
        if shape.is_polygon():
            near = self._edge_near(point, steps, anchor, **options)
        else:
            near = self._near(ed, layer, point, steps, anchor=anchor, **options)
        area = self.vertex.area if shape.is_polygon() else None
        self.tracking.watch(ed, ed.view.mode_name(), layer)
        alone = routing and not self.tracking.reference and not self.tracking.cycling
        if alone and tool == "box":
            stop = self.corner.snap(fixed, point, steps, near)
            if stop is not None and stop[0] is None:
                self.tracking.selected = None
                return trans * stop[1] - target  # Flat. It is no metal yet.
            if stop is not None and self._replay_snap(shape.polygon, stop[0]):
                self.snapped = stop[0], trans * stop[1], self.tracking.accept(stop[2])
                self.quiet = True
                self._landmarks(ed, layer, [stop[2]], stop[1], pya.Box(fixed, stop[1]))
                return trans * stop[1] - target
            area = self.corner.area
        choices = self.ordered(ed, layer, near, free=self._open(area))
        if alone:
            skipped = self._skip_gap(tool, target, shape, trans, point, fixed, steps, faults, mode, choices, area)
            if skipped is not None:
                return skipped
        before = _path_contacts(work, layer, pya.Region(shape.polygon))
        # Compare whole shapes, including their electrical contacts. Do not
        # turn a deliberate short into an unrelated connection nearby.
        if any(f.blocking and f.rule != "UNKNOWN" for f in faults if not sides or f.rule == "SHORT"):
            return None
        # A well or a cut may stay incomplete. One side can already be right.
        known = {f.rule for f in faults} if sides else ()
        options = [c for c in choices if c.point == native_snap.aligned(c.point, steps)]
        if shape.is_path() and faults and native_snap.polygon_mode(ed) in ("any", "", "global"):
            tol = round(snap_pick.ENTER * near.px)
            diagonal = native_snap.diagonal_target(shape.path, point, steps, tol)
            if diagonal is not None and work._cluster(layer, point) == work._cluster(layer, diagonal):
                choices.append(landmarks.Candidate(diagonal, "45°"))
                options.append(choices[-1])
        rounded = native_snap.aligned(point, steps)
        if rounded != point:
            options.append(landmarks.Candidate(rounded, "Grid"))
        if options:
            raw = pya.Region(shape.polygon)
            original = {n for _, _, owners in work._touches(layer, raw) for n in owners}
            for choice in options:
                q, kind = choice.point, choice.kind
                if q == point:
                    if faults and not sides:
                        continue
                    self._landmarks(ed, layer, choices, q, fixed and pya.Box(fixed, q))
                    self.snapped = shape.polygon.dup(), trans * q, self.tracking.accept(choice)
                    break
                trial = native_snap.endpoint(tool, shape, point, q, mode, self._path_outline)
                if trial is None or _incomplete(trial):
                    continue
                region = pya.Region(trial)
                if not _keeps_contacts(work, layer, before, region, choice):
                    continue
                if (corner
                        and native_snap.contacts(work, layer, raw) != native_snap.contacts(work, layer, region)):
                    continue
                if original and not any(owners == original for _, _, owners in work._touches(layer, region)):
                    continue
                errors, _ = self.judged(trial)
                if any(not f.later and f.rule not in known for f in errors) or not self._replay_snap(shape.polygon, trial, choice):
                    continue
                self._landmarks(ed, layer, choices, q, fixed and pya.Box(fixed, q))
                self.snapped = trial, trans * q, self.tracking.accept(choice)
                return trans * q - target
        if shape.is_path() and faults and all(f.kind in ("space", "notch") for f in faults):
            for q in native_snap.retract(shape.path, point, steps, native_snap.tolerance(ed, layer)):
                trial = native_snap.endpoint(tool, shape, point, q, path_outline=self._path_outline)
                if trial is None or _incomplete(trial):
                    continue
                region = pya.Region(trial)
                if (work._cluster(layer, point) == work._cluster(layer, q)
                        and _keeps_contacts(work, layer, before, region)
                        and not self.judged(trial)[0]
                        and self._replay_snap(shape.polygon, trial)):
                    self.snapped = trial, trans * q, "45° clearance"
                    return trans * q - target
        return None

    def begin_create_instances(self, cellview):
        if self._begin(cellview):
            from .instance_snap import Placement
            self.placement = Placement(self.ed)
            self.tracking.follow(self.ed)

    def constrain_instance(self, instance, target, grid, view_trans):
        """Optional Penguin edt extension for the position of a new instance."""
        ed = self.ed
        if self.placement is None or not self._active(ed) or view_trans != pya.CplxTrans(ed.dbu):
            return pya.DVector()
        self._clear_guides()
        if not ed.snaps or not self.panel.snap.checked or self.tracking.released:
            self.placement.release()
            return pya.DVector()
        try:
            return self.placement.suggest(instance.cell_inst, grid)
        except (RuntimeError, ValueError) as exc:
            self.panel.say(f"Native snap unavailable · {exc}", True)
        return pya.DVector()

    def constrain_instance_move(self, instance, target, grid, view_trans):
        """Snap before the native transformed callback can start a second layout trial."""
        ed = self.ed
        if (self.move is None or not self._active(ed) or view_trans != pya.CplxTrans(ed.dbu)
                or not ed.snaps or not self.panel.snap.checked or self.tracking.released):
            return pya.DVector()
        try:
            delta = self.move.place_instance(instance, target, grid)
            if delta.x or delta.y:
                self.aim = pya.DPoint(target.x, target.y)
            return delta
        except (RuntimeError, ValueError):
            return pya.DVector()  # The regular preview checks and explains it.

    def begin_new_instances(self):
        self._erase()

    def create_instance(self, instance, view_trans):
        if not self._active(self.ed):
            self.clear()
            return
        try:
            faults, summary, marks = self.placement.assess(instance.cell_inst)
            self.placement.results.clear()
            snapped = self.placement.text()
            if snapped:
                summary = [snapped + " · snapped", *summary]
            self._placement((faults, summary, marks), view_trans)
            if snapped:
                self.guide_mode = self.ed.view.mode_name()
                self.placement.paint(self.guides)
        except Exception as exc:
            self._show([], f"Preview unavailable · {exc}")

    def end_create_instances(self):
        self.end_edit()

    def _placement(self, result, trans):
        faults, summary, marks = result
        self._show(faults, " · ".join(summary), trans)
        for shape in marks if self.panel.details.checked else ():
            marker = pya.Marker(self.ed.view)
            marker.color, marker.line_width = ui.BLUE, 2
            marker.set(trans * shape)
            self.markers.append(marker)

    def create_shape(self, shape, view_trans):
        self.clean_add = None
        answers, self.answers = self.answers, {}
        notice, self.path_notice = self.path_notice, None
        if self.native:
            try:
                if (self.native.parent.view.get_config("combine-mode") not in ("", "add")
                        or self.layer not in self.native.parent.base.tech.routing):
                    self._show([], "check at commit only")
                else:
                    self._show(self.native.preview(self.layer, shape), self.layer)
            except Exception as exc:
                self._show([], f"Preview unavailable · {exc}")
            return
        if not self._active(self.ed):
            self.clear()
            return
        try:
            ed = self.ed
            if shape.is_text():
                from . import stock_place
                self._placement(stock_place.text(ed, self.layer, self.draw_index, shape), view_trans)
                return
            if not (shape.is_box() or shape.is_path() or shape.is_polygon()):
                self._erase()
                return
            pending, self.pending = self.pending, None
            mode = ed.view.get_config("combine-mode")
            polygon = shape.polygon
            if mode not in ("", "add") and shape.is_polygon():
                # Match PolygonService::get_polygon(false) at finish.
                polygon.compress(True)
            if _incomplete(polygon) or shape.is_polygon() and self.vertex.open(polygon):
                self.snapped = None
                self._follow_area(shape)
                self._show([], f"{self.layer} · incomplete shape")
                return
            if mode not in ("", "add"):
                from . import stock_boolean
                self.snapped = None
                stock_boolean.show(self, polygon, mode, view_trans)
                return
            region = pya.Region(polygon)
            if pending and pending[0] == polygon and self.base is ed.base:
                _, faults, summary, _ = pending
            elif polygon in answers and self.base is ed.base:
                faults, summary = answers[polygon]
            else:
                self._prepare()
                faults, summary = _check(ed, self.work, self.layer, region)
            comparison = None
            if self.snapped and self.snapped[0] == polygon:
                _, at, kind = self.snapped
                summary += f" · {kind} snapped ({at.x:g}, {at.y:g}) µm"
            elif (faults and not pending and shape.is_box() and ed.snaps
                  and self.panel.snap.checked):
                summary = (summary + " · " if summary else "") + "snap only for free corners"
            quiet, self.quiet = self.quiet, False
            if (not quiet and pending and not faults and pending[3] != polygon and not _incomplete(pending[3])
                    and (pending[0] == polygon or (self.snapped and self.snapped[0] == polygon))):
                comparison = [pending[3]], [polygon]
            self.snapped = None
            if notice and (shape.is_path() if notice[0] is None else notice[0] == polygon):
                summary = (summary + " · " if summary else "") + notice[1]
            self._follow_area(shape)
            self._show(faults, summary, view_trans, comparison)
            self._distances(shape)
            if (not faults and not shape.prop_id and not ed.dirty and not ed.parent and not ed.project
                    and self.work.whole is ed.base and not ed.base.witnesses and self.layer in ed.base.tech.routing):
                self.clean_add = ed.base, ed.mode, self.layer, stock_candidate.shape_value(shape)
        except Exception as exc:
            self._show([], f"Preview unavailable · {exc}")

    def _follow_area(self, shape):
        """Ask for the placeable area. A failure never stops the drawing."""
        path, self.path_drawn = self.path_drawn, None
        try:
            if self.layer not in self.ed.base.tech.routing:
                self.guides_net.clear()
                self.area.unjudged(self.ed, self.layer)
                return
            self._prepare()
            self._tie_shape(shape)
            self.guides_net.drawing(self.layer, path, shape.polygon)
            if self.walk.drawing():
                # The area tells what one segment reaches, not what a route reaches.
                self.area.clear()
                return
            if self.steer.drawing():
                self.area.follow(self.ed, self.steer)
                if self.steer.sought is not None:
                    self.ahead.ask(self.steer.prepare(self.steer.sought))
                return
            for source in (self.corner, self.vertex):
                if source.drawing():
                    source.look(shape)
                    self.area.follow(self.ed, source)
                    return
            self.area.drawing(self.layer, shape, path)
        except Exception as exc:
            self.area.clear()
            self.guides_net.clear()
            pya.Logger.warn(f"Placeable area unavailable · {exc}")

    def veto_point(self, tool, shape, view_trans):
        """Optional hook before a click fixes a point of the drawing."""
        ed = self.ed
        try:
            if not self._active(ed) or ed.view.is_transacting():
                return False
            self.width.hide()  # A click. A via among them can bring the next change.
            from . import stock_click
            if tool == "instance":
                # The PCell would change an entry of the user (#409). The text says which one, and its range.
                return self._reject(ed, Violation("PCell", shape.text.string, "", pya.Box()), False)
            if tool == "polygon-open":
                text = wording.pick("閉じる辺が斜めになります。角をもう 1 つ置いてください",
                                    "The closing edge is not at a right angle. Place one more corner")
                return self._reject(ed, Violation("Polygon", text, "", pya.Box()), False)
            if tool.startswith(stock_via.TOOL):
                fault, parent_veto, place = stock_via.assess(self, tool[len(stock_via.TOOL):], shape.path)
                if fault is None and self.walk.result is not None:
                    fault, parent_veto = self.walk.assess(shape.path)
                if fault and self.ed is ed and self._active(ed) and not ed.view.is_transacting():
                    self._via_place = place
                    return self._reject(ed, fault, parent_veto)
                self.width.landed(ed, self.work, tool[len(stock_via.TOOL):], shape.path)
                self.steer.landed(shape.path, stock_via.metal(self, tool[len(stock_via.TOOL):], shape.path))
                return False
            if tool in ("path-start", "path"):
                self.steer.clicked(shape.path)
                if tool == "path-start":
                    self.steer.sought = None
                    self.ahead.ask(self.steer.prepare(shape.path.dup()))
            if tool == "path" and self.walk.owns(shape.path):
                fault, parent_veto = self.walk.assess(shape.path)
                if fault and self.ed is ed and self._active(ed) and not ed.view.is_transacting():
                    return self._reject(ed, fault, parent_veto)
                return False
            fault = stock_click.assess(self, tool, shape)
            if not fault:
                self.area.clicked(tool, shape)
            if fault and self.ed is ed and self._active(ed) and not ed.view.is_transacting():
                return self._reject(ed, fault, False)
        except Exception as exc:
            # The finished shape is checked again.
            pya.Logger.warn(f"Click check unavailable · {exc}")
            return False
        return False

    def veto_shapes(self, cv, layer_index, removed, added):
        """Optional hook with the exact final Boolean results, including properties."""
        ed = self.ed
        try:
            # Only this callback precedes delivery to the DB. Merely closing
            # a drawing (e.g. switching tools) also calls end_create_shapes.
            target = self.native.parent if self.native else ed
            if target:
                self._shape_checks = tuple((scope.guard, scope.guard.edit_number + 1)
                                           for scope in (target, target.parent) if scope)
            if (not self._active(ed) or cv != ed.view.active_cellview()
                    or ed.view.is_transacting() or self.move is not None):
                return False
            # Only skip the extra negative test for a confirmed clean single
            # add. Guard still validates the actual committed geometry.
            if (self.clean_add and not removed and len(added) == 1 and not added[0].prop_id
                    and not ed.dirty and not ed.parent and not ed.project and not ed.top.parent_cells()
                    and ed.view.get_config("combine-mode") in ("", "add")
                    and self.clean_add[:3] == (ed.base, ed.mode, self.layer)
                    and ed.top.layout().find_layer(*ed.base.tech.layers[self.layer]) == layer_index):
                try:
                    if _same_add(ed, self.layer, self.clean_add[3], added[0]):
                        return False
                except Exception:
                    pass  # An uncertain match still gets the ordinary replay below.
            if ed.free and ed.view.get_config("combine-mode") not in ("", "add", "merge"):
                return False  # Erase, mask and difference change what exists.
            from . import stock_draw
            blocked, parent_veto = stock_draw.assess(ed, layer_index, removed, added,
                                                      suspected=bool(self.faults))
            if blocked and self.ed is ed and self._active(ed) and not ed.view.is_transacting():
                return self._reject(ed, blocked, parent_veto)
        except Exception:
            # An incomplete trial defers to the transaction guard.
            return False
        return False

    def end_create_shapes(self):
        # A rejected drawing goes on. Keep its released snap and reference.
        if self._veto is None:
            self.tracking.reset()
            # A DB rollback closes the hooks even though KLayout keeps the
            # drawing for a retry. Escape may beat the first dock update.
            # Another hook can veto before delivery, then start an unrelated
            # transaction in its end callback. Require the editor's result.
            # A failed or disconnected check has no drawing fault to dismiss.
            owner = editor.Guard.culprit
            if (owner and owner.rejected and owner.last_fault is not None and owner.guard.vetoed
                    and hasattr(self, "shape_rolled_back") and self.shape_rolled_back()
                    and any(guard is owner.guard and guard.edit_number == n for guard, n in self._shape_checks)
                    and not owner.view._destroyed()):
                mode = owner.view.mode_name()
                if mode in ("path", "box", "polygon"):
                    self._pending_drawing = (weakref.ref(owner.guard), owner.guard.edit_number, mode,
                                             owner.rejected, owner.last_fault, owner.native_fault)
                    if hasattr(self, "shape_cancelled"):
                        owner.guard.pending_cancel = weakref.WeakMethod(self.sync_cancel)
        self.end_edit()

    def cancelled(self, mode):
        # The explicit command has already returned to Select.
        self.sync_cancel()
        self._pending_drawing = None

    def sync_cancel(self, guard=None):
        """An earlier hook can publish a rejection before our callback runs."""
        if (self._pending_drawing and hasattr(self, "shape_cancelled")
                and (guard is None or self._pending_drawing[0]() is guard)):
            self._cancel_drawing()

    def _cancel_drawing(self):
        """Dismiss only the still pending rejection of this drawing."""
        if not self._pending_drawing:
            return
        source, number, mode, reason, fault, native = self._pending_drawing
        guard = source()
        ed = guard.owner if guard is not None and not guard._destroyed() else None
        if ed and ed.guard is guard and not ed.view._destroyed():
            if hasattr(self, "shape_cancelled"):
                if not self.shape_cancelled(ed.view, mode):
                    return
            elif ed.view != self.panel.window.current_view() or ed.view.mode_name() != mode:
                return
            if (ed.guard.edit_number == number and ed.rejected is reason and ed.last_fault is fault
                    and ed.native_fault is native):
                ed.rejected = ""
                ed.last_fault = ed.native_fault = None
        self._pending_drawing = None

    def begin_edit(self, cellview):
        if not self._begin(cellview, move=True):
            return
        try:
            from .stock_move import MoveSession
            self.move = MoveSession(self.ed)
            self.move.band = self.band
            # Copies already in the database need a click to close their
            # transaction. They have no layer-based snap search: MoveSession
            # uses only physical device placement until the copy is committed.
            self.tracking.follow(self.ed, watch_display=not self.move.copies)
            self.ahead.ask(self._lift(self.move))
        except Exception as exc:
            self._show([], f"Move preview unavailable · {exc}")

    def _lift(self, move):
        """Prepare the lines and borders for the first motion. The selection is known since the click."""
        # Wires that follow a device have their own state.
        if (self.move is move and self._active(self.ed) and not move.copies
                and not (self.ed.keep_connected and self.ed.keep_devices)):
            instances, edits = move.held()
            self.flight.prepare(self.ed, instances, edits)
            yield
            if edits and not instances and self.move is move and self.ed.snaps and self.panel.snap.checked:
                move.borders().prepare(move.near, edits)
        yield

    def _move_guides(self):
        self._clear_guides()
        if self.move is not None and self.ed.snaps and self.panel.snap.checked and not self.tracking.released:
            from . import snap_marks
            self.guide_mode = self.ed.view.mode_name()
            snap_marks.moved(self.ed, self.move, self.guides, native_snap.pitches(self.ed))

    def repaint_flights(self):
        """The dock replaced the stationary lines, possibly while Move is holding some of them."""
        if not self._active(self.ed):
            self.panel.clear(self.guides_net.line)
            self.flight.clear()
        elif self.move is None:
            self.guides_net.repaint_line()
        elif self.message and self.move.final and self.move.final[0] == self.move._context():
            self._fly()
        else:
            self.flight.clear()

    def _fly(self):
        previous = self.flight.text
        try:
            note = self.flight.update(self.ed, self.move)
        except Exception as exc:
            # The lines are only a guide. The checks above stay valid.
            self.flight.clear()
            note = f"Flight lines unavailable · {exc}"
        # Assist can change at a stationary pointer. Replace only our remark
        # in the current message, keeping any warning and the short text.
        if previous and self.message and self.panel.status.text == self.message and " · " + previous in self.message:
            self.message = self.message.replace(" · " + previous, " · " + note if note else "", 1)
            self.panel.amend(self.message)
        elif note:
            self.append(note)

    def _forward(self, method, *args):
        if not self._active(self.ed):
            self.clear()
            return
        if self.move is not None:
            try:
                result = getattr(self.move, method)(*args)
                if method == "end_edits":
                    self._show(*result, comparison=self.move.comparison)
                    if self.panel.placement.pickup.active:
                        self.append(self.panel.placement.pickup.note())
                    if not (self.panel.snap.checked and not self.tracking.released and self.move.passing()):
                        self._fly()
                    self._move_guides()
                    self._show_wires()
                    if self._batch == {"partial"}:
                        self.band.update(self.ed, self.move, self.faults)
            except Exception as exc:
                self.move.close()
                self.move = None
                self._show([], f"Move preview unavailable · {exc}")

    def _show_wires(self):
        """Outline the wires that follow. Check them once the pointer rests."""
        self.panel.clear(self.follow_marks)
        wires, details = self.move.wires, self.panel.details.checked
        if wires:
            for layer, net, region in wires.plan.lines:
                for poly in region.each():
                    marker = pya.Marker(self.ed.view)
                    # Without a color of its own it looks like the shapes of the tool.
                    if details:
                        marker.color = ui.TEAL
                    marker.line_width = 2 if details else 1
                    marker.set(poly.to_dtype(self.ed.dbu))
                    self.follow_marks.append(marker)
        if self.move.deferred or self.move.waiting:
            self._rest.start(120)
        else:
            self._rest.stop()

    def _rested(self):
        try:
            result = self.move.rest() if self.move is not None and self._active(self.ed) else None
            if result is not None:
                self._show(*result)
                if self.panel.placement.pickup.active:
                    self.append(self.panel.placement.pickup.note())
                self._fly()
                if self.ed.parent:
                    self._move_guides()
                self._show_wires()
        except Exception as exc:
            self._show([], f"Move preview unavailable · {exc}")

    def begin_edits(self):
        self.ahead.stop()  # From here on the motions announce the selection.
        self._final_batch = None
        self._batch = set()
        self._forward("begin_edits")

    def transformed(self, obj, applied, view_trans):
        if self._batch is not None:
            self._batch.add("move")
        self._forward("transformed", obj, applied, view_trans)

    def modified(self, obj, shape, view_trans):
        if self._batch is not None:
            self._batch.add("partial")
        self._forward("modified", obj, shape, view_trans)

    def end_edits(self):
        self._forward("end_edits")
        if self._batch and len(self._batch) == 1 and self.move is not None:
            self._final_batch = self._batch
        self._batch = None

    def veto_move(self, tool):
        """Optional native hook after the final post-snap batch, before mutation."""
        final = self._final_batch
        ed, move = self.ed, self.move
        if ed is not None and ed.free:
            self._final_batch = None
            if final == {tool} and move is not None and self._active(ed) and not ed.view.is_transacting():
                move.hand_over()
            return False
        # A clean preview can skip *early* rejection. Never reject on a
        # cached or local-window result. The transaction guard independently
        # checks every actual mutation, including unsupported candidates.
        try:
            if (final != {tool} or move is None or not self._active(ed)
                    or ed.view.is_transacting() or not self.faults and not move.wired()
                    or ed.parent and (not ed.parent.protect or ed.parent.mode != ed.mode)):
                return False
            faults, unsupported = move.assess_final()
            blocked = next((f for f in faults if f.blocking or ed.holds_edits), None)
            if (unsupported or not blocked or self.move is not move
                    or not self._active(ed) or self._final_batch is not final):
                return False
            parent_veto = ed.parent and move.final_parent
        except Exception:
            return False
        finally:
            self._final_batch = None
        return self._reject(ed, blocked, parent_veto)

    def can_defer_paste(self, cv):
        """Opt in only for the protected cell currently attached to this dock.

        During a live ghost this is the final placement check. A refusal
        then cancels the paste, so say why instead of dropping it silently.
        """
        try:
            from . import stock_delete
            ed = self.panel.ed
            if (self.ed is None and self._active(ed) and cv == ed.view.active_cellview()
                    and stock_delete.ready(ed)):
                self._paste_final = self._paste_live
                if not self._paste_live:
                    # A new Paste replaces an earlier cancelled one.
                    self._replaced = self._paste
                    self._forget_paste()
                return True
        except Exception:
            pass
        if self._paste_live:
            self._paste_live = False
            self._cancel_paste(cv)
        return False

    def _cancel_paste(self, cv):
        try:
            ed = self.panel.ed
            if ed is None or not ed.protect or not self.panel.protected.checked:
                reason = "Protect edits was turned off"
            elif (ed.view._destroyed() or ed.view != self.panel.window.current_view()
                    or not cv.is_valid() or cv != ed.view.active_cellview()):
                reason = "the view or cell changed"
            else:
                reason = "the layout or schematic changed"
        except Exception:
            reason = "the protected layout is unavailable"
        self.panel.say(paste_ghost.cancelled(reason), True)

    def _selection_changed(self):
        self._selecting = True
        self._select_timer.start(0)

    def _selected(self):
        self._selecting = False

    def _watch_paste(self, cv, layer_indices):
        self._forget_paste()
        replaced, self._replaced = self._replaced, None
        self._paste = start = _PasteStart(cv, not self._selecting, layer_indices, replaced)
        start.view.on_layer_list_changed += self._paste_layers
        start.view.on_geometry_changed += self._paste_changed
        start.view.on_cellview_changed += self._paste_changed

    def _forget_paste(self):
        start, self._paste = self._paste, None
        self._paste_timer.stop()
        if start is not None and not start.view._destroyed():
            start.view.on_geometry_changed -= self._paste_changed
            start.view.on_cellview_changed -= self._paste_changed
            start.view.on_layer_list_changed -= self._paste_layers

    def _paste_layers(self, *_):
        if self._paste is not None and not self._paste.reported:
            self._paste.origin.touched = True
            self._paste_timer.start(0)

    def _paste_changed(self, *_):
        # These signals follow the cancellation they cause. One that leaves
        # the ghost alive, such as a cell rename, does not count.
        if self._paste is not None and self._paste.ended:
            self._paste.changed = True
            self._paste_timer.start(0)

    def _view_changed(self, *_):
        self.sync_cancel()
        self._pending_drawing = None
        if self._paste is not None and self._paste.ended:
            self._paste_timer.start(0)

    def _interruption(self, start):
        if start.view._destroyed() or start.view != self.panel.window.current_view():
            return "the view changed"
        if not start.shown():
            return "the cell changed"
        if start.cell.property(editor.REVISION) != start.revision:
            return "the schematic changed"
        if start.changed or start.cell.layout().cells() != start.cells:
            return "the layout changed"
        return start.origin.changed()

    def _settle_paste(self):
        """Report a ghost that KLayout cancelled and return to its selection."""
        start = self._paste
        if start is None:
            return
        alive = not start.view._destroyed()
        if not start.ended:
            # The layer list changed under a live ghost. KLayout would drop
            # it silently on the next click.
            if alive and not start.origin.placeable():
                start.view.cancel()
            else:
                start.origin.touched = False
            return
        if alive and start.view.has_selection():
            # A newer command, e.g. a plain Paste, already took over.
            self._forget_paste()
            return
        if self.panel.busy or alive and start.view.is_transacting():
            self._paste_timer.start(50)
            return
        reason = ""
        if not start.reported:
            reason = self._interruption(start)
            if not reason:
                self._forget_paste()
                return
            # Let the dock follow the new state first. Its routine prompt
            # would otherwise replace the reason.
            self.panel.call(self.panel.tick)
            start.reported = True
        if not alive:
            self._forget_paste()
        elif start.view == self.panel.window.current_view() and start.shown():
            paths = start.selection()
            self._forget_paste()
            if paths:
                start.view.object_selection = paths
                self.panel.selection_changed()
        if reason:
            text = paste_ghost.cancelled(reason)
            if self.panel.status.styleSheet:
                # The same event can also have reported a rejected edit.
                text = f"{self.panel.status.text} · {text}"
            self.panel.say(text, True)

    def preview_paste(self, cv, layer_indices, shapes):
        """Display the complete native ghost. Never carry a verdict into placement."""
        if not self._paste_live:
            self._watch_paste(cv, layer_indices)
        self._paste_live, self._paste_final = True, False
        if self.ed is not None:
            return
        try:
            if self._paste_ed is None:
                if not self._begin(cv, paste=True):
                    return
                self._paste_snap.reset()
                self.tracking.follow(self._paste_ed)
            ed = self._paste_ed
            if not self._active(ed) or cv != ed.view.active_cellview():
                self.clear()
                return
            summary = " · ".join(filter(None, ("Paste", self._paste_snap.text)))
            if ed.free:
                self._show([], summary + " · " + pick("置いた後に検査します", "Checked once placed"))
            else:
                faults = self._paste_faults(ed, layer_indices, shapes)
                if self._paste_ed is not ed or not self._active(ed):
                    return
                self._show(faults, summary)
            self._clear_guides()
            if self._snaps_paste(cv):
                self.guide_mode = ed.view.mode_name()
                self._paste_snap.paint(ed, self.guides)
        except Exception as exc:
            if self._paste_ed is not None:
                self._show([], f"Paste preview unavailable · {exc}", pending=False)

    def _paste_faults(self, ed, layer_indices, shapes):
        from . import stock_draw
        if self._paste_baseline is None:
            self._paste_baseline = stock_draw.PasteBaseline()
        return stock_draw.preview_paste(ed, layer_indices, shapes, self._paste_baseline)

    def _snaps_paste(self, cv):
        ed = self._paste_ed
        return (ed is not None and self.ed is None and self._active(ed) and cv == ed.view.active_cellview()
                and not cv.context_path and ed.snaps and self.panel.snap.checked
                and not self.tracking.released)

    def snap_paste(self, cv, layer_indices, shapes):
        """Bring the ghost to a place close by, as Move does."""
        try:
            if self._snaps_paste(cv):
                ed = self._paste_ed

                def legal(offset):
                    scratch = pya.Shapes()
                    moved = [scratch.insert(s, pya.Trans(offset)) for s in shapes]
                    return not self._paste_faults(ed, layer_indices, moved)

                return self._paste_snap.shift(ed.alone, layer_indices, shapes, None if ed.free else legal)
            self._paste_snap.reset()
        except Exception as exc:
            self._paste_snap.reset()
            self._paste_snap.text = f"Snap unavailable · {type(exc).__name__} {exc}"
        return pya.Vector()

    def end_paste_preview(self, cv):
        # Without a final check this is a cancellation, e.g. Escape, a tab
        # switch or an edit. The timer tells them apart.
        if self._paste is not None:
            if self._paste_live and not self._paste_final:
                self._paste.ended = True
                self._paste_timer.start(0)
            elif self._paste.inherited:
                # Return to the selection unless the placement succeeds and
                # selects its own shapes. Any refusal is reported elsewhere.
                self._paste.ended = self._paste.reported = True
                self._paste_timer.start(0)
            else:
                self._forget_paste()
        self._paste_live = self._paste_final = False
        ed = self._paste_ed
        if ed and (not self._active(ed) or cv == ed.view.active_cellview()):
            self.clear()

    def veto_paste_bindings(self, cv, layers, property_ids):
        """Relocating the paste cannot repair a conflicting schematic ID."""
        from . import stock_bindings
        if self.can_defer_paste(cv) and self.panel.ed.project:
            return self._veto_command(cv, stock_bindings.assess, layers, property_ids)
        return False

    def veto_paste(self, cv, layer_indices, shapes):
        from . import stock_draw
        return self._veto_command(cv, stock_draw.assess_paste, layer_indices, shapes)

    def veto_selection_boolean(self, cv, layer_index, removed, added):
        from . import stock_draw
        return self._veto_command(cv, stock_draw.assess, layer_index, removed, added)

    def _veto_command(self, cv, assess, *args):
        """Paste and selection Boolean actions have no surrounding native editor session."""
        try:
            if self.panel.ed is not None and self.panel.ed.free:
                return False
            if self.ed is not None or not self._begin(cv):
                return False
            try:
                ed = self.ed
                blocked, parent_veto = assess(ed, *args)
                if blocked and self.ed is ed and self._active(ed) and not ed.view.is_transacting():
                    return self._reject(ed, blocked, parent_veto)
                return False
            finally:
                self.end_edit()
        except Exception:
            return False

    def veto_delete(self, objects):
        """Optional native hook for the whole Delete or Cut selection."""
        ed = self.ed
        try:
            if not self._active(ed) or ed.free or ed.view.is_transacting():
                return False
            from . import stock_delete
            blocked, parent_veto = stock_delete.assess(ed, objects)
            if blocked and self.ed is ed and self._active(ed) and not ed.view.is_transacting():
                return self._reject(ed, blocked, parent_veto)
        except Exception:
            # Uncertain replay must leave the normal transaction guard in charge.
            return False
        return False

    def _reject(self, ed, blocked, parent_veto):
        # No transaction was opened. Publish through the normal rejection
        # path without simulating a rollback or altering any dirty flags.
        ed.guard.vetoed = True
        ed.guard.next_wires = None
        if ed.parent:
            ed.parent.guard.vetoed = parent_veto
        self._veto = blocked
        self.tracking.at_click = None  # The point is still following the pointer.
        self.refusals += 1
        device_edit.warn(ed, blocked)
        return True

    def commit_edit(self):
        if self.move is not None:
            self.move.commit_edit()

    def end_edit(self):
        ed, fault = self.ed, self._veto
        if fault is not None and ed is not self.panel.ed and self._active(ed):
            self.panel.say("Rejected · " + fault.message + self.panel.location(ed, fault), True,
                           short=feedback.short(fault))
        self.clear()
        # A retry can start before the dock timer. Consume the pending
        # message now so it cannot overwrite the next candidate's warning.
        if (fault is not None and ed is self.panel.ed
                and not ed.view._destroyed() and not ed.view.is_transacting()):
            self._veto_marker = self.panel.present_rejection(ed, immediate=fault)
            self._veto_notice = weakref.ref(ed), self.panel.status.text
            if self._via_place is not None:
                box = pya.Box(self._via_place, self._via_place).enlarged(8 * ed.base.grid)
                self.panel.mark(self.via_marks, box, ui.GOLD, 3)
                self.panel.mark(self.via_marks, pya.Edge(box.p1, box.p2), ui.GOLD)
                self.panel.mark(self.via_marks, pya.Edge(box.left, box.top, box.right, box.bottom), ui.GOLD)
        self._via_place = None
        self.panel.placement.pickup.ended(fault is not None)


def install(panel):
    global hooks
    if hooks is None:
        from . import native_via
        native_via.install()
        path_vias.install(panel)
        hooks = Preview(panel)
        hooks.register("penguin.stock-preview")
