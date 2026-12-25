# SPDX-License-Identifier: GPL-3.0-or-later
"""Follow a save: keep the schematic beside the file, and verify in the background.

KLayout does not tell of File > Save, so Penguin looks at the file.
Only the verdict in the bottom line changes.

The decks and the comparison are those of DRC and LVS. Nothing opens by itself.
A later edit withdraws the run: an old result is never shown as a pass.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from . import programs, streams, unconnected, verify
from .tech import pya
from .wording import reason, say

CONFIG = "penguin-verify-on-save"
LIMIT = 30  # Seconds. Larger designs are verified only on request.


def _stat(name):
    try:
        info = os.stat(name) if name else None
    except OSError:
        return None
    return info and (name, info.st_mtime_ns, info.st_size)


def _stamp(ed):
    """Identity of the layout file of this design, or None before the first save.

    The panel can hold further layouts, and one of them can be the active one.
    """
    try:
        layout = ed.top.layout()
        cells = map(ed.view.cellview, range(ed.view.cellviews()))
        return _stat(next((cv.filename() for cv in cells if cv.is_valid() and cv.layout() == layout), None))
    except RuntimeError:
        return None


def finished_note(ed):
    return say(f"検証が終わりました。Edit cell で {ed.top.name} に戻すと結果が出ます",
               f"Verification finished. Return to {ed.top.name} with Edit cell to see the result")


class Run:
    """One worker process and its folder."""
    def __init__(self, ed, root):
        self.generation, self.project = ed.geometry_generation, ed.project
        self.folder = Path(tempfile.mkdtemp(prefix="save-", dir=root))
        self.started = time.monotonic()
        self.report = None
        layout = self.folder / "saved.gds"
        self.revision = verify.write_snapshot(ed.top, layout)
        request = dict(layout=str(layout), folder=str(self.folder), revision=self.revision,
                       project=ed.project, editor=os.getpid())
        (self.folder / "request.json").write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
        env = dict(os.environ, KLAYOUT_HOME=str(self.folder / "home"))
        # Not -b: it skips the PDK macro that registers the PCells the devices are compared with.
        with (self.folder / "log").open("wb") as log:
            self.process = subprocess.Popen(
                [programs.klayout() or "klayout", "-zz", "-nc", "-r", str(Path(__file__).resolve().with_name("save_worker.py"))],
                env=env, cwd=self.folder, start_new_session=True, stdout=log, stderr=subprocess.STDOUT)

    @property
    def seconds(self):
        return time.monotonic() - self.started

    def poll(self):
        if self.report is None and self.process.poll() is not None:
            path = self.folder / "response.json"
            if not path.is_file():
                raise ValueError(f"Verification worker failed ({self.process.returncode})")
            answer = json.loads(path.read_text(encoding="utf-8"))
            if "error" in answer:
                raise ValueError(answer["error"])
            self.report = answer["report"]
        return self.report

    def stop(self):
        # The worker ends its decks itself. Waiting here would block the editor.
        if self.process.poll() is None:
            (self.folder / "stop").touch()

    def current(self, ed):
        """Is the design still the one that was saved?"""
        if ed.project != self.project:
            return False
        if ed.geometry_generation != self.generation:
            if verify.revision(ed.top) != self.revision:
                return False
            self.generation = ed.geometry_generation
        return True


class Controller:
    def __init__(self, dock):
        self.dock = dock
        self.seen, self.waiting, self.runs, self.kept = {}, set(), {}, {}
        self.stopped = []
        self.notes = {}  # Why there is no result. Kept apart from the headline, which an edit resets.
        self.slow = {}  # Editor -> seconds that a run has taken.
        self.root = None
        self.box = pya.QCheckBox(say("保存したら検証する", "Verify after saving"))
        self.box.toolTip = say("レイアウトを保存すると、裏で DRC と LVS を実行し、下の行に結果を出します。",
                               "Run DRC and LVS in the background after each save and show the result in the bottom line.")
        self.box.checked = pya.Application.instance().get_config(CONFIG) != "false"
        self.box.toggled += self.toggle

    @property
    def enabled(self):
        return self.box.checked

    def toggle(self, on):
        pya.Application.instance().set_config(CONFIG, "true" if on else "false")
        for table in (self.slow, self.waiting, self.notes):
            table.clear()
        if not on:
            for ed in list(self.runs):
                self.stop(ed, say("保存時の検証を止めました", "Verification after saving is off"))

    def progress(self, ed):
        run = self.runs.get(ed)
        if not run:
            return self.notes.get(ed, "")
        if run.report is not None and self.dock.ed is not ed:  # A child cell is shown.
            return finished_note(ed)
        return say("保存したレイアウトを検証しています…", "Verifying the saved layout…") + f" {int(run.seconds)} s"

    def stop(self, ed, text=""):
        run = self.runs.pop(ed, None)
        if run:
            run.stop()
            self.stopped.append(run)
        self.notes[ed] = text

    def forget(self, ed):
        self.closing(ed)
        self.stop(ed)
        self.waiting.discard(ed)
        for table in (self.seen, self.slow, self.kept, self.notes):
            table.pop(ed, None)

    def shutdown(self):
        for ed in list(self.seen):
            self.closing(ed)
        for ed in list(self.runs):
            self.stop(ed)

    def saved(self, ed):
        """A save that KLayout does not report itself, such as Export."""
        self.seen[ed] = _stamp(ed)
        if self.enabled and ed.project:
            self.waiting.add(ed)

    def follow(self, ed, name, live):
        """The stock save writes only the layout. Without the sidecar, Attach finds no schematic."""
        if not ed.project:
            return
        try:
            if live:
                ed.sync_project()
            streams.follow(name, ed.project, dict(getattr(ed, "places", {})), live)
        except (ValueError, RuntimeError, OSError) as exc:
            self.dock.say(say(f"{Path(name).name} の隣に、回路図との対応を書けませんでした。Export で保存し直してください · ",
                              f"No link to the schematic beside {Path(name).name}. Save it again with Export · ")
                          + str(exc), True)

    def closing(self, ed):
        """A save just before the design is closed, which no tick has seen."""
        seen = self.seen.pop(ed, None)
        now = _stat(seen and seen[0])
        if now and now != seen:
            self.follow(ed, seen[0], None)

    def finished(self, ed, seconds):
        """Both checks were fast enough on request, so saving may start them again. One alone (None) tells nothing."""
        self.notes.pop(ed, None)
        if seconds is not None and seconds < LIMIT:
            self.slow.pop(ed, None)

    def tick(self):
        for run in self.stopped[:]:
            if run.process.poll() is not None:
                self.stopped.remove(run)
                shutil.rmtree(run.folder, ignore_errors=True)
        dock = self.dock
        for ed in dock.editors:
            if ed.parent or ed.view._destroyed() or ed.view.is_transacting():
                continue
            stamp = _stamp(ed)
            if self.seen.setdefault(ed, stamp) != stamp:
                self.saved(ed)
                if stamp:
                    self.follow(ed, stamp[0], ed)
        for ed in list(self.runs):
            self._poll(ed, self.runs[ed])
        ed = dock.ed and (dock.ed.parent or dock.ed)  # A save from a child cell writes the whole layout.
        if (ed in self.waiting and not ed.view.is_transacting() and ed not in dock.jobs
                and not dock.restore.worker):
            self.waiting.discard(ed)
            self._start(ed)

    def _start(self, ed):
        dock = self.dock
        self.stop(ed)
        if ed in self.slow:
            self.notes[ed] = self._too_slow(ed)
            return
        report = dock.report if dock.owner is ed else None
        if report and report["layout_sha256"] == verify.revision(ed.top):
            return  # This very layout has a result.
        try:
            # A damaged layout is what the explained result is for.
            ed.fresh(allow_repair=True)
            if self.root is None:
                self.root = tempfile.TemporaryDirectory(prefix="penguin-save-", ignore_cleanup_errors=True)
            run = Run(ed, self.root.name)
        except (ValueError, RuntimeError, OSError) as exc:
            self.notes[ed] = say("保存時の検証を始められません", "Cannot verify after saving") + f" · {reason(exc)}"
            return
        if ed is dock.ed:
            dock.invalidate_report("Verification incomplete")
        self.runs[ed] = run

    def _too_slow(self, ed):
        return say(f"検証に {self.slow[ed]:.0f} 秒以上かかるので、保存時の検証を休んでいます。DRC と LVS を押すと検証します",
                   f"Verification takes over {self.slow[ed]:.0f} s, so saving does not start it. Press DRC and LVS")

    def _poll(self, ed, run):
        dock = self.dock
        if ed in dock.jobs or ed is dock.ed and dock.restore.worker:
            return self.stop(ed)  # A requested verification replaces this one.
        if ed.view.is_transacting():
            return
        try:
            if not run.current(ed):
                return self.stop(ed, say("保存した後に編集されました。もう一度保存すると検証します",
                                         "Edited after saving. Save again to verify"))
            if run.report is None and run.seconds > LIMIT:
                self.slow[ed] = run.seconds
                return self.stop(ed, self._too_slow(ed))
            report = run.poll()
            if report is None or ed is not dock.ed or ed.view != dock.window.current_view():
                return  # Publish when this design is shown again.
            if dock.view_context(ed.view)[0] is not ed or ed.view.active_cellview().context_path:
                return
            def validate(report):
                ed.fresh(allow_repair=not report["lvs_match"])
                if verify.revision(ed.top) != report["layout_sha256"] or ed.project != run.project:
                    raise ValueError("Layout or schematic changed")
            dock.publish(ed, report, run.project, validate)
        except Exception as exc:
            return self.stop(ed, say("保存時の検証に失敗しました", "Verification after saving failed") + f" · {reason(exc)}")
        del self.runs[ed]
        previous, self.kept[ed] = self.kept.get(ed), run
        if previous:
            shutil.rmtree(previous.folder, ignore_errors=True)
        # "Verify again" works at once. These files go away with the program.
        dock.verify_folders.setdefault(ed, Path(self.root.name) / "requested")
        state = "DRC {} · LVS {}".format(report["drc_count"], verify.signoff.summary(report)) + unconnected.summary(ed, report)
        repair = say(" · Findings で直し方を見られます", " · Findings shows how to repair it")
        dock.results.text = (say("保存時の検証", "Verified after saving") + " · " + state
                             + (repair if report["drc_count"] or not report["lvs_match"] else ""))
