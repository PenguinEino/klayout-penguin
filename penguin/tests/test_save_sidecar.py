# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
# penguin: default devices
"""File > Save writes only the layout. The dock keeps the link to the schematic beside it."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

import pya
from penguin import schematic, streams, ui, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import examples

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
dock.on_save.box.checked = False  # The link does not depend on the verification.
root = Path(tempfile.mkdtemp(prefix="save-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
circuit = examples.make(root)["inv"]


def tick():
    dock.call(dock.tick)


def start():
    dock.generate(circuit)
    tick()
    return dock.require()


def save(ed, path):
    """What File > Save does. Penguin gets no call for it."""
    ed.view.save_as(ed.view.active_cellview().index(), str(path), pya.SaveLayoutOptions())


def close():
    win.close_current_view()
    tick()


def device(ed, name):
    return next(i for i in ed.top.each_inst() if schematic.instance_name(i) == name)


def edit(ed, change):
    ed.view.transaction("edit")
    change()
    ed.view.commit()
    tick()


def move(ed, name="M7"):
    edit(ed, lambda: device(ed, name).transform(pya.Trans(20000, 0)))


def reopen(path):
    win.load_layout(str(path), 1)
    dock.call(dock.attach)
    ed = dock.ed
    assert ed and ed.view == win.current_view() and ed.project, (path.name, dock.status.text)
    return ed


names = [schematic.instance_name(i) for i in start().top.each_inst()]
close()
assert "M7" in names, names

for ext in ("gds", "oas"):
    # Never exported.
    ed = start()
    path = root / ("first." + ext)
    save(ed, path)
    tick()
    project = ed.project
    close()
    ed = reopen(path)
    assert ed.project == project
    # Moved after that, with the bindings of the earlier position beside the file.
    old = streams.sidecar(path).read_bytes()
    move(ed)
    place = str(device(ed, "M7").trans)
    save(ed, path)
    tick()
    assert streams.sidecar(path).read_bytes() != old
    close()
    ed = reopen(path)
    assert str(device(ed, "M7").trans) == place
    # Closed before the dock has looked again.
    move(ed)
    place = str(device(ed, "M7").trans)
    save(ed, path)
    close()
    ed = reopen(path)
    assert str(device(ed, "M7").trans) == place
    # A deleted device is still known afterwards, as after Export.
    edit(ed, lambda: device(ed, "M7").delete())
    save(ed, path)
    tick()
    close()
    ed = reopen(path)
    assert "M7 is missing" in dock.status.text, dock.status.text
    close()
    print(ext, "saved, moved, closed at once and damaged PASS", flush=True)

# The user hears of a folder that takes the layout but not the link.
ed = start()
with patch.object(schematic, "_write", side_effect=PermissionError(13, "Permission denied")):
    save(ed, root / "denied.gds")
    tick()
assert "Save it again with Export" in dock.status.text and dock.status.styleSheet, dock.status.text
save(ed, root / "denied.gds")
tick()
assert streams.sidecar(root / "denied.gds").exists()

# Another program replaces the file on disk. Its own link stays.
move(ed)
streams.export(ed, root / "other.gds")
link = streams.sidecar(root / "denied.gds")
move(ed)
shutil.copyfile(root / "other.gds", root / "denied.gds")
shutil.copyfile(streams.sidecar(root / "other.gds"), link)
theirs = link.read_bytes()
tick()
assert link.read_bytes() == theirs, dock.status.text
# A deleted file is no save.
(root / "denied.gds").unlink()
link.unlink()
tick()
assert not link.exists()
close()

# A layout without a schematic stays alone.
win.load_layout(str(root / "other.gds"), 1)
streams.sidecar(root / "other.gds").unlink()
dock.call(dock.attach)
ed = dock.ed
assert not ed.project
save(ed, root / "alone.gds")
tick()
assert (root / "alone.gds").exists() and not streams.sidecar(root / "alone.gds").exists()
print("Failure, foreign file and unlinked layout PASS", flush=True)

# A second layout in the same panel becomes the active one. That is no save of this design.
ed = start()
save(ed, root / "mine.gds")
tick()
other = pya.Layout()
other.create_cell("OTHER")
other.write(str(root / "second.gds"))
own = ed.view.active_cellview().index()
ed.view.load_layout(str(root / "second.gds"), True)
dock.on_save.box.checked = True
for index in (1 - own, own, 1 - own):
    ed.view.active_cellview_index = index
    tick()
    assert "No link" not in dock.status.text, dock.status.text
    assert not dock.on_save.waiting and not dock.on_save.runs
    assert not streams.sidecar(root / "second.gds").exists()
dock.on_save.box.checked = False
# A save of the design is still seen from there.
link = streams.sidecar(root / "mine.gds")
link.unlink()
ed.view.save_as(own, str(root / "mine.gds"), pya.SaveLayoutOptions())
tick()
assert link.exists(), dock.status.text
close()
print("Second layout in the panel PASS", flush=True)
