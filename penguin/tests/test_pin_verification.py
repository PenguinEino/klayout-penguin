# SPDX-License-Identifier: GPL-3.0-or-later
"""TR-1um removes unused pins from extraction. Their submitted GDS still matters."""
from pathlib import Path
import json
import os
import shutil
import sys
import tempfile
from types import SimpleNamespace

import pya
from penguin import editor, reports, schematic, signoff, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package), str(package / "xschem")]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import audit
import examples


def altered_records(folder, path, expected):
    """Change only a disposable copy. Even rehashed logs must prove strict checks."""
    run = (folder / "audit-copy").resolve()
    shutil.copytree(path, run)
    result = run / "result.json"
    original = result.read_text().replace(str(path), str(run))
    result.write_text(original)
    audit.check(folder, "copied control", run, expected)

    def reject(case, data):
        result.write_text(json.dumps(data))
        try:
            audit.check(folder, case, run, expected)
        except ValueError as exc:
            print("rejected", case, exc, flush=True)
        else:
            raise AssertionError(f"Accepted altered evidence: {case}")

    for stage, option in [(0, "skip_warnings=true"), (1, "ignore_top_ports_mismatch=true"),
                          (1, "netlist_only=true"), (1, "strict_stdcel_pins=false")]:
        data = json.loads(original)
        data["commands"][stage].extend(["-rd", option])
        reject(option, data)
    for stage, index, value in [(0, 0, "other-tool"), (1, 3, "other.lvs"), (0, 5, "input=other.gds"),
                                (1, 9, "circuit=other.spice"), (1, -1, "strict_stdcel_pins=false")]:
        data = json.loads(original)
        data["commands"][stage][index] = value
        reject(value, data)
    data = json.loads(original)
    del data["tool"]
    reject("missing tool identity", data)
    for key in ("version", "executable", "sha256"):
        data = json.loads(original)
        data["tool"][key] = "other"
        reject(key, data)
    for name in ("run.drc", "05_Compare.lvs"):
        data = json.loads(original)
        hashes = data["input_sha256"]
        source = next(k for k in hashes if Path(k).name == name)
        if name == "run.drc":
            hashes[source] = "0" * 64
        else:
            del hashes[source]
        reject(name, data)
    for name, marker in [("lvs.log", "flag_missing_ports enabled"), ("lvs.log", "Checking ports"),
                         ("lvs.log", "Klayout version"), ("drc.log", "WARNING rules disabled")]:
        data = json.loads(original)
        log = run / name
        text = log.read_text()
        changed = (text + marker if name == "drc.log" else
                   "".join(line for line in text.splitlines(True) if not line.startswith(marker)))
        assert changed != text
        log.write_text(changed)
        data["report_sha256"][str(log)] = verify.digest(log)
        reject(marker, data)
        log.write_text(text)
    result.write_text(original)
    audit.check(folder, "restored control", run, expected)


def check(folder):
    original = Path(examples.make(folder)["inv"])
    source = folder / "ControlOpen.sch"
    source.write_text(original.read_text() + "\nC {devices/iopin.sym} 380 -560 0 0 {name=unused lab=SPARE}\n")
    project = schematic.read(source)
    ly = pya.Layout()
    top = ly.create_cell(project["cell"])
    schematic.apply(top, project)
    channels.prepare(top, project)
    channels.apply(top, project, channels.plan(editor.snapshot(top, project)))
    bad = dict(project, spice=project["spice"].replace(" SPARE", " OLD"))
    try:
        verify.Job(top, bad, folder)
    except ValueError as exc:
        assert "ports" in str(exc), exc
    else:
        raise AssertionError("Stale reference accepted")
    assert not list(folder.glob("verification-*"))

    # Neither a copied net tag on a detached pad nor metal shorting the
    # declared spare to a used pin can establish an isolated, bound landing.
    for case, expected in (("tag-only", "port"), ("bridge", "SHORT")):
        copy = pya.Layout()
        copy.assign(ly)
        cell = copy.cell(top.cell_index())
        metal = cell.shapes(copy.find_layer(*schematic._M1))
        if case == "tag-only":
            pad, = [s for s in metal.each() if s.property(schematic._ID) == schematic._uid("unused", "port")]
            pad.delete_property(schematic._ID)
            pad.set_property(editor.NET, editor.PREFIX + "SPARE")
        else:
            ports = {net: pt for net, _, pt, label, _ in schematic.anchors(cell, project) if label.startswith("port.")}
            metal.insert(pya.Path([ports["A"], ports["SPARE"]], 1800))
        gds = folder / (case + ".gds")
        verify.write_snapshot(cell, gds)
        try:
            verify._check_terminals(gds, project, ["SPARE"])
        except ValueError as exc:
            assert expected in str(exc), exc
            print(case, exc, flush=True)
        else:
            raise AssertionError(f"Invalid isolated port evidence: {case}")

    for case in ("isolated", "missing-pad", "missing-label", "both-missing"):
        copy = pya.Layout()
        copy.assign(ly)
        cell = copy.cell(top.cell_index())
        for pair, what in ((schematic._PIN, "missing-label"), (schematic._M1, "missing-pad")):
            if case in (what, "both-missing"):
                shape, = [s for s in cell.shapes(copy.find_layer(*pair)).each()
                          if s.property(schematic._ID) == schematic._uid("unused", "port")]
                shape.delete()
        report = verify.run(cell, project, folder / case)
        path = Path(report["directory"])
        assert json.loads((path / "result.json").read_text()) == report
        assert report["deck_lvs_match"] and report["omitted_ports"] == ["SPARE"], report
        print(case, "raw deck", report["deck_lvs_match"], signoff.summary(report),
              report["port_error"], path, flush=True)
        if case == "isolated":
            assert report["lvs_match"] and "SPARE" in signoff.summary(report)
            audit.check(folder, case, path, verify.revision(cell))
            altered_records(folder, path, verify.revision(cell))
        else:
            assert not report["lvs_match"] and report["port_error"]
            assert "blocked" in signoff.summary(report)
            ed = SimpleNamespace(project=project, top=cell, dbu=copy.dbu)
            assert "LVS.PORTS" in {f.code for f in reports.findings(ed, report)}
            try:
                audit.check(folder, case, path, verify.revision(cell))
            except ValueError as exc:
                assert "Port integrity" in str(exc), exc
            else:
                raise AssertionError("Accepted missing unused pin")
            # A forged success flag must not bypass the GDS pin check.
            forged = (folder / (case + "-forged")).resolve()
            shutil.copytree(path, forged)
            result = forged / "result.json"
            data = json.loads(result.read_text().replace(str(path), str(forged)))
            data.update(port_error="", lvs_match=True)
            result.write_text(json.dumps(data))
            try:
                audit.check(folder, case, forged, verify.revision(cell))
            except ValueError as exc:
                assert "port" in str(exc), exc
            else:
                raise AssertionError("Accepted forged pin result")


if os.environ.get("PENGUIN_RESULTS"):
    check(Path(tempfile.mkdtemp(prefix="pin-proof-", dir=os.environ["PENGUIN_RESULTS"])))
else:
    with tempfile.TemporaryDirectory() as work:
        check(Path(work))
