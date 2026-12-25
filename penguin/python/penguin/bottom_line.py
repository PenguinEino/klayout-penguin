# SPDX-License-Identifier: GPL-3.0-or-later
"""What Penguin says in KLayout's own bottom line (#536).

At the right end stands the verdict of the official checks in a few words. Pressing it opens
Findings. A refusal or the outcome of a command takes the place of KLayout's messages
for a while. Nothing here has the width of its text, so the canvas keeps its size.
"""
import time

from . import verify
from .tech import pya
from .wording import say

READ = 10  # Seconds for which the outcome of a command stays. A refusal stays until it is over.
WIDEST = "Name 1 · DRC 999 · LVS mismatch · Mask 999"


def clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


class Text:
    """A text that Penguin keeps. The bottom line looks at it again after each change."""
    def __init__(self, changed, text=""):
        self._changed = lambda: None
        self.text, self.toolTip, self.styleSheet = text, "", ""
        self._changed = changed

    def __setattr__(self, name, value):
        self.set(**{name: value})

    def set(self, **values):
        """Several at once, for one look."""
        changed = any(k != "_changed" and getattr(self, k, None) != v for k, v in values.items())
        for name, value in values.items():
            super().__setattr__(name, value)
        if changed:
            self._changed()


class Label(pya.QLabel):
    """One line that ends in … where the room ends."""
    def __init__(self, parent):
        super().__init__(parent)
        self.full = ""
        self.setSizePolicy(pya.QSizePolicy.Ignored, pya.QSizePolicy.Preferred)
        self.textFormat = pya.Qt.PlainText

    def put(self, text):
        self.full = " ".join(text.split())
        self.fit()

    def fit(self):
        shown = self.fontMetrics().elidedText(self.full, pya.Qt.ElideRight, max(0, self.width - 8))
        if self.text != shown:
            self.text = shown

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class BottomLine:
    def __init__(self, panel):
        self.panel = panel
        self.bar = bar = panel.window.statusBar
        self.stock = next(w for w in bar.children() if w is not None and w.objectName == "msg_label")
        self.message = Label(bar)
        self.message.objectName = "penguin_message"
        self.message.setMaximumHeight(self.stock.height)
        self.message.margin = 0
        bar.insertWidget(4, self.message, 1)  # Beside the messages of KLayout.
        self.message.hide()
        self.verdict = button = pya.QPushButton(bar)
        button.objectName = "penguin_verdict"
        button.flat = True
        button.focusPolicy = pya.Qt.NoFocus
        button.setStyleSheet("QPushButton { font-weight: bold; border: none; padding: 0 4px; text-align: right; }"
                             "QPushButton:hover:enabled { text-decoration: underline; }")
        button.clicked += lambda *_: panel.call(panel.show_findings)
        button.ensurePolished()
        button.setFixedSize(button.fontMetrics().horizontalAdvance(WIDEST) + 16, max(1, self.stock.sizeHint.height))
        bar.insertPermanentWidget(0, button)
        self.said, self.since = None, 0
        self.refusals = None  # How many KLayout had shown by itself at that time.
        self.noted = ""

    def note(self, text):
        """A hint for a moment, among the messages of KLayout."""
        if text != self.noted:
            self.noted = text
            if text:
                self.panel.window.message(text, 1000 * READ)

    def show(self):
        self.show_message()
        self.show_verdict()

    def show_message(self):
        panel = self.panel
        source = panel.status if panel.details.checked else panel.notice
        text, tip, bad = source.text, source.toolTip or source.text, bool(source.styleSheet)
        if (text, bad) != self.said:
            self.said, self.since, self.refusals = (text, bad), time.monotonic(), self.stock.property("refusals")
        if text and not bad and (text == panel.idle_text() or self.stock.property("refusals") != self.refusals
                                 or not panel.details.checked and time.monotonic() - self.since > READ):
            text = ""  # KLayout's own messages are of more use.
        if not text and panel.recovery.warning.text:
            text, tip, bad = panel.recovery.warning.text, panel.recovery.warning.text, True
        if not text and panel.window.current_view() is None:
            text = tip = panel.nothing_open()
        line = self.message
        if text != line.full:
            line.put(text)
        if line.toolTip != tip:
            line.toolTip = tip
        style = "background: #8b271e; color: white;" if bad and text else ""
        if line.styleSheet != style:
            line.styleSheet = style
        if line.isHidden() == bool(text):
            self.stock.setVisible(not text)
            line.setVisible(bool(text))

    def show_verdict(self):
        panel, button = self.panel, self.verdict
        text, tip = self.short()
        shown = button.fontMetrics().elidedText(text, pya.Qt.ElideRight, button.width - 8)
        if button.text != shown:
            button.text = shown
        if button.toolTip != tip:
            button.toolTip = tip
        if button.isEnabled() != (panel.window.current_view() is not None):
            button.setEnabled(not button.isEnabled())

    def short(self):
        """The verdict or the progress in a few words, and all of it for the tool tip."""
        panel = self.panel
        root = panel.ed and (panel.ed.parent or panel.ed)
        job, run, worker = panel.jobs.get(root), panel.on_save.runs.get(root), panel.restore.worker
        tip = "\n".join(filter(None, (panel.results.text, panel.progress.text)))
        if worker:
            return say("照合中", "Checking") + " " + clock(time.monotonic() - worker.started), tip
        if job and job.result is None:
            return (f"{job.stage_name} {clock(time.monotonic() - job.started)}",
                    panel.progress.text + "\n" + say("同じボタンをもう一度押すと止まります", "Press the same button again to stop"))
        if run and run.report is None:
            return "DRC + LVS " + clock(run.seconds), panel.progress.text
        report = panel.report
        return verify.short(report), tip + "\n" + say("押すと、結果の一覧が開きます", "Press to open Findings")
