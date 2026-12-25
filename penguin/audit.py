# SPDX-License-Identifier: GPL-3.0-or-later
"""Independently audit retained artifacts for the restart and GUI signoff cases."""
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "python"))
# The Nix shell's standalone Python lacks the layout bindings. Reopen the
# saved GDS in batch KLayout, never a command supplied by result.json.
if __name__ == "__main__" and "audit_root" not in globals():
    # Omitted-pin isolation uses editor.anchors, which loads EditorCheck.
    overlay = Path(__file__).resolve().parents[1] / "build-release"
    if overlay.is_dir():
        os.environ["DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"] = str(overlay)
    sys.exit(subprocess.call(["klayout", "-b", "-r", str(Path(__file__).resolve()),
                              "-rd", f"audit_root={Path(sys.argv[1]).resolve()}"]))

from penguin.strict_audit import digest, inspect, read_json, require


def one(paths):
    found = list(paths)
    require(len(found) == 1, f"Expected a single artifact, got {found}")
    return found[0]


def check(root, case, run, expected, *, sidecar=None):
    data = inspect(run, expected, sidecar=sidecar)
    path = run / "result.json"
    omitted = data["omitted_ports"]
    note = " · unused pins omitted from extraction: " + ", ".join(omitted) if omitted else ""
    relative = path.resolve().relative_to(Path(root).resolve())
    print(f"{case:34} DRC=0 LVS=strict   {relative}{note}")
    return dict(case=case, cell=data["cell"], layout_sha256=expected, result=str(relative),
                result_sha256=digest(path), drc=0, lvs=True)


def audit(root):
    records = []
    manifest = one(root.glob("channels-*/channel-results.json"))
    rows = json.loads(manifest.read_text())
    cases = {"inv", "nand", "mirror", "differential", "passive", "hierarchy", "array"}
    wanted = {(c, ext) for c in cases for ext in ("gds", "oas")}
    require({(r["case"], r["format"]) for r in rows} == wanted and len(rows) == len(wanted), manifest)
    for row in rows:
        case, ext = row["case"], row["format"]
        folder = manifest.parent / case
        layout = folder / ("project." + ext)
        require(digest(layout) == row["sha256"][layout.name], layout)
        run = one((folder / ext).glob("verification-*"))
        records.append(check(root, case + "." + ext, run, row["sha256"]["layout.gds"],
                             sidecar=folder / "project.json"))

    actions = one(root.glob("gui-*/actions.jsonl"))
    steps = [json.loads(line) for line in actions.read_text().splitlines()]
    exports = [row["file"] for row in steps if row.get("button") == "Export"]
    reopen = [row for row in steps if "reopened" in row]
    originals = [row for row in steps if "case" in row and "sha256" in row]
    require({row["case"] for row in originals} == {"inv", "mirror", "hierarchy"}, actions)
    require(len(set(exports)) == len(exports) == len(originals) == 3 and
            exports == [r["reopened"] for r in reopen], actions)
    for row in originals + reopen:
        path = actions.parent / row["report"]
        require(path.parent == actions.parent and row["match"] and row["drc"] == 0, path)
        case = "GUI " + (row["case"] if "case" in row else "reopen " + row["reopened"])
        cell = read_json(path / "result.json")["cell"]
        stream = one(name for name in exports if name in (cell + ".gds", cell + ".oas"))
        require(row.get("reopened", stream) == stream, path)
        records.append(check(root, case, path, row["sha256"], sidecar=actions.parent / (stream + ".penguin.json")))
    require(len({r["result"] for r in records}) == len(records), "Reused verification result")
    (root / "signoff.json").write_text(json.dumps(records, indent=2) + "\n")


if __name__ == "__main__":
    audit(Path(audit_root))
