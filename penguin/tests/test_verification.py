# SPDX-License-Identifier: GPL-3.0-or-later
"""Signoff runs in stock KLayout. Exercise missing ports and stale report paths."""
from pathlib import Path
import tempfile
import time

import pya
from penguin import editor, tr1um, ui, verify
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels

panel = ui.panel
panel.demo()
ed = panel.ed
channels.place_and_route(panel)


def wait(job, stage):
    deadline = time.monotonic() + 60
    while job.stage == stage and time.monotonic() < deadline:
        done = job.poll()
        if done:
            return done
        time.sleep(.02)
    assert job.stage != stage, "Deck timeout"


with tempfile.TemporaryDirectory() as tmp:
    job = verify.Job(ed.top, ed.project, tmp)
    try:
        wait(job, 0)
        job.drc.write_text("<report-database/>")
        try:
            wait(job, 1)
        except RuntimeError as exc:
            assert "changed" in str(exc), exc
        else:
            raise AssertionError("Modified DRC report accepted")
        assert job.result is None and not (job.directory / "result.json").exists()
    finally:
        job.cancel()

    panel.run_verify(tmp)
    deadline = time.monotonic() + 60
    while panel.job and time.monotonic() < deadline:
        panel.check_job()
        time.sleep(.02)
    record = panel.report
    assert record and record["lvs_match"] and record["drc_count"] == 0, panel.results.text
    assert {"00_Layers.drc", "02_Device.drc", "05_Compare.lvs"} <= {
        Path(f).name for f in record["input_sha256"]}
    log = Path(record["lvs_log"]).read_text().splitlines()
    assert tr1um.compare_lvs(log)
    for bad in (log + ["ERROR : Netlists don't match"],
                [line for line in log if "strict_stdcel" not in line],
                [line for line in log if "strict port" not in line]):
        try:
            tr1um.compare_lvs(bad)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Malformed strict-mode log accepted")
    Path(record["lvs_report"]).unlink()
    panel.tick()
    assert not panel.report and "match" not in panel.results.text

    # In a detached copy, change only the top pin label, keeping all physical wiring.
    damaged = pya.Layout()
    damaged.assign(ed.top.layout())
    top = damaged.cell(ed.top.cell_index())
    label = next(s for layer, layer_shapes in editor.layers(top, editor.LABELS)
                 for s in layer_shapes.each() if s.is_text() and s.property(122))
    label.text_string = "MISSING_PORT_CONTROL"
    failed = verify.run(top, ed.project, tmp)
    assert failed["drc_count"] == 0 and failed["lvs_match"] is False
print("Strict stdcell and port checks · legal control, wrong port, changed DRC, removed LVS, conflicting logs PASS")
