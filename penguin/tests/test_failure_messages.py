# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
# penguin: default devices
"""What Penguin says when an action cannot run: the cause and the way out, before any file dialog."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import pya
from penguin import saved_results, schematic, ui, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
dock.on_save.box.checked = False
root = Path(tempfile.mkdtemp(prefix="messages-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
paths = examples.make(root / "circuits")
answer = None


class Files:
    """The file dialogs. None: nobody may open one."""
    @staticmethod
    def ask(*_):
        assert answer is not None, "Asked for a file before the refusal"
        return str(answer)

    get_open_file_name = get_save_file_name = get_existing_dir = ask


class Api:
    FileDialog = Files

    def __getattr__(self, name):
        return getattr(pya, name)


ui.pya = saved_results.pya = Api()


def press(button, *words):
    with patch.object(ui.traceback, "print_exc") as trace:
        dock.buttons[button].click()
    text = dock.status.text
    assert not trace.called, (button, text)
    assert dock.status.styleSheet and "Errno" not in text and all(w in text for w in words), (button, text)


def tick():
    dock.call(dock.tick)


# Nothing is open yet. The buttons are grey, the bottom line tells where to begin, and a key or a macro gets the same answer.
tick()
line = dock.bottom.message
assert line.isVisible() and "Open .sch" in line.full and "Attach" in line.full, line.full
for button in ("Attach", "Export", "Update", "Xschem", "Place", "Edit cell…", "DRC", "LVS", "Submission check"):
    command = dock.buttons[button]
    assert not command.enabled, button
    with patch.object(ui.traceback, "print_exc") as trace:
        dock.call(command.run)
    assert not trace.called, button
    assert dock.status.styleSheet and "Open .sch" in dock.status.text and "pen" in dock.status.text, (button, dock.status.text)
    assert line.full.startswith(dock.status.text[:20]) and "8b271e" in line.styleSheet, line.full
    dock.say("")
assert dock.buttons["Open .sch"].enabled and dock.buttons["Demo"].enabled
assert not dock.bottom.verdict.isEnabled()
press("Edit cell", "Open .sch", "pen")
dock.call(dock.show_findings)
assert "Open .sch" in dock.status.text and dock.findings.dialog.isHidden()
print("Empty window PASS", flush=True)

# Schematics that cannot be read.
answer = root / "gone.sch"
press("Open .sch", "gone.sch is missing")
for name in ("two words", "amp-1", "amp(1)", "増幅器"):
    answer = root / f"{name}.sch"
    answer.write_bytes(Path(paths["inv"]).read_bytes())
    press("Open .sch", answer.name, "Rename the file")
answer = Path(paths["inv"])
with patch.dict(os.environ, PATH=str(root)):
    press("Open .sch", "xschem not found", "penguin/run")
wording.language = "ja"
answer = root / "gone.sch"
press("Open .sch", "gone.sch がありません")
wording.language = "en"
assert not dock.editors
print("Unreadable schematic PASS", flush=True)

# Places that cannot be written, and results of a layout without a file.
dock.generate(paths["inv"])
tick()
answer = root / "layout"
press("Export", ".gds or .oas")
closed = root / "closed"
closed.mkdir()
closed.chmod(0o500)
try:
    answer = closed / "out.gds"
    press("Export", "No permission", str(closed) + ".")
    answer = closed
    for button in ("DRC", "LVS", "Submission check"):
        press(button, "No permission", str(closed) + ".")
finally:
    closed.chmod(0o700)
assert not dock.jobs and not list(closed.iterdir())
answer = root / "result.json"
press("Open saved results", "press Attach first")
print("Unwritable place and unsaved layout PASS", flush=True)

# A changed schematic, before any dialog where the command can tell.
ed = dock.require()
source = Path(paths["inv"])
source.write_text(source.read_text().replace("w=3.4u", "w=6.8u", 1))
answer = None
for button in ("LVS", "Submission check"):
    press(button, "schematic changed", "Update")
before = ed.revision
dock.buttons["Update"].click()
dock.eco.items.selectAll()
dock.eco.button.click()
assert dock.status.text == "Schematic updated" and ed.revision != before, dock.status.text
tick()
assert dock.status.text == "Schematic updated", dock.status.text
win.cm_undo()
tick()
tick()
assert dock.require().revision == before and "updated" not in dock.status.text, dock.status.text
win.cm_redo()
tick()
print("Changed schematic and Undo PASS", flush=True)

# The schematic is gone. Saving in Xschem or Update cannot help, so do not ask for that.
moved = source.rename(source.with_name("elsewhere.sch"))
answer = None
tick()
assert "INV_X1.sch is missing" in dock.results.text, dock.results.text
for button in ("Export", "LVS", "Submission check", "Update", "Xschem"):
    press(button, "INV_X1.sch is missing", "put it back")
assert not dock.require().bridge or not dock.require().bridge._child  # No empty sheet in Xschem.
moved.rename(source)
answer = root / "back.gds"
dock.buttons["Export"].click()
assert "Saved" in dock.status.text and answer.exists(), dock.status.text
print("Missing schematic PASS", flush=True)

# Closing the design takes its message along.
dock.run_verify(root / "reports")
assert "Verifying" in dock.status.text
win.close_current_view()
tick()
assert not dock.jobs and "Verifying" not in dock.status.text, dock.status.text

# A child cell on display.
dock.generate(paths["hierarchy"])
tick()
dock.scope.currentText = next(iter(schematic.children(dock.ed.project)))["cell"]
dock.buttons["Edit cell"].click()
assert dock.ed.parent
for button in ("Export", "DRC", "LVS", "Submission check"):
    press(button, "child cell", "Edit cell")
print("Closed design and child cell PASS", flush=True)

# The deck knows a block by the x before its name. Otherwise it stops with an error in its log.
source = Path(paths["hierarchy"])
assert "name=x2" in source.read_text()
source.write_text(source.read_text().replace("name=x2", "name=u2"))
dock.generate(source)
tick()
answer = root / "reports"
press("LVS", "rename block u2", "x1")
assert not dock.jobs
print("Block name PASS", flush=True)
