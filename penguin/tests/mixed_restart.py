# SPDX-License-Identifier: GPL-3.0-or-later
"""Fresh KLayout process for saved mixed traces and the routed signoff pair."""
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import pya
from penguin import editor, schematic, verify


def fingerprint(top):
    snap = editor.snapshot(top, None)
    return dict(
        nets={net: {layer: sorted(str(p) for p in snap.region(net, layer).each_merged())
                    for layer in ("M1", "M2")} for net in {a.net for a in snap.anchors}},
        cuts=sorted(str(p) for p in snap.layers["V1"].each()),
        issues=sorted([v.rule, v.layer, list(v.nets), str(v.box), v.message] for v in snap.report(True)))


def signoff(top, root):
    project = schematic.load(root / "project.json", top)
    snap = editor.snapshot(top, project)
    assert not snap.report(True), snap.report(True)
    good = verify.run(top, project, root / "legal")
    assert good["drc_count"] == 0 and good["lvs_match"], good
    # A single extra V1 at a crossing connects two distinct schematic nets.
    # The narrow stem also lacks the enclosure of a real via landing.
    ports = sorted(a.net for a in snap.anchors if a.label.startswith("port."))
    for lower in ports:
        for upper in ports:
            if lower == upper:
                continue
            overlap = snap.region(lower, "M1") & snap.region(upper, "M2")
            for crossing in overlap.each_merged():
                point = crossing.bbox().center()
                cut = snap.via(point)["V1"]
                if not (cut - overlap).is_empty():
                    continue
                broken = editor._trial_layout(top)
                cell = broken.cell(top.cell_index())
                editor.put(cell, lower, {"V1": cut})
                faults = editor.snapshot(cell, project).report(True)
                if not any(v.rule == "SHORT" and set(v.nets) == {lower, upper} for v in faults):
                    continue
                if not any(v.rule == "V1.M1" for v in faults):
                    continue
                bad = verify.run(cell, project, root / "short")
                assert bad["drc_count"] > 0 and not bad["deck_lvs_match"], bad
                categories = ElementTree.parse(bad["drc_report"]).findall(".//item/category")
                assert any("V1.M1:" in item.text for item in categories), bad
                return dict(nets=[lower, upper], cut=str(point),
                            legal=good["layout_sha256"], short=bad["layout_sha256"],
                            drc=[good["drc_count"], bad["drc_count"]],
                            lvs=[good["lvs_match"], bad["lvs_match"]])
    raise AssertionError("No cross-net M1/M2 crossing for the V1 short")


if __name__ == "__main__":
    path = Path(os.environ["PENGUIN_MIXED_INPUT"])
    layout = pya.Layout()
    layout.read(str(path))
    top = layout.top_cell()
    result = signoff(top, path.parent) if path.name == "project.oas" else fingerprint(top)
    path.with_suffix(".restart.json").write_text(json.dumps(dict(pid=os.getpid(), result=result)))
