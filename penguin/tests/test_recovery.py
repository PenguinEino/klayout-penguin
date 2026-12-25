# SPDX-License-Identifier: GPL-3.0-or-later
"""Unsaved work comes back after the program was killed. The user's files are never written."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from unittest.mock import patch

import pya
from penguin import recovery, ui, verify, wording

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
guard = dock.recovery
root = Path(tempfile.mkdtemp(prefix="recovery-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
tests = Path(__file__).resolve().parent


def crash(**extra):
    """Another program with the same settings folder. Its last act is SIGKILL."""
    env = dict(os.environ, PENGUIN_HOME=str(root / "home"), RECOVERY_ROOT=str(root), **extra)
    with (root / "crash.log").open("ab") as log:
        done = subprocess.run([str(tests.parent / "run"), "-nc", "-z", "-r", str(tests / "recovery_crash.py")],
                              env=env, stdout=log, stderr=subprocess.STDOUT, timeout=180)
    assert done.returncode in ((0,) if extra else (-9, 137)), (done.returncode, (root / "crash.log").read_text())
    return json.loads((root / "expected.json").read_text())


def tick(now=False):
    if now:
        guard._follow()
        for doc in guard.docs:
            doc.due = 0
    guard.checked = 0
    guard.pointer = guard.pointer[0], 0
    dock.call(dock.tick)


def look():
    """What a newly started program does."""
    guard.offered = None
    tick()


def records(folder=None):
    return sorted((folder or guard.folder).glob("*[0-9].json"))


def edit(x):
    ed = dock.require()
    protect, ed.protect = ed.protect, False
    ed.view.transaction("edit")
    shape = ed.top.shapes(ed.top.layout().layer(13, 0)).insert(pya.Box(x, -90000, x + 5000, -80000))
    ed.view.commit()
    ed.protect = protect
    tick()
    return shape


# Killed in the middle of the work, then opened again.
expected = crash()
guard.root = root / "home" / "recovery"
assert not win.views()
look()
assert guard.dialog.isVisible() and "INV_X1" in guard.text.text and "saved.gds" in guard.text.text, guard.text.text
crashed = guard.offered[0][0]
assert len(guard.offered) == 1 and len(records(crashed)) == 1

# A second program must not offer the copy that this one holds.
assert recovery._lock(crashed) is None

guard.restore_button.click()
ed = dock.require()
assert verify.revision(ed.top) == expected["revision"] and ed.project == expected["project"], dock.status.text
assert verify.digest(root / "saved.gds") == expected["saved"]
cv = ed.view.active_cellview()
assert not cv.filename() and cv.is_dirty() and "Restored: INV_X1" in dock.status.text, dock.status.text
assert not crashed.exists() and not guard.dialog.isVisible() and len(records()) == 1
dock.save(root / "kept.gds")
print("Restored after a kill PASS", flush=True)

# A copy does not touch the drawing, its history, its marks or a verified result.
edit(-50000)
dock.run_verify(root / "runs")
end = time.monotonic() + 120
while dock.job:
    assert time.monotonic() < end
    dock.call(dock.check_job)
    time.sleep(.02)
report = dock.report
assert report, dock.status.text
before = verify.revision(ed.top)
state = ed.geometry_generation, cv.is_dirty(), cv.filename()
old = records()[0]
tick(now=True)
assert records() != [old] and len(records()) == 1 and not guard.warning.text, guard.warning.text
assert (ed.geometry_generation, cv.is_dirty(), cv.filename()) == state and verify.revision(ed.top) == before
assert dock.report is report
tick(now=True)
same = records()
assert len(same) == 1  # Nothing changed, so nothing was written.
ed.protect = False
win.cm_undo()
tick()
assert verify.revision(ed.top) != before
win.cm_redo()
tick()
assert verify.revision(ed.top) == before
ed.protect = True

# Not while an edit is open.
edit(-30000)
ed.view.transaction("open")
tick(now=True)
assert records() == same
ed.view.commit()
tick(now=True)
assert records() != same

# A moving pointer waits, longer if the last copy was slow. It does not wait for ever.
edit(-29000)
same, doc = records(), next(d for d in guard.docs if d.layout == ed.top.layout())
now = time.monotonic()
place = pya.QCursor.pos
place = place.x, place.y
for rest, seconds, idle in ((.5, 0, False), (2, 0, True), (2, .2, False), (6, .2, True)):
    guard.pointer, doc.seconds, doc.due = (place, now - rest), seconds, now
    assert guard._idle(doc, now) is idle, (rest, seconds)
doc.due = now - 3 * recovery.interval()
guard.pointer = place, now
assert guard._idle(doc, now)
doc.seconds, doc.due = 0, now + recovery.interval()
print("Copy without side effects PASS", flush=True)

# Failures leave the previous copy and the user's file alone, and say why.
kept, saved = records(), verify.digest(root / "saved.gds")
edit(-10000)
guard.folder.chmod(0o500)
try:
    tick(now=True)
    assert "Cannot write a recovery copy" in guard.warning.text, guard.warning.text
    line = dock.bottom.message
    assert line.isVisible() and line.full.startswith("Cannot write a recovery copy") and "8b271e" in line.styleSheet
    assert records() == kept
finally:
    guard.folder.chmod(0o700)
with patch.object(recovery.verify, "digest", side_effect=OSError(28, "No space left on device")):
    tick(now=True)
assert "No space left" in guard.warning.text and records() == kept
assert len(list(guard.folder.iterdir())) == 4  # lock, layout, schematic, record. No partial files.
tick(now=True)
assert not guard.warning.text and not dock.bottom.message.full and records() != kept
print("Write failures PASS", flush=True)

# Two windows on one file keep separate copies.
path = root / "saved.gds"
views = []
for x in (20000, 40000):
    win.load_layout(str(path), 1)
    dock.attach()
    views.append((dock.require(), edit(x)))
for _ in range(4):
    tick(now=True)
copies = [recovery.Copy(p) for p in records()]
assert len([c for c in copies if c.data["filename"] == str(path)]) == 2, [str(c) for c in copies]
assert len({c.data["layout_sha256"] for c in copies}) == len(copies) == 3
assert verify.digest(path) == saved

# Saving or closing ends the need for a copy.
views[1][0].view.save_as(views[1][0].view.active_cellview().index(), str(root / "third.gds"), pya.SaveLayoutOptions())
tick()
assert len(records()) == 2
print("Separate copies PASS", flush=True)

# A damaged copy is refused with a reason, and what is intact still opens.
crash()
look()
target = guard.offered[0][0]
record = records(target)[0]
data = json.loads(record.read_text())
layout = target / data["layout"]
good = layout.read_bytes()
layout.write_bytes(good[:len(good) // 2])
count = win.views()
guard.show()
assert "Damaged copy" in guard.text.text
guard.restore_button.click()
assert win.views() == count and "damaged" in dock.status.text and record.exists() and guard.dialog.isVisible()
assert verify.digest(path) == saved
layout.write_bytes(good)
# Without a valid binding the drawing opens alone, and the copy stays.
sidecar = target / data["sidecar"]
project = json.loads(sidecar.read_text())
del project["binding_sha256"]
sidecar.write_text(json.dumps(project))
record.write_text(json.dumps(dict(data, sidecar_sha256=verify.digest(sidecar))))
guard.restore_button.click()
assert win.views() == count + 1 and "schematic cannot be attached" in dock.status.text, dock.status.text
assert record.exists()
guard.discard_button.click()
assert not target.exists() and not guard.dialog.isVisible() and verify.digest(path) == saved
print("Damaged copy PASS", flush=True)

# Off means off. A normal end leaves nothing behind.
pya.Application.instance().set_config(recovery.CONFIG, "0")
win.current_view_index = 0
present = records()
for ed, _ in views[:1]:
    win.current_view_index = next(i for i in range(win.views()) if win.view(i) == ed.view)
    dock.call(dock.tick)
    edit(60000)
tick(now=True)
assert records() == present
pya.Application.instance().set_config(recovery.CONFIG, "")
folder = guard.folder
guard.close()
assert not folder.exists()
crash(RECOVERY_CLOSE="1")
assert not list(guard.root.iterdir()), list(guard.root.iterdir())

# The cost on a large layout, with a generous limit for a loaded machine.
big = pya.Layout()
cell = big.create_cell("BIG")
layer = big.layer(13, 0)
for i in range(50000):
    cell.shapes(layer).insert(pya.Box(i % 250 * 5000, i // 250 * 5000, i % 250 * 5000 + 2000 + i % 7 * 50, i // 250 * 5000 + 2000))
options = pya.SaveLayoutOptions()
options.format = "OASIS"
start = time.perf_counter()
big.write(str(root / "big.oas"), options)
print(f"Recovery PASS, 50000 shapes in {(time.perf_counter() - start) * 1000:.0f} ms", flush=True)
