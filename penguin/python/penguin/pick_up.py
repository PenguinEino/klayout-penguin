# SPDX-License-Identifier: GPL-3.0-or-later
"""Hand staged units to the native Move, one after the other.

KLayout's own Move carries, checks, snaps and commits. This module only
selects the next unit when the previous one has landed.
"""
from math import ceil, isqrt

from . import editor, schematic, wording
from .staging import staged
from .tech import pya

say = wording.pick


def arrange(ed, uids, gap):
    """Pack staged units into rows below the layout, still unplaced."""
    units = schematic._instances(ed.top, ed.project)
    boxes = [units[uid].bbox() for uid in uids]
    grid, bounds = ed.base.grid, ed.top.bbox()
    limit = max(max(b.width() for b in boxes), isqrt(sum((b.width() + gap) * (b.height() + gap) for b in boxes)))
    rows, x = [[]], 0
    for i, box in enumerate(boxes):
        if rows[-1] and x + box.width() > limit:
            rows.append([])
            x = 0
        rows[-1].append((i, x))
        x += ceil((box.width() + gap) / grid) * grid
    top = (bounds.bottom - gap) // grid * grid
    left = bounds.left // grid * grid
    poses = {}
    for row in rows:
        height = ceil(max(boxes[i].height() for i, _ in row) / grid) * grid
        for i, x in row:
            box = boxes[i]
            # Keep each origin on the grid, wherever the box edge falls.
            shift = pya.Vector(ceil((left + x - box.left) / grid) * grid,
                               ceil((top - height - box.bottom) / grid) * grid)
            poses[uids[i]] = pya.Trans(shift) * units[uids[i]].trans
        top -= height + ceil(gap / grid) * grid
    with ed.change("arrange staged units"):
        for uid, pose in poses.items():
            units[uid].trans = pose


class PickUp(pya.QObject):
    def __init__(self, dock):
        super().__init__()
        self.dock = dock
        self.active = False
        self.canvas = None
        self.timer = pya.QTimer()
        self.timer.singleShot = True
        self.timer.timeout += self._settle

    def start(self, ed, uids, together=False):
        ed._require_idle()
        if not ed.protect:
            raise ValueError(say("Protect edits を入れてから Pick up を使ってください",
                                 "Turn on Protect edits before Pick up"))
        ed.fresh()
        units = schematic._instances(ed.top, ed.project)
        uids = [uid for uid in uids if staged(units[uid])]
        if not uids:
            raise ValueError(say("未配置の素子がありません", "No unplaced units"))
        self.stop()
        self.dock.cancel()
        if together and len(uids) > 1:
            arrange(ed, uids, round(editor.PROCESS.channel_gap_um / ed.dbu))
        self.ed, self.queue = ed, [tuple(uids)] if together else [(uid,) for uid in uids]
        self.names = {uid: schematic.instance_name(inst) for uid, inst in units.items()}
        self.names.update((uid, label) for uid, _, label in schematic._devices(ed.project))
        self.index = 0
        self.active, self.escaped = True, False
        self.canvas = self.dock.tracking._canvas()
        if self.canvas:
            self.canvas.installEventFilter(self)
            self.canvas.setFocus()
        self._grab()

    def stop(self):
        if self.active:
            self.ed.placing = ()
        self.active = False
        self.timer.stop()
        if self.canvas and not self.canvas._destroyed():
            self.canvas.removeEventFilter(self)
        self.canvas = None

    def pending(self):
        units = schematic._instances(self.ed.top, self.ed.project)
        return [i for i, uids in enumerate(self.queue) if all(uid in units and staged(units[uid]) for uid in uids)]

    def note(self):
        """What is needed most comes first, before a name of any length. A narrow window cuts the end."""
        name = ", ".join(self.names[uid] for uid in self.queue[self.index])
        count = f"{self.index + 1}/{len(self.queue)}"
        return say(f"クリックで置く · R 回転 · Esc 終わる · {name}（{count}）· F 鏡映 · Tab 次へ · Shift+Tab 前へ",
                   f"Click places · R rotates · Esc ends · {name} ({count}) · F mirrors · Tab next · Shift+Tab back")

    def _grab(self):
        ed = self.ed
        view = ed.view
        view.cancel()
        units = schematic._instances(ed.top, ed.project)
        paths = []
        for uid in self.queue[self.index]:
            path = pya.ObjectInstPath()
            path.cv_index, path.top = view.active_cellview_index, ed.top.cell_index()
            path.append_path(pya.InstElement.new_i(units[uid]))
            paths.append(path)
        self.start_poses = self._poses()
        ed.guard.vetoed = self.escaped = False
        ed.placing = self.queue[self.index]
        view.object_selection = paths
        self.dock.window.call_menu("cm_sel_move_interactive")
        if view.mode_name() != "move":
            self.stop()
            raise ValueError(say("素子を持ち上げられませんでした", "Cannot pick up this unit"))
        # Bring it to the pointer at once, without waiting for a motion.
        self.dock.tracking.refresh()
        if not self.dock.status.styleSheet:
            self.dock.say(self.note())

    def _poses(self):
        units = schematic._instances(self.ed.top, self.ed.project)
        return [str(units[uid].trans) if uid in units else None for uid in self.queue[self.index]]

    def ended(self, refused):
        """The native Move closed its session. Decide after that event."""
        if self.active and not self.switching():
            if refused:
                # The unit is still on the pointer.
                self.ed.guard.vetoed = False
            else:
                self.timer.start(0)

    def switching(self):
        return getattr(self, "_switching", False)

    def poll(self):
        """A tool or view change after a refusal has no session to close."""
        ed = self.ed
        if (ed.view._destroyed() or ed.top._destroyed() or ed is not self.dock.ed
                or ed.view != self.dock.window.current_view() or ed.view.mode_name() != "move"):
            self.stop()

    def _settle(self):
        if self.active:
            self.dock.call(self._next_after)

    def _next_after(self):
        self.poll()
        if not self.active:
            return
        if self.escaped:
            return self._end()
        placed = self._poses() != self.start_poses
        if not placed and not self.ed.guard.vetoed:
            return self._end()
        # Show a refusal and extract the new layout before the next motion.
        self.dock.tick()
        if placed:
            left = self.pending()
            if not left:
                self.stop()
                self.ed.view.clear_object_selection()
                self.dock.say(say("すべて置きました", "All units placed"))
                return
            self.index = next((i for i in left if i > self.index), left[0])
        self._switch(self.index)

    def _end(self):
        self.stop()
        self.ed.view.cancel()  # Also the Move, or it would take the next Undo.
        left = len(self.pending())
        self.dock.say(say(f"Pick up を終わりました · 未配置 {left} 個", f"Pick up ended · {left} still unplaced"))

    def _switch(self, index):
        self._switching = True
        try:
            self.index = index
            self._grab()
        finally:
            self._switching = False

    def step(self, back=False):
        """Skip to the next unplaced unit, or return to the previous one."""
        if back:
            # A unit that has already landed can be taken up again.
            self._switch((self.index - 1) % len(self.queue))
            return
        left = [i for i in self.pending() if i != self.index]
        if left:
            self._switch(next((i for i in left if i > self.index), left[0]))
        else:
            self.dock.say(say("ほかに未配置の素子はありません", "No other unplaced unit"))

    def turn(self, mirror):
        """KLayout turns a moving selection with the right button."""
        view, pointer = self.ed.view, self.dock.tracking.pointer
        if pointer is None:
            return
        pixel = view.viewport_trans() * pointer
        scale = view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        qt = pya.Qt
        mods = qt.ShiftModifier if mirror else qt.NoModifier
        for event, held in ((pya.QEvent.MouseButtonPress, qt.RightButton),
                            (pya.QEvent.MouseButtonRelease, qt.NoButton)):
            pya.QApplication.sendEvent(self.canvas, pya.QMouseEvent(event, pos, qt.RightButton, held, mods))

    def eventFilter(self, obj, event):
        # No Python exception may cross the native Qt event dispatcher.
        try:
            return self._key(event)
        except Exception as exc:
            self.stop()
            self.dock.say(str(exc), True)
            return False

    def _key(self, event):
        kind, qt = event.type(), pya.Qt
        if not self.active or kind not in (pya.QEvent.ShortcutOverride, pya.QEvent.KeyPress):
            return False
        key, mods = event.key(), event.modifiers
        if key == int(qt.Key_Escape):
            self.escaped = True
            self.timer.start(0)
            return False  # Keep native cancellation.
        if key == int(qt.Key_Backspace) and kind == pya.QEvent.KeyPress:
            return True  # On the canvas it would delete, which drops the unit.
        action = None
        if key == int(qt.Key_Backtab) or key == int(qt.Key_Tab) and mods == qt.ShiftModifier:
            action = lambda: self.step(back=True)
        elif mods != qt.NoModifier:
            return False
        elif key == int(qt.Key_Tab):
            action = self.step
        elif key in (ord("R"), ord("F")):
            action = lambda: self.turn(key == ord("F"))
        if action is None:
            return False
        if kind == pya.QEvent.ShortcutOverride:
            event.accept()
        elif not event.isAutoRepeat():
            self.dock.call(action)
        return True
