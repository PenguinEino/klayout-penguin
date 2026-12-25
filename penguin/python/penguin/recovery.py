# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep a copy of unsaved layouts, and offer it after a crash.

The user's files are never written. Each running program owns one locked folder;
the system releases the lock even when the program is killed. A folder that has
copies but no lock therefore belongs to a program that ended without closing.
"""
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from . import bottom_line, schematic, verify
from .tech import pya
from .wording import say

CONFIG = "penguin-recovery-minutes"  # 0 turns the copies off.
MINUTES = 2
STILL, SLOW = 1, 5  # Seconds without a pointer movement before a copy is written. SLOW: it takes over 50 ms.


def interval():
    try:
        return float(pya.Application.instance().get_config(CONFIG) or MINUTES) * 60
    except ValueError:
        return MINUTES * 60


def _lock(folder, *, create=False):
    """An open, locked file, or None while another program owns this folder."""
    try:
        stream = (folder / "lock").open("w" if create else "r+")
    except OSError:
        return None  # Its owner is just creating it, or the place is not readable.
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        stream.close()
        return None
    return stream


class Copy:
    """One saved state of one layout. The JSON file is written last and names the others."""
    def __init__(self, record):
        self.record = record
        self.data = json.loads(record.read_text(encoding="utf-8"))
        self.layout = record.parent / self.data["layout"]
        self.sidecar = record.parent / self.data["sidecar"] if self.data["sidecar"] else None

    def __str__(self):
        at = datetime.fromtimestamp(self.data["time"]).strftime("%m-%d %H:%M")
        return " · ".join(filter(None, (self.data["cell"], at, self.data["filename"])))

    def check(self):
        for path, digest in ((self.layout, self.data["layout_sha256"]), (self.sidecar, self.data["sidecar_sha256"])):
            if path and (not path.is_file() or verify.digest(path) != digest):
                raise ValueError(say("控えのファイルが壊れています", "The recovery copy is damaged"))

    def delete(self):
        self.record.unlink(missing_ok=True)  # First, so that a half-deleted copy is not offered.
        for path in filter(None, (self.layout, self.sidecar)):
            path.unlink(missing_ok=True)


class Doc:
    """An open layout with changes that are not in its file."""
    def __init__(self, view, cv):
        self.view, self.layout = view, cv.layout()
        self.due = time.monotonic() + interval()
        self.state = self.copy = None
        self.seconds = 0


class Controller:
    def __init__(self, dock):
        self.dock = dock
        self.root = Path(pya.Application.instance().application_data_path()) / "recovery"
        self.folder = self.lock = None
        self.docs = []
        self.count = 0
        self.checked = 0
        self.pointer = None, 0
        self.closed = False
        self.offered = None  # [(folder, lock)] of programs that ended without closing.
        # Closing this window keeps the copies. The next start asks again.
        self.dialog = pya.QDialog(dock.window)
        self.dialog.windowTitle = say("保存していない作図", "Unsaved work")
        self.dialog.setMinimumWidth(420)
        col = pya.QVBoxLayout(self.dialog)
        self.text = pya.QLabel("")
        self.text.wordWrap = True
        col.addWidget(self.text)
        row = pya.QHBoxLayout()
        self.restore_button = pya.QPushButton(say("控えから戻す", "Restore"))
        self.restore_button.clicked += lambda *_: dock.call(self.restore)
        self.discard_button = pya.QPushButton(say("捨てる", "Discard"))
        self.discard_button.clicked += lambda *_: dock.call(self.discard)
        row.addStretch()
        row.addWidget(self.discard_button)
        row.addWidget(self.restore_button)
        self.restore_button.default = True
        col.addLayout(row)
        self.warning = bottom_line.Text(dock._message_changed)  # Stays until a copy can be written again.
        pya.QApplication.instance().aboutToQuit += self.close
        dock.window.destroyed += self.close

    def close(self, *_):
        """KLayout has asked about unsaved changes by now, so the copies have no more use."""
        if self.closed:
            return
        self.closed = True
        if self.lock:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.lock.close()
        for _, lock in self.offered or ():
            lock.close()

    # Writing copies

    def tick(self):
        now = time.monotonic()
        if self.closed or now - self.checked < .5:
            return
        self.checked = now
        if self.offered is None:
            self.find()
        try:
            self._follow()
            if interval() > 0:
                for doc in self.docs:
                    if now >= doc.due and self._idle(doc, now):
                        if self._write(doc):
                            break  # At most one in each tick.
        except Exception as exc:
            # Drawing goes on. The file of the user was not touched.
            for doc in self.docs:
                doc.due = max(doc.due, now + min(60, interval()))
            self.warning.text = say("控えを作れません。作図は続けられますが、早めに保存してください",
                                    "Cannot write a recovery copy. Save your work soon") + f" · {exc}"

    def _follow(self):
        """Forget layouts that were saved or closed, and find newly changed ones."""
        window, changed = self.dock.window, []
        for index in range(window.views()):
            view = window.view(index)
            for number in range(view.cellviews()):
                cv = view.cellview(number)
                if cv.is_valid() and cv.is_dirty():
                    changed.append((view, cv))
        docs = []
        for view, cv in changed:
            layout = cv.layout()
            if any(d.layout == layout for d in docs):
                continue
            doc = next((d for d in self.docs if not d.layout._destroyed() and d.layout == layout), None) or Doc(view, cv)
            doc.view, doc.cv = view, cv
            docs.append(doc)
        gone = [d for d in self.docs if d not in docs]
        self.docs = docs
        for doc in gone:
            if doc.copy:
                doc.copy.delete()

    def _idle(self, doc, now):
        position = pya.QCursor.pos
        position = position.x, position.y
        if position != self.pointer[0]:
            self.pointer = position, now
        app = pya.QApplication
        if doc.view.is_transacting() or app.mouseButtons().to_i():
            return False
        # A pointer that never rests must not put the copy off for ever.
        return now - self.pointer[1] >= (SLOW if doc.seconds > .05 else STILL) or now - doc.due > 2 * interval()

    def _editor(self, layout):
        return next((e for e in self.dock.editors if not e.view._destroyed() and not e.top._destroyed()
                     and e.top.layout() == layout), None)

    def _write(self, doc):
        ed = self._editor(doc.layout)
        state = ed and (ed.geometry_generation, id(ed.project))
        if state is not None and state == doc.state:
            doc.due = time.monotonic() + interval()
            return False
        if not self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            folder = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=self.root))
            self.lock, self.folder = _lock(folder, create=True), folder
        self.count += 1
        started = time.monotonic()
        layout = self.folder / f"{self.count}.oas"
        sidecar = self.folder / f"{self.count}.penguin.json" if ed and ed.project else None
        record = self.folder / f"{self.count}.json"
        staged = self.folder / f"{self.count}.tmp"
        try:
            options = pya.SaveLayoutOptions()
            options.format = "OASIS"
            doc.layout.write(str(layout), options)
            if sidecar:
                self._save_project(sidecar, ed)
            cell = ed.top if ed else doc.cv.cell
            data = dict(layout=layout.name, layout_sha256=verify.digest(layout),
                        sidecar=sidecar and sidecar.name, sidecar_sha256=sidecar and verify.digest(sidecar),
                        attached=bool(ed), cell=cell.name if cell else "", technology=doc.cv.technology,
                        filename=doc.cv.filename(), time=time.time())
            staged.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            staged.replace(record)
            copy = Copy(record)
        except BaseException:
            for path in filter(None, (record, staged, layout, sidecar)):
                path.unlink(missing_ok=True)
            raise
        previous, doc.copy = doc.copy, copy
        doc.seconds = time.monotonic() - started
        doc.state, doc.due = state, time.monotonic() + interval()
        if previous:
            previous.delete()
        self.warning.text = ""
        return True

    @staticmethod
    def _save_project(path, ed):
        try:
            schematic.save(path, ed.project, ed.top)
        except ValueError:
            # A damaged device has no complete binding. Keep the drawing anyway;
            # restoring says why the schematic cannot be attached.
            schematic.save(path, ed.project)

    # After a crash

    def find(self):
        self.offered = []
        for folder in sorted(self.root.glob("*/")) if self.root.is_dir() else ():
            lock = _lock(folder)
            if lock is None:
                continue
            if any(folder.glob("*[0-9].json")):
                self.offered.append((folder, lock))
            else:
                shutil.rmtree(folder, ignore_errors=True)
                lock.close()
        self.show()

    def copies(self):
        """(copy or None, record, reason) of everything on offer."""
        for folder, _ in self.offered or ():
            for record in sorted(folder.glob("*[0-9].json"), key=lambda p: int(p.stem)):
                try:
                    copy = Copy(record)
                    copy.check()
                    yield copy, record, ""
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    yield None, record, str(exc)

    def show(self):
        lines = [str(copy) if copy else say("壊れた控え", "Damaged copy") + f" · {record}"
                 for copy, record, _ in self.copies()]
        self.text.text = "\n".join([say("前回、保存しないで終わった作図の控えがあります。",
                                        "Unsaved work from a session that ended early:"), *lines])
        self.dialog.setVisible(bool(lines))

    def restore(self):
        """Open every copy in its own tab. The files it came from stay as they are."""
        done, failed = [], []
        for copy, record, reason in list(self.copies()):
            if copy:
                try:
                    reason = self._open(copy)
                    done.append(copy.data["cell"])
                    if not reason:
                        copy.delete()
                except Exception as exc:
                    reason = str(exc)
            if reason:
                failed.append(f"{copy.data['cell'] if copy else record} · {reason}")
        self._release()
        self.show()
        text = []
        if done:
            text.append(say("控えから戻しました: ", "Restored: ") + ", ".join(done)
                        + say("。元のファイルは変えていません。Export か名前を付けて保存で残してください",
                              ". The original files are unchanged. Use Export or Save As to keep this work"))
        if failed:
            text.append(say("戻せなかったものがあります。控えは残しています: ", "Not fully restored, the copy is kept: ")
                        + " / ".join(failed))
        self.dock.say("\n".join(text), bool(failed))

    def _open(self, copy):
        """Open one copy. Returns why its schematic could not be attached, if so."""
        dock, data = self.dock, copy.data
        cv = dock.window.create_layout(data["technology"], 1)
        view = dock.window.current_view()
        try:
            cv.layout().read(str(copy.layout))
            cell = cv.layout().cell(data["cell"])
            if cell is not None:
                cv.cell = cell
        except Exception:
            dock.window.close_current_view()
            raise
        view.add_missing_layers()
        view.max_hier()
        view.zoom_fit()
        reason = ""
        if data["attached"]:
            try:
                project = schematic.load(copy.sidecar, cell) if copy.sidecar else None
                dock.add_editor(view, cell, project)
            except (ValueError, RuntimeError, OSError) as exc:
                reason = say("レイアウトは開きましたが、回路図と対応付けられません",
                             "The layout is open, but its schematic cannot be attached") + f" · {exc}"
        # Protect the restored work again before its old copy goes away.
        self._follow()
        self._write(next(d for d in self.docs if d.layout == cv.layout()))
        return reason

    def discard(self):
        for folder, _ in self.offered:
            for path in folder.glob("*[0-9].json"):
                path.unlink(missing_ok=True)
        self._release()
        self.show()
        self.dock.say(say("控えを捨てました。元のファイルは変えていません", "Discarded the copies. The original files are unchanged"))

    def _release(self):
        """Drop the folders that have no copy left."""
        kept = []
        for folder, lock in self.offered:
            if any(folder.glob("*[0-9].json")):
                kept.append((folder, lock))
            else:
                shutil.rmtree(folder, ignore_errors=True)
                lock.close()
        self.offered = kept
