# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with KLayout -zz -nc -r, including from the Windows package."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from penguin import programs, system

if not __debug__:
    raise RuntimeError("test_system requires assertions. Disable Python optimization.")

SCRIPT = '''
import os, pathlib, subprocess, time
from penguin import system
folder = pathlib.Path(os.environ["SYSTEM_FOLDER"])
role = os.environ["SYSTEM_ROLE"]
if role == "owner":
    worker = system.start({command!r}, env=dict(os.environ, SYSTEM_ROLE="worker"))
    while not (folder / "crash").exists():
        time.sleep(.02)
    os._exit(7)  # No Python cleanup.
if role == "worker":
    subprocess.Popen({command!r}, env=dict(os.environ, SYSTEM_ROLE="deck"))
lock = (folder / role).open("w")
system.lock(lock)
(folder / (role + ".ready")).touch()
for tick in range(6000):
    if role == "worker" and (folder / "fail").exists():
        os._exit(9)
    if (folder / "done").exists():
        break
    time.sleep(.02)
'''


def until(condition, seconds=60):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "Timed out waiting for the worker or its deck"
        time.sleep(.05)


def available(path):
    with path.open("r+") as stream:
        try:
            system.lock(stream)
        except OSError:
            return False
        return True


def family(folder, crash=False, fail=False):
    """A worker starts a deck. Neither may survive cancellation or the loss of its Windows job."""
    folder.mkdir()
    script = folder / "sleep.py"
    command = [programs.klayout(), "-zz", "-nc", "-r", str(script)]
    script.write_text(SCRIPT.format(command=command), encoding="utf-8")
    env = dict(os.environ, SYSTEM_FOLDER=str(folder), SYSTEM_ROLE="owner" if crash else "worker")
    if sys.platform.startswith("linux"):
        # KLayout decodes argv with setlocale(LC_ALL, ""). The Nix test
        # machine has C.UTF-8 but may lack the desktop's ja_JP locale.
        env["LC_ALL"] = "C.UTF-8"
    locks = [folder / role for role in ("worker", "deck")]
    with (folder / "log").open("wb") as log:
        process = system.start(command, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        until(lambda: process.poll() is not None or all(p.with_suffix(".ready").exists() for p in locks))
        assert process.returncode is None, (folder / "log").read_bytes()[-1000:]
        assert not any(map(available, locks))
        if fail:
            (folder / "fail").touch()
            until(lambda: system.worker_status(process) is not None)
            assert system.worker_status(process) == 9
            programs.stop_child(process)
            assert process.wait(timeout=30) == 9
        elif crash:
            (folder / "crash").touch()
            assert process.wait(timeout=30) == 7
        else:
            programs.stop_child(process)
            assert process.wait(timeout=30) != 0
        until(lambda: all(map(available, locks)), seconds=5)
    finally:
        (folder / "done").touch()
        programs.stop_child(process)
        process.wait(timeout=30)


def processes(root):
    def probe():
        result = yield [programs.klayout(), "-v"], dict(timeout=30)
        assert result.returncode == 0 and result.stdout.startswith("KLayout "), result

    programs.finish(probe())
    for child, _ in programs.pending(probe()):
        child.wait(timeout=30)
    family(root / "日本語 と空白")
    family(root / "failed", fail=True)
    if system.WINDOWS:
        family(root / "crash", crash=True)
    else:
        assert not system.orphaned(os.getppid()) and system.orphaned(-1)


def locks(root):
    folder = root / "locked"
    folder.mkdir()
    (folder / "copy.gds").write_bytes(b"layout")
    mine = (folder / "lock").open("w")
    system.lock(mine)
    assert not available(folder / "lock")
    system.remove_locked(folder, mine)
    assert mine.closed and not folder.exists()


def files(root):
    old, new, backup = root / "old", root / "new", root / "backup"
    old.write_text("1")
    new.write_text("2")
    system.keep(old, backup)
    reader = old.open()  # Windows denies replacement until the reader closes.
    timer = threading.Timer(.2, reader.close)
    timer.start()
    try:
        system.replace(new, old)
    finally:
        timer.join()
    assert (old.read_text(), backup.read_text(), new.exists()) == ("2", "1", False)
    system.unlink(old)
    system.unlink(old)
    assert not old.exists()
    # Simulate an export volume without hard links, also in Unix CI.
    with patch.object(system, "WINDOWS", True), patch.object(os, "link", side_effect=OSError):
        system.keep(backup, old)
        backup.write_text("3")
        assert old.read_text() == "1"
    before = system.file_version(old)
    assert system.file_version(old) == before
    time.sleep(.05)
    old.write_text("4")
    os.utime(old, ns=(before[3], before[3]))
    assert system.file_version(old) != before


with tempfile.TemporaryDirectory(prefix="penguin-system-") as name:
    for check in (processes, locks, files):
        check(Path(name))
        print("PASS", check.__name__, "on", sys.platform, flush=True)
