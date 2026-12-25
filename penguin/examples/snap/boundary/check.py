# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare exact TR-1um Partial and first-leg geometries with stock Nix DRC."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree as ET

import pya
from penguin import editor, verify

if not __debug__ or os.environ["QT_QPA_PLATFORM"] != "offscreen":
    raise RuntimeError("Run offscreen with assertions enabled")
root = Path(os.environ["CHECK_DIR"])
assert Path(editor.__file__).resolve().is_relative_to(
    Path(os.environ["CHECK_SOURCE"]) / "penguin" / "python")
tech = editor.PROCESS
assert tech.name == "TR-1um"
deck = Path(os.environ["PDK_ROOT"]) / tech.name / tech.drc_deck
inputs = {str(p): verify.digest(p) for p in verify.deck_sources([deck])}
inputs["klayout"] = shutil.which("klayout")
(root / "inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")
env = os.environ.copy()
for name in ("DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH", "KLAYOUT_PYTHONPATH"):
    env.pop(name, None)

B, P, R = pya.Box, pya.Point, pya.Region


def layout(family):
    ly = pya.Layout()
    ly.dbu = 0.001
    cell = ly.create_cell("CADSNAP" if family == "M1" else "PARTIAL")

    def insert(mask, box):
        return cell.shapes(ly.layer(*editor.LAYERS[mask])).insert(box)

    if family in ("original", "new"):
        lower = -6000 if family == "original" else -14000
        insert("WN", B(-6000, 4000, 6000, 16000))
        insert("WN", B(-6000, lower - 10000, 6000, lower))
        editor.put(cell, "A", {"M1": R(B(10000, -3000, 14500, 0))})
    elif family in ("AP", "AN"):
        insert("WN", B(-12000, -10000, 12000, 16000))
        insert(family, B(-2000, 0, 2000, 4000))
    else:
        editor.put(cell, "A", {"M1": R(B(-12000, -13000, 2000, -1000))})
        editor.put(cell, "B", {"M1": R(B(-900, 2000, 5000, 12000))})
    return ly


def details(faults):
    return [dict(rule=f.rule, message=f.message, box=str(f.box)) for f in faults]


def run(family, gap):
    layer = "M1" if family == "M1" else "WN"
    out = root / f"{family}-{gap}"
    out.mkdir()
    ly = layout(family)
    top = ly.top_cell()
    shapes = top.shapes(ly.layer(*editor.LAYERS[layer]))
    original = editor.snapshot(top, None)
    before = details(original.report(True))
    if family in ("AP", "AN"):
        next(shapes.each()).box = B(-12000, -gap, 12000, 16000)
    elif layer == "WN":
        lower = min(s.bbox().top for s in shapes.each())
        max(shapes.each(), key=lambda s: s.bbox().top).box = B(-6000, lower + gap, 6000, 16000)
    else:
        x = -900 - 1000 - gap
        shapes.insert(pya.Path([P(x, -6000), P(x, 10000)], 2000))
    path = out / "input.gds"
    saved = verify.write_snapshot(top, path)
    stream = pya.Layout()
    stream.read(str(path))
    reopened = stream.top_cell()
    state = editor.snapshot(reopened, None)
    assert state.same_inputs(editor.snapshot(top, None)) and stream.dbu == 0.001
    shapes = list(reopened.shapes(stream.layer(*editor.LAYERS[layer])).each())
    if family in ("AP", "AN"):
        diffusion = next(reopened.shapes(stream.layer(*editor.LAYERS[family])).each()).bbox()
        well = shapes[0].bbox()
        assert well.contains(diffusion.p1) and well.contains(diffusion.p2)
        measured = min(diffusion.left - well.left, well.right - diffusion.right,
                       diffusion.bottom - well.bottom, well.top - diffusion.top)
    elif layer == "WN":
        low, high = sorted((s.bbox() for s in shapes), key=lambda b: b.bottom)
        measured = high.bottom - low.top
    else:
        wire, = [s for s in shapes if s.is_path()]
        assert wire.path.width == 2000 and wire.bbox() == B(x - 1000, -6000, x + 1000, 10000)
        side = max(s.bbox().left for s in shapes)
        measured = side - wire.bbox().right
    assert measured == gap
    delta = details(state.violations_since(original, drc=True))
    full = details(state.report(True))
    # For Partial the guard compares two physical snapshots. For Path
    # also evaluate the pending untagged addition against the original.
    preview = details(original.check("A", {"M1": R(wire.polygon)})) if layer == "M1" else None
    dest = out / "drc.lyrdb"
    cmd = ["klayout", "-b", "-r", str(deck), "-rd", f"input={path}", "-rd",
           f"top_cell={reopened.name}", "-rd", f"report={dest}"]
    with (out / "drc.log").open("wb") as log:
        subprocess.run(cmd, env=env, cwd=out, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=120)
    assert verify.digest(path) == saved
    db = ET.parse(dest).getroot()
    assert db.tag == "report-database" and db.findtext("top-cell") == reopened.name
    items = [i.findtext("category") for i in db.iter("item")]
    case = dict(layer=layer, family=family, gap_nm=measured, baseline=before, local_full=full, local_delta=delta,
                local_candidate=preview, official=items, command=cmd,
                input_sha256=saved, report_sha256=verify.digest(dest))
    (out / "result.json").write_text(json.dumps(case, indent=2) + "\n")
    print(family, gap, [f["rule"] for f in full], [f["rule"] for f in delta],
          items, flush=True)
    return case


def around(value):
    return (value - 50, value, value + 50)


matrix = dict(
    original=(*around(4000), 10000, *around(12000), *around(14000)),
    new=(*around(4000), *around(12000), 18000),
    M1=around(1400),
    AP=around(7000),
    AN=around(5000),
)
results = [run(family, gap) for family, cases in matrix.items() for gap in cases]
assert all(verify.digest(f) == h for f, h in inputs.items() if f != "klayout")
(root / "all.json").write_text(json.dumps(results, indent=2) + "\n")
