# SPDX-License-Identifier: GPL-3.0-or-later
"""Rehashed native reports must agree with the independently verified stream."""
import json
import os
import re
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import pya
from penguin import editor, report_check, schematic, strict_audit, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
import shards


def mid_audit(run, expected, project):
    # Change a report after its hash matched, at the moment it is parsed,
    # and separately rewrite identical bytes during the path-based checks.
    report = run / "drc.lyrdb"
    original = report.read_bytes()
    parse = strict_audit.ET.fromstring
    regenerate = strict_audit.report_check.check

    def tamper(raw):
        root = parse(raw)
        report.write_bytes(original + b"<!-- changed -->\n")
        return root

    def rewrite(*args):
        regenerate(*args)
        report.write_bytes(original)

    # The regenerated-deck comparison reads the changed file first; either
    # check may reject it. Identical bytes reach only the final stat stamp.
    for label, target, name, fake, messages in (
            ("changed while parsed", strict_audit.ET, "fromstring", tamper,
             ("DRC database differs from verified layout", "drc.lyrdb changed during audit")),
            ("rewritten identically", strict_audit.report_check, "check", rewrite, ("Files changed during audit",))):
        try:
            with patch.object(target, name, fake):
                strict_audit.inspect(run, expected, attached=project)
        except ValueError as exc:
            assert str(exc) in messages, exc
            print("rejected mid-audit", label, exc, flush=True)
        else:
            raise AssertionError(f"Accepted report {label}")
        finally:
            report.write_bytes(original)
    strict_audit.inspect(run, expected, attached=project)


def check(folder, case, formats):
    project = schematic.read(examples.make(folder)[case])
    layout = pya.Layout()
    top = layout.create_cell(project["cell"])
    schematic.apply(top, project)
    channels.prepare(top, project)
    channels.apply(top, project, channels.plan(editor.snapshot(top, project)))

    for ext in formats:
        stream = folder / (case + "." + ext)
        top.write(str(stream))
        reopened = pya.Layout()
        reopened.read(str(stream))
        cell = reopened.top_cell()
        data = verify.run(cell, project, folder / ext)
        run = Path(data["directory"])
        expected = verify.revision(cell)
        strict_audit.inspect(run, expected, attached=project)
        print("accepted", ext, run, flush=True)
        mid_audit(run, expected, project)

        def reject(label, name, original, changed):
            assert original != changed
            report = run / name
            result = run / "result.json"
            manifest = result.read_bytes()
            altered = json.loads(manifest)
            report.write_bytes(changed)
            altered["report_sha256"][str(report)] = verify.digest(report)
            result.write_text(json.dumps(altered))
            try:
                strict_audit.inspect(run, expected, attached=project)
            except ValueError as exc:
                assert str(exc).startswith(name[:3].upper() + " database differs"), exc
                print("rejected", ext, label, exc, flush=True)
            else:
                raise AssertionError(f"Accepted {label}")
            finally:
                report.write_bytes(original)
                result.write_bytes(manifest)

        lvs = (run / "lvs.lvsdb").read_bytes()
        drc = (run / "drc.lyrdb").read_bytes()
        source = pya.Layout()
        source.read(str(run / "layout.gds"))
        original = report_check._contents(run / "lvs.lvsdb", cell.name, source)
        rectangles = list(re.finditer(rb"(?m)^  R\(\((-?\d+) (-?\d+)\) \((\d+) (\d+)\)\)$", lvs))
        assert len(rectangles) >= (2 if case == "hierarchy" else 1)
        trial = folder / "trial.lvsdb"
        for rect in rectangles:
            x, y, w, h = map(int, rect.groups())
            for coords in ((0, 0, 1, 1), (x + 10**6, y, w, h), (x, y + 1, w, h),
                           (x, y, w - 1, h), (x, y, w, h + 1)):
                changed = lvs[:rect.start()] + b"  R((%d %d) (%d %d))" % coords + lvs[rect.end():]
                trial.write_bytes(changed)
                assert report_check._contents(trial, cell.name, source) != original, coords
        print("checked circuit boundaries", case, ext, len(rectangles), flush=True)
        reject("child boundary" if case == "hierarchy" else "top boundary", "lvs.lvsdb", lvs,
               lvs.replace(rectangles[0][0], b"  R((0 0) (1 1))", 1))
        if case == "hierarchy":
            continue
        if ext == "gds":
            reject("source rectangle", "lvs.lvsdb", lvs,
                   lvs.replace(b"(-3300 -5100)", b"(-1300 -5100)", 1))
            reject("category definition", "drc.lyrdb", drc,
                   drc.replace(b"<category>\n   <name>", b"<category>\n   <name>OTHER ", 1))
            reject("cell variant", "drc.lyrdb", drc,
                   drc.replace(b"<variant/>", b"<variant>OTHER</variant>", 1))
        else:
            reject("physical layer", "lvs.lvsdb", lvs, lvs.replace(b"'48/0'", b"'98/0'", 1))
            reject("missing deck output", "drc.lyrdb", drc, drc[:drc.index(b"<categories>")] +
                   b"<categories><category><name>NONE</name></category></categories><items/></report-database>")


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(prefix="native-audit-", dir=os.environ.get("PENGUIN_RESULTS"))).resolve()
    for case, ext in shards.part([("hierarchy", "oas"), ("inv", "gds"), ("inv", "oas")]):
        check(root / f"{case}-{ext}", case, (ext,))
