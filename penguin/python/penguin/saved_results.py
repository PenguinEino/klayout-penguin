# SPDX-License-Identifier: GPL-3.0-or-later
"""Reconcile a selected result in an isolated KLayout process."""
import atexit
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from . import programs, schematic, streams, strict_audit, unconnected, verify
from .tech import current, pya
from .wording import reason, say


def _request(ed, path):
    ed.fresh()
    if ed.parent or not ed.project or ed.view.is_transacting():
        raise ValueError("Attach the exported top cell and its schematic first")
    if os.environ.get("PDK") != current().name or not os.environ.get("PDK_ROOT"):
        raise ValueError("Open the matching PDK shell")
    name = ed.view.active_cellview().filename()
    if not name:
        raise ValueError(say("検証した GDS か OASIS を開き、Attach を押してから選んでください",
                             "Open the verified GDS or OASIS and press Attach first"))
    sidecar = streams.sidecar(name)
    if path.name != "result.json" or not path.is_file() or path.is_symlink():
        raise ValueError("Select the original verification folder's result.json")
    path = path.resolve(strict=True)
    if os.path.lexists(path.parent / ".incomplete"):
        raise ValueError("Verification incomplete or cancelled")
    watched = {str(f): verify.digest(f) for f in (path, sidecar)}
    # Only the attached editor supplies Xschem input and the layout revision.
    schematic.validate_reference(ed.project)
    saved = strict_audit.read_json(sidecar)
    digest, _ = schematic.split(saved)
    if (ed.top.name != ed.project["cell"] or not schematic.is_bound(ed.top, ed.project, digest)
            or saved != ed.project):
        raise ValueError("Exported project differs from attached schematic")
    return dict(run=str(path.parent), watched=watched, project=ed.project, revision=verify.revision(ed.top))


class Worker:
    def __init__(self, ed, path):
        self.owner = ed
        self.generation = ed.geometry_generation
        self.path = path
        self.request = json.dumps(_request(ed, path), sort_keys=True, allow_nan=False)
        self.temp = tempfile.TemporaryDirectory(prefix="penguin-restore-")
        self.work = Path(self.temp.name).resolve()
        self.started = time.monotonic()
        try:
            (self.work / "request.json").write_text(self.request)
            env = dict(os.environ, TMPDIR=str(self.work), KLAYOUT_HOME=str(self.work / "home"))
            # Not -b: it skips the PDK macro that registers the PCells.
            # The deck and Xschem inherit this dedicated process group.
            with (self.work / "log").open("wb") as log:
                self.process = subprocess.Popen(
                    [programs.klayout() or "klayout", "-zz", "-nc", "-r", str(Path(__file__).resolve().with_name("restore_worker.py"))],
                    env=env, cwd=self.work, start_new_session=True, stdout=log, stderr=subprocess.STDOUT)
        except Exception:
            self.temp.cleanup()
            raise
        atexit.register(self.close)

    def close(self):
        atexit.unregister(self.close)
        try:
            programs.stop_group(self.process)
        except ProcessLookupError:
            pass
        self.process.wait(timeout=1)
        self.temp.cleanup()

    def poll(self, panel):
        ed = panel.require()
        if (ed is not self.owner or ed.geometry_generation != self.generation or ed.view.is_transacting()
                or panel.job or ed.dirty):
            raise ValueError("Design changed during audit")
        elapsed = time.monotonic() - self.started
        if elapsed > 300:
            raise ValueError("Saved result check timed out")
        status = self.process.poll()
        if status is None:
            stage = self.work / "stage"
            label = stage.read_text() if stage.exists() else "Starting saved result check"
            panel.results.text = f"{label} · {int(elapsed)} s"
            return None
        if status or not (self.work / "response.json").is_file():
            raise ValueError(f"Saved result worker failed ({status})")
        result = strict_audit.read_json(self.work / "response.json")
        if "error" in result:
            raise ValueError(result["error"])
        report = result["report"]
        stamp = panel.file_versions(report)
        if stamp != tuple(map(tuple, result["stamp"])):
            raise ValueError("Files changed during audit")
        return report, stamp


class Controller:
    def __init__(self, panel):
        self.panel = panel
        self.exiting = False
        self.worker = None
        pya.QApplication.instance().aboutToQuit += self.quit
        panel.window.destroyed += self.quit

    def quit(self, *_):
        self.exiting = True
        self.shutdown()

    def shutdown(self):
        worker, self.worker = self.worker, None
        if worker:
            worker.close()
            if not self.exiting and not worker.owner.view._destroyed():
                worker.owner.view.on_cellview_changed -= self.cancel

    def toggle(self):
        """One menu item starts the check of a saved result and stops it."""
        if self.worker:
            self.cancel()
        else:
            self.open()

    def cancel(self, *_):
        if self.worker:
            self.shutdown()
            self.panel.update_progress()
            self.panel.invalidate_report("Saved result check stopped")
            self.panel.say("Saved result check stopped")

    def open(self):
        if self.exiting or self.panel.job or self.worker:
            raise ValueError("Wait for the running verification")
        selected = pya.FileDialog.get_open_file_name("Open saved verification", "", "Verification (result.json)")
        if selected:
            self.start(Path(str(selected)))

    def start(self, path):
        panel = self.panel
        if self.exiting or panel.job or self.worker:
            raise ValueError("Wait for the running verification")
        panel.invalidate_report("Checking saved verification…")
        try:
            ed = panel.require()
            self.worker = Worker(ed, path)
            ed.view.on_cellview_changed += self.cancel
            panel.update_progress()
            panel.say("Checking saved verification…", short="")
        except Exception as exc:
            self.failed(exc)

    def failed(self, exc):
        self.cancel()
        self.panel.invalidate_report("Saved result invalid · rerun DRC and LVS")
        raise ValueError(f"Cannot restore · {reason(exc)} · rerun DRC and LVS") from exc

    def poll(self):
        if not self.worker:
            return
        panel = self.panel
        worker = self.worker
        try:
            result = worker.poll(panel)
            if result is None or self.worker is not worker:
                return
            self.shutdown()
            panel.verify_notes.pop(worker.owner, None)
            panel.update_progress()
            # Last synchronous check, before publishing even for one tick.
            # The worker cannot observe changes made to the live editor.
            ed = panel.require()
            live = _request(ed, worker.path)
            if (self.exiting or ed is not worker.owner or panel.job or ed.dirty
                    or ed.geometry_generation != worker.generation
                    or live["revision"] != result[0]["layout_sha256"]
                    or json.dumps(live, sort_keys=True, allow_nan=False) != worker.request):
                raise ValueError("Design or verification changed during audit")
            panel.check_publication(ed, result[0], result[1], worker.generation, live["project"])
        except Exception as exc:
            self.failed(exc)
        panel.owner = ed
        panel.report, panel.report_files = result
        panel.report_seconds = None  # Not run here. DRC or LVS alone does not add to it, and stands alone.
        panel.results.text = "Restored · DRC 0 · LVS " + verify.signoff.summary(panel.report)
        panel.results.text += unconnected.summary(ed, panel.report)
        panel.say("Restored after strict audit · " + panel.report["directory"], report=True, short="")
