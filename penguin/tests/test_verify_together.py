# SPDX-License-Identifier: GPL-3.0-or-later
"""DRC and LVS at the same time judge as they do one after the other, and neither outlives its job."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import pya
from penguin import editor, lvs_order, report_check, strict_audit, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import shards

dock = ui.panel
dock.timer.stop()
dock.demo()
channels.place_and_route(dock)
ed = dock.ed
root = Path(tempfile.mkdtemp(prefix="together-", dir=os.environ["PENGUIN_RESULTS"])).resolve()


def damaged(drc, lvs):
    layout = pya.Layout()
    layout.assign(ed.top.layout())
    top = layout.cell(ed.top.cell_index())
    if drc:  # Too narrow, and connected to nothing.
        top.shapes(layout.layer(*editor.LAYERS["M1"])).insert(pya.DBox(200, 200, 200.5, 210))
    if lvs:
        label = next(s for _, shapes in editor.layers(top, editor.LABELS)
                     for s in shapes.each() if s.is_text() and s.property(122))
        label.text_string = "WRONG"
    return layout, top


def job(top, together, name="run"):
    with patch.object(verify, "side_by_side", lambda: together):
        made = verify.Job(top, ed.project, root / name)
    assert len(made.processes) == 1 + together
    return made


def gone(made):
    """No process, no group and no verdict. The mark that the folder is incomplete stays."""
    for process in made.processes:
        assert process.returncode is not None
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError(f"Group {process.pid} is alive")
    assert made.result is None and made.incomplete.exists() and not (made.directory / "result.json").exists()
    assert not (made.directory / ".result.tmp").exists()


def finish(made):
    end = time.monotonic() + 90
    try:
        while not made.poll():
            assert time.monotonic() < end
            time.sleep(.01)
        assert all(p.returncode == 0 for p in made.processes) and not made.incomplete.exists()
        return made.result
    finally:
        made.cancel()


def fails(made, text):
    end = time.monotonic() + 90
    try:
        while not made.poll():
            assert time.monotonic() < end
            time.sleep(.01)
    except RuntimeError as exc:
        assert str(exc) == text, exc
    else:
        raise AssertionError("A failed deck was accepted")
    finally:
        made.cancel()
    gone(made)


def audit(report):
    try:
        strict_audit.inspect(Path(report["directory"]), report["layout_sha256"], attached=ed.project)
    except ValueError as exc:
        return str(exc).replace(report["directory"], "")
    return "accepted"


def contents(report, layout):
    """Everything but the folder. Places of violations are part of the DRC report."""
    folder = Path(report["directory"])

    def plain(value):
        return str(value).replace(report["directory"], "")
    return dict(
        verdict=[plain(report[k]) for k in sorted(report) if k != "report_sha256"],
        outputs=[plain(f) for f in report["report_sha256"]], drc=plain((folder / "drc.lyrdb").read_text()),
        drc_log=plain((folder / "drc.log").read_text()), lvs_log=plain((folder / "lvs.log").read_text()),
        extracted=lvs_order.extracted((folder / "layout.extracted").read_text(), lvs_order.database(
            (folder / "lvs.lvsdb").read_bytes(), layout)[1]), audit=audit(report),
        lvs=report_check._contents(folder / "lvs.lvsdb", ed.project["cell"], layout) if report["deck_lvs_match"] else None)


for drc, lvs in shards.part(((False, False), (True, False), (False, True), (True, True))):
    layout, top = damaged(drc, lvs)
    reports = [finish(job(top, together)) for together in (False, True)]
    old, new = (contents(r, layout) for r in reports)
    for key in old:
        assert old[key] == new[key], (drc, lvs, key, old[key], new[key])
    assert bool(new["audit"] == "accepted") == (not drc and not lvs), new["audit"]
    assert bool(reports[1]["drc_count"]) == drc and reports[1]["lvs_match"] is not lvs, reports[1]
    print(f"DRC {reports[1]['drc_count']}, LVS {reports[1]['lvs_match']}: same as one after the other PASS", flush=True)

top = ed.top
DRC, LVS = 0, 1


def hold(made, *stages):
    for stage in stages:
        os.killpg(made.processes[stage].pid, signal.SIGSTOP)


def resume(made, stage):
    os.killpg(made.processes[stage].pid, signal.SIGCONT)


# One has ended well, the other still runs. That is no result, and Stop ends the other.
for ended in shards.part((DRC, LVS)):
    made = job(top, True)
    hold(made, 1 - ended)
    assert made.processes[ended].wait(timeout=60) == 0
    for _ in range(3):
        assert made.poll() is None
    assert made.stage_name == ("LVS" if ended == DRC else "DRC")
    made.cancel()
    gone(made)
    assert made.poll() is None
# Both have ended, before and after the DRC report was taken.
for polls in shards.part((0, 1)):
    made = job(top, True)
    assert [p.wait(timeout=60) for p in made.processes] == [0, 0]
    for _ in range(polls):
        assert made.poll() is None
    made.cancel()
    gone(made)
    assert made.poll() is None
# Stop at any moment around the end.
begin = time.monotonic()
finish(job(top, True))
whole = time.monotonic() - begin
for step in shards.part(range(12)):
    made = job(top, True)
    end = time.monotonic() + whole * (.5 + step * .05)
    while time.monotonic() < end and not made.poll():
        time.sleep(.005)
    made.cancel()
    if made.result is None:
        gone(made)
    else:
        assert made.result["lvs_match"] and not made.incomplete.exists()
print("Stopped with one, both and neither running PASS", flush=True)


def drc_dies():
    # DRC is named first, as when LVS had not started.
    made = job(top, True)
    os.killpg(made.processes[DRC].pid, signal.SIGKILL)
    hold(made, LVS)
    fails(made, f"Deck failed. See {made.directory / 'drc.log'}")


def lvs_dies():
    made = job(top, True)
    hold(made, DRC)
    os.killpg(made.processes[LVS].pid, signal.SIGKILL)
    made.processes[LVS].wait()
    assert made.poll() is None and made.stage_name == "DRC"
    resume(made, DRC)
    fails(made, f"Deck failed. See {made.directory / 'lvs.log'}")


def both_die():
    made = job(top, True)
    for process in made.processes:
        os.killpg(process.pid, signal.SIGKILL)
    fails(made, f"Deck failed. See {made.directory / 'drc.log'}")


def no_report(stage, name):
    """A deck that ends well without its report."""
    made = job(top, True)
    assert [p.wait(timeout=60) for p in made.processes] == [0, 0]
    made.params[stage]["report"].unlink()
    fails(made, f"Deck failed. See {made.directory / (name + '.log')}")


def input_changes():
    """While both run."""
    made = job(top, True)
    made.spice.write_text(made.spice.read_text() + "\n")
    fails(made, f"Verification inputs changed. Outdated results in {made.directory}")


def full_time():
    """LVS has it after DRC, as before."""
    made = job(top, True)
    hold(made, LVS)
    made.processes[DRC].wait(timeout=60)
    made.deadline = time.monotonic() + 1
    assert made.poll() is None and made.stage == LVS and made.deadline > time.monotonic() + 290
    made.deadline = 0
    fails(made, f"Deck timed out. See {made.directory / 'lvs.log'}")


for check, *names in shards.part(((drc_dies,), (lvs_dies,), (both_die,), (no_report, DRC, "drc"), (no_report, LVS, "lvs"),
                                  (input_changes,), (full_time,))):
    check(*names)
print("Death, missing report, changed input and time limit PASS", flush=True)

# The second deck cannot start: the first one does not stay behind.
started, real = [], subprocess.Popen


def second_fails(*args, **kwargs):
    if args[0][1] != "-b":  # Xschem, which exports the schematic first.
        return real(*args, **kwargs)
    if started:
        raise OSError("no more processes")
    started.append(real(*args, **kwargs))
    return started[0]


verify.verifier_identity()  # Its version probe is a process too.
with patch.object(verify.subprocess, "Popen", side_effect=second_fails):
    try:
        job(top, True)
    except OSError as exc:
        assert "no more processes" in str(exc)
    else:
        raise AssertionError("A job without LVS was made")
assert started[0].returncode == -signal.SIGKILL
print("LVS that cannot start leaves no DRC PASS", flush=True)

for cores, together in ((1, False), (2, False), (3, False), (4, True), (32, True)):
    with patch.object(verify.os, "sched_getaffinity", lambda _: range(cores), create=True):
        assert verify.side_by_side() is together
print("DRC and LVS together PASS", flush=True)
