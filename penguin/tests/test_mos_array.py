# SPDX-License-Identifier: GPL-3.0-or-later
"""Route a TR-1um primitive Xschem array, then reopen and sign off in a fresh process.

    export QT_QPA_PLATFORM=offscreen PENGUIN_RESULTS="$(mktemp -d)"
    export PENGUIN_HOME="$PENGUIN_RESULTS/home"
    mkdir "$PENGUIN_HOME"
    ./penguin/run -nc -z -r "$PWD/penguin/tests/test_mos_array.py"

The schematic, streams and three stock deck runs are under $PENGUIN_RESULTS/mos-array.
"""
import os
from pathlib import Path
import subprocess
import tempfile

import pya
from penguin import editor, schematic, verify
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels


SHEET = """v {xschem version=3.4.7 file_version=1.2}
G {}
K {}
V {}
S {}
E {}
C {MN.sym} 0 0 0 0 {name=M1[1:0] model=NMOS w=6.8u l=1u nf=2 m=3 spiceprefix=X}
C {devices/ipin.sym} 0 0 0 0 {name=p1 lab=A[0:1]}
C {devices/opin.sym} 40 -30 0 0 {name=p2 lab=Y[3:2]}
C {devices/iopin.sym} 40 30 0 0 {name=p3 lab=S[1:0]}
C {devices/iopin.sym} 40 0 0 0 {name=p4 lab=GND}
"""

# The gate bus runs in the opposite direction; BG is broadcast.
PINS = {
    "M1[1]": {"D": "Y[3]", "G": "A[0]", "S": "S[1]", "BG": "GND"},
    "M1[0]": {"D": "Y[2]", "G": "A[1]", "S": "S[0]", "BG": "GND"},
}


def check(top, project):
    assert not project["blocks"]
    assert any(Path(s).parts[-2:] == ("TR-1umLIB", "MN.sym") for s in project["symbols"])
    assert [d["name"] for d in project["devices"]] == list(PINS)
    for d in project["devices"]:
        assert d["pins"] == PINS[d["name"]], d
        assert (d["array"], d["model"], d["w"], d["l"], d["m"], d["nf"]) == (
            "M1[1:0]", "NMOS", 6.8, 1, 3, 2)
    ids = sorted(i.property(schematic._ID) for i in top.each_inst())
    assert ids == sorted(f"pg1:{name}:{i}" for name in PINS for i in range(3)), ids
    nets = {net for pins in PINS.values() for net in pins.values()}
    expected = {"port." + net: net for net in nets}
    targets = schematic.terminal_map(project)
    for name, pins in PINS.items():
        for i in range(3):
            for pin in ("S", "D", "S[1]", "G", "BG"):
                label = f"{name}[{i}].{pin}"
                formal = pin.split("[")[0]
                expected[label] = pins[formal]
                assert targets[label] == f"{name}.{formal}", label
    anchors = schematic.anchors(top, project)
    assert len(anchors) == len(expected) == 37
    assert {label: net for net, _, _, label, _ in anchors} == expected
    snapshot = editor.snapshot(top, project)
    assert not snapshot.report(True) and not snapshot.flightlines()
    # Count actual gate crossings, not just the two-finger master name.
    gates = (snapshot.layers["GC"] & snapshot.layers["AN"]).merged()
    assert gates.count() == 12, gates
    for gate in gates.each():
        assert gate.is_box() and gate.bbox().width() == round(1 / snapshot.dbu), gate
        assert gate.bbox().height() == round(3.4 / snapshot.dbu), gate


def build(root):
    path = root / "MosArray.sch"
    path.write_text(SHEET)
    project = schematic.read(path)
    # The PDK symbol exports total W with m; nf divides W only in the layout.
    rows = [line.split() for line in project["spice"].splitlines() if line.startswith("M")]
    expected = [[p["D"], p["G"], p["S"], p["BG"], "NMOS"] for p in PINS.values()]
    assert [r[1:6] for r in rows] == expected, rows
    for row in rows:
        params = {key: float(value) for key, value in (field.split("=") for field in row[6:])}
        assert params == {"w": 6.8e-6, "l": 1e-6, "m": 3}, row
    layout = pya.Layout()
    top = layout.create_cell(project["cell"])
    schematic.apply(top, project)
    channels.prepare(top, project)
    channels.apply(top, project, channels.plan(editor.snapshot(top, project)))
    check(top, project)
    schematic.save(root / "project.json", project, top)
    for ext in ("gds", "oas"):
        top.write(str(root / ("project." + ext)))


def signoff(top, project, directory, match):
    result = verify.run(top, project, directory)
    folder = Path(result["directory"])
    assert result["drc_count"] == 0, result["drc_report"]
    assert "strict_stdcel_pins=true" in result["commands"][1]
    assert (folder / "reference.spice").read_text() == project["spice"]
    assert result["lvs_match"] == match, result["lvs_log"]
    # The stock deck combines six 3.4 µm fingers per bit. Check its pin order
    # and effective dimensions independently of the project's anchor labels.
    lines = (folder / "layout.extracted").read_text().splitlines()
    rows = sorted(line.split()[1:] for line in lines if line.startswith("XM"))
    gates = ("A[1]", "A[0]") if match else ("A[0]", "A[1]")
    assert [row[:5] for row in rows] == [
        ["Y[2]", gates[0], "S[0]", "GND", "NMOS"],
        ["Y[3]", gates[1], "S[1]", "GND", "NMOS"],
    ], rows
    for row in rows:
        assert {"W=20.4u", "L=1u"}.issubset(row[5:]), row
    print(directory.name, "DRC 0, strict LVS", match, folder, flush=True)


def reopen(root):
    for ext in ("gds", "oas"):
        layout = pya.Layout()
        layout.read(str(root / ("project." + ext)))
        top = layout.top_cell()
        project = schematic.load(root / "project.json", top)
        check(top, project)
        signoff(top, project, root / ext, True)
    # Keep the reference and all geometry; cross only the two gate labels.
    labels = {s.text_string: s for s in schematic._ports(top, project).values()}
    labels["A[0]"].text_string = "A[1]"
    labels["A[1]"].text_string = "A[0]"
    signoff(top, project, root / "crossed", False)


if "PENGUIN_MOS_REOPEN" in os.environ:
    reopen(Path(os.environ["PENGUIN_MOS_REOPEN"]))
else:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(os.environ.get("PENGUIN_RESULTS", tmp)) / "mos-array"
        root.mkdir(parents=True)
        print("Evidence in", root, flush=True)
        build(root)
        subprocess.run(["klayout", "-e", "-z", "-nc", "-r", str(Path(__file__).resolve())],
                       env=dict(os.environ, PENGUIN_MOS_REOPEN=str(root)), check=True, timeout=480)
