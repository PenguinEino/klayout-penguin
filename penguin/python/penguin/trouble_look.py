# SPDX-License-Identifier: GPL-3.0-or-later
"""Say beside a red frame which violations it stands for, when the user clicks it.

A small tab with three dots on each frame shows that there is something to click.

passing.py owns the frames and hears the click. The words are those of the rows of
the verification result, see explain.row. Display only.
"""
import re

from . import dimension, explain_layout
from .explain_layout import RED
from .result_marks import Relation
from .tech import pya
from .wording import measure, pick

_LINE = 6  # Pixels from the line of a frame that still count as on it.
_WIDE, _HIGH = 18, 8  # Pixels of a tab. One row or column of it is the line of the frame.
_NEAR = 3  # Pixels around a tab that still take its click.
_ROWS = 5  # One frame can stand for a heap of violations. The rest is only counted.
_EXACT = re.compile(r"Set .*sides? to ([\d.]+) µm")
_KINDS = (("space", ("間隔", "clearance")), ("width", ("幅", "width")), ("length", ("長さ", "length")))


def on_frame(box, point, pixel):
    """Is this point (µm) on the frame as Tint draws it? pixel is in µm.

    The inside counts only where the frame is filled. A large one surrounds other things.
    """
    least = max(0, dimension._SMALL * pixel - box.width()) / 2, max(0, dimension._SMALL * pixel - box.height()) / 2
    box, reach = box.enlarged(*least), _LINE * pixel
    if not box.enlarged(reach, reach).contains(point):
        return False
    if min(box.width(), box.height()) <= dimension._FILLED * pixel:
        return True
    return not box.enlarged(-reach, -reach).contains(point)


def _name(ed, fault):
    """M1 間隔, CO の AP 包囲: the kind in the words of explain_tr1um.brief."""
    first, _, second = fault.rule.partition(".")
    pair = second if second in ed.base.tech.layers and second != first else ""
    if fault.kind == "enclosure" and pair:
        return pick(f"{first} の {pair} 包囲", f"{pair} enclosure of {first}")
    if pair and " overlap " in fault.message:
        return pick(f"重なり ({first}, {pair})", f"overlap ({first}, {pair})")
    kind = next((pick(*words) for key, words in _KINDS if key in fault.kind or f" {key} " in fault.message), "")
    if fault.kind == "notch":  # The deck counts it as spacing, but for the rules of its own.
        kind = pick("切り欠き", "notch") if second.startswith("N") else pick("間隔", "clearance")
    if not kind and _EXACT.search(fault.message):
        kind = pick("幅", "width")
    if kind and pair:
        return pick(f"{first} と {pair} の{kind}", f"{first} to {pair} {kind}")
    return f"{first} {kind}" if kind else fault.rule


def caption(ed, fault):
    """One violation as a row of the result: what is required and what is there."""
    if fault.rule == "SHORT":
        more = len(fault.nets) - 3
        nets = ", ".join(fault.nets[:3]) + (pick(f" ほか {more}", f" +{more}") if more > 0 else "")
        return pick(f"短絡 ({nets})", f"short ({nets})")
    if fault.rule == "INVALID":
        found = explain_layout.Terminals(ed.top, ed.project).faults if ed.project else ()
        return explain_layout.fault_problem(found[0]).brief if found else fault.message
    if fault.rule == "UNKNOWN":
        return pick("ネット不明", "unknown net") + (f" ({fault.layer})" if fault.layer else "")
    name, values = _name(ed, fault), fault.limit or measure(fault)
    if not values and (exact := _EXACT.search(fault.message)):
        values = "=", float(exact[1]), None
    if not values:
        return name
    sign, limit, now = values
    word = pick(*{"≥": ("最小", "min"), "≤": ("最大", "max"), "=": ("指定", "required")}[sign])
    # A rounded size that equals the limit would contradict the violation.
    now = "" if now is None or dimension.number(now) == dimension.number(limit) else dimension.number(now)
    return f"{name} ({word} {dimension.number(limit)}" + (pick(f"、実際 {now}", f"; actual {now}") if now else "") + ")"


def text(ed, faults):
    """The rows of one frame, shorts and damage first, equal ones only once."""
    rows = list(dict.fromkeys(caption(ed, f) for f in sorted(faults, key=lambda f: not f.blocking)))
    more = len(rows) - _ROWS
    return "\n".join(rows[:_ROWS] + ([pick(f"ほか {more} 件", f"{more} more")] if more > 0 else []))


class Note(Relation):
    """The words beside a frame. They follow every zoom and pan like the frame."""

    def __init__(self, view, words, box, dbu, tab=lambda: None):
        """``tab`` tells where the tab of the frame is."""
        self.around, self.tab = box.to_dtype(dbu), tab
        super().__init__(view, [(RED, words, [box])], [], [], dbu)

    def _frame(self):
        at = self.tab()
        # Drawn already. Only keep them free.
        return [self._pixels(self._visible(self.around))] + ([pya.QRect(*at, _WIDE, _HIGH)] if at else [])


def tab_places(frame, width, height):
    """Where a tab can sit on a frame, the best place first. All in pixels of a canvas of this size.

    It lies outside on the line, at the right end of the upper one if there is room. Only visible lines count.
    """
    left, top, right, bottom = frame[0], frame[1], frame[0] + frame[2] - 1, frame[1] + frame[3] - 1
    # The part of each line on the canvas. A tab on a small frame is wider than its line.
    first, last = max(0, min(left, width - _WIDE)), min(right, width - 1) - _WIDE + 1
    high, low = max(0, min(top, height - _HIGH)), min(bottom, height - 1) - _HIGH + 1
    last, low = max(0, last), max(0, low)
    lines = [y for y, line in ((top - _HIGH + 1, top), (bottom, bottom)) if 0 <= line < height]
    sides = [x for x, line in ((right, right), (left - _WIDE + 1, left)) if 0 <= line < width]
    lines_in = [y for y, line in ((top, top), (bottom - _HIGH + 1, bottom)) if 0 <= line < height]
    sides_in = [x for x, line in ((right - _WIDE + 1, right), (left, left)) if 0 <= line < width]

    def fits(x, y):
        return 0 <= x <= width - _WIDE and 0 <= y <= height - _HIGH

    def places():
        yield from ((x, y) for y in lines for x in (last, first))
        yield from ((x, y) for x in sides for y in (high, low))
        yield from ((x, y) for y in lines for x in range(last - _WIDE - 1, first, -_WIDE - 1))
        yield from ((x, y) for x in sides for y in range(high + _HIGH + 1, low, _HIGH + 1))
        yield from ((x, y) for y in lines_in for x in (last, first))
        yield from ((x, y) for x in sides_in for y in (high, low))

    return (place for place in places() if fits(*place))


def tab_layout(frames, width, height):
    """A place for the tab of each frame, None if no line of it is visible. They overlap only without another way."""
    found = [None] * len(frames)
    taken = []
    # A small frame has the fewest places to choose from.
    for k in sorted((k for k, f in enumerate(frames) if f), key=lambda k: frames[k][2] * frames[k][3]):
        best = None
        for x, y in tab_places(frames[k], width, height):
            best = best or (x, y)
            if all(abs(x - a) > _WIDE or abs(y - b) > _HIGH for a, b in taken):
                best = x, y
                break
        if best:
            found[k] = best
            taken.append(best)
    return found


class Tabs:
    """The tabs of all frames. They keep their size on the screen and follow every zoom and pan."""

    def __init__(self, view, frames):
        self.view, self.frames, self.alive = view, frames, True
        self.widgets, self.places = [], []
        self.look = self.picture = None
        view.on_viewport_changed += self._draw  # After the frames, which have their new places then.
        self._draw()

    def _destroy(self):
        if self.alive:
            self.alive = False
            if not self.view._destroyed():
                self.view.on_viewport_changed -= self._draw
            for widget in self.widgets:
                if not widget._destroyed():
                    widget._destroy()
            self.widgets, self.places = [], []

    def _draw(self, *_):
        if not self.alive or self.view._destroyed():
            return
        parent = dimension.canvas(self.view)
        if parent is None or not parent.width:
            return
        look = self.view.viewport_width() / parent.width, dimension.paper(self.view)
        if look != self.look:
            self.look, self.picture = look, _picture(*look)
            for widget in self.widgets:
                widget.setPixmap(self.picture)
        if not self.widgets:
            for _ in self.frames:
                widget = pya.QLabel(parent)
                widget.setAttribute(pya.Qt.WA_TransparentForMouseEvents, True)
                widget.setPixmap(self.picture)
                widget.resize(_WIDE, _HIGH)
                self.widgets.append(widget)
            # Above the frames, below the values and the coordinate fields.
            for widget in [*reversed(self.widgets), *(f.widget for f in self.frames if f.widget is not None)]:
                widget.lower()
        self.places = tab_layout([f.place for f in self.frames], parent.width, parent.height)
        for widget, place in zip(self.widgets, self.places):
            if place:
                widget.move(*place)
            widget.setVisible(bool(place))

    def at(self, x, y):
        """The number of the tab at this pixel of the canvas, or None. The one in front wins."""
        best = None
        for k, place in enumerate(self.places):
            if place:
                away = max(place[0] - x, x - place[0] - _WIDE + 1, place[1] - y, y - place[1] - _HIGH + 1, 0)
                if away <= _NEAR and (best is None or away <= best[0]):
                    best = away, k
        return best and best[1]


def _picture(ratio, paper):
    """A box in the line of the frames with three dots, on a little of the background."""
    picture = pya.QPixmap(round(_WIDE * ratio), round(_HIGH * ratio))
    picture.setDevicePixelRatio(ratio)
    picture.fill(pya.QColor(0, 0, 0, 0))
    red = pya.QColor(RED >> 16 & 255, RED >> 8 & 255, RED & 255, 230)
    back = paper >> 16 & 255, paper >> 8 & 255, paper & 255
    # Metal below a light one is easier to see and has to step back further.
    back = pya.QColor(*back, 204 if sum(back) > 382 else 140)
    painter = pya.QPainter(picture)
    try:
        for x, y, w, h, color in ((1, 1, _WIDE - 2, _HIGH - 2, back), (0, 0, _WIDE, 1, red),
                                  (0, _HIGH - 1, _WIDE, 1, red), (0, 1, 1, _HIGH - 2, red),
                                  (_WIDE - 1, 1, 1, _HIGH - 2, red), *((x, 3, 2, 2, red) for x in (4, 8, 12))):
            painter.fillRect(pya.QRectF(x, y, w, h), color)
    finally:
        painter.end()
    return picture
