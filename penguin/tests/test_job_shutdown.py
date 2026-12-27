# SPDX-License-Identifier: GPL-3.0-or-later
"""Normal KLayout teardown must reap both real decks before Python exits."""
import atexit
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

import pya
from penguin import ui, verify

package = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(package / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
from verification_steps import launched


def launch(root):
    verify.side_by_side = lambda: True  # Also on a machine with few cores.
    dock = ui.panel
    paths = examples.make(root)
    tabs = []
    for key in ("inv", "mirror"):
        ed = dock.generate(paths[key])
        assert isinstance(ed.guard, pya.EditorCheck) and hasattr(ed.view, "on_geometry_changed")
        generation = ed.geometry_generation
        channels.place_and_route(dock)
        assert ed.geometry_generation > generation and not ed.issues
        tabs.append(dock.window.current_view_index)
    layout = root / "restore.gds"
    dock.save(layout)
    dock.window.load_layout(str(layout), 1)
    dock.attach()
    restore_tab = dock.window.current_view_index
    report = verify.run(dock.ed.top, dock.ed.project, root)
    assert report["lvs_match"] and not report["drc_count"]
    for index in tabs:
        dock.window.current_view_index = index
        dock.tick()
        dock.run_verify(root)
        for process in launched(dock).processes:
            os.kill(process.pid, signal.SIGSTOP)
    jobs = tuple(dock.jobs.values())
    assert len(jobs) == 2 and all(j.stage == 0 and [p.poll() for p in j.processes] == [None, None] for j in jobs)
    dock.window.current_view_index = restore_tab
    dock.tick()
    dock.restore.start(Path(report["directory"]) / "result.json")
    worker = dock.restore.worker
    os.killpg(worker.process.pid, signal.SIGSTOP)
    assert worker.process.poll() is None and len(dock.jobs) == 2
    print("Native EditorCheck and geometry signals, two jobs with DRC and LVS active and a restore", flush=True)

    @atexit.register
    def observe():
        # Read cached return codes only. A poll or wait here could conceal
        # a missing reap in the application shutdown handler.
        rows = [(j.cell, p.pid, p.returncode, j.cancelled, j.directory.name) for j in jobs for p in j.processes]
        (root / "shutdown.json").write_text(json.dumps(rows))
        (root / "restore.json").write_text(json.dumps(
            [worker.process.pid, worker.process.returncode, worker.work.exists()]))

    # Return normally without stopping timers, cancelling jobs or closing tabs.


def check():
    root = Path(tempfile.mkdtemp(prefix="shutdown-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
    sibling = subprocess.Popen(["/bin/sleep", "300"])
    try:
        env = dict(os.environ, PENGUIN_SHUTDOWN_ROOT=str(root), KLAYOUT_HOME=str(root / "home"))
        (root / "home").mkdir()
        subprocess.run(["klayout", "-e", "-nc", "-z", "-rm", str(package / "start.py"),
                        "-r", str(Path(__file__).resolve())], env=env, timeout=120, check=True)
        rows = json.loads((root / "shutdown.json").read_text())
        assert {r[0] for r in rows} == {"INV_X1", "CurrentMirror"} and len(rows) == 4
        for cell, pid, code, cancelled, name in rows:
            assert cancelled and code == -signal.SIGKILL, rows
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                pass
            else:
                raise AssertionError(f"Deck process {pid} survived KLayout")
            directory = root / name
            assert (directory / ".incomplete").is_file()
            assert not (directory / "result.json").exists()
            print(cell, name, "reaped", code, "incomplete PASS", flush=True)
        pid, code, exists = json.loads((root / "restore.json").read_text())
        assert code == -signal.SIGKILL and not exists, (pid, code, exists)
        print("Restore reaped, private work directory removed PASS", flush=True)
        assert sibling.poll() is None
        print("Normal exit with two jobs, unrelated process alive PASS", flush=True)
    finally:
        sibling.terminate()
        sibling.wait()


if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
    raise RuntimeError("Use QT_QPA_PLATFORM=offscreen")
if "PENGUIN_SHUTDOWN_ROOT" in os.environ:
    launch(Path(os.environ["PENGUIN_SHUTDOWN_ROOT"]))
else:
    check()
