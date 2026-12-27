# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the checks of the shuttle before handing in a design.

DRC and LVS look at the drawn shapes. The shuttle then generates the mask
layers from them and checks those once more. Every deck is used unmodified.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from . import chip_reference, system, verify
from .tech import current
from .wording import say

MARKER = ".submission-incomplete"
_EPS = 1e-3  # µm


def basics(top, project):
    """The conditions on names and sizes, in the order of the shuttle's pre_check.py."""
    rules, layout = current(top).submission, top.layout()
    names = {top.name, *(layout.cell(i).name for i in top.called_cells())}
    frames = sorted(names.intersection(rules.frames))
    chip = bool(frames) or top.name.startswith(rules.prefix)
    tops = [c.name for c in layout.top_cells()]
    box, half = top.dbbox(), rules.die / 2
    if chip:
        fits = all(abs(a - b) <= _EPS for a, b in ((box.left, -half), (box.bottom, -half),
                                                   (box.right, half), (box.top, half)))
    else:
        fits = max(box.width(), box.height()) <= rules.die + _EPS
    expected = project["cell"] if project else ""
    named = (not project or top.name == expected) and (not chip or top.name.startswith(rules.prefix))
    legal = not chip or re.fullmatch("[A-Za-z][A-Za-z0-9_]*", top.name) is not None
    refused = sorted(n for n in names if n == rules.forbidden or n.endswith("__" + rules.forbidden))
    return dict(chip=chip, checks=[
        dict(name="top_cells", ok=tops == [top.name], found=tops),
        dict(name="cell_name", ok=named and legal, found=top.name, expected=expected, prefix=rules.prefix if chip else ""),
        dict(name="dbu", ok=abs(layout.dbu - rules.dbu) <= 1e-6, found=layout.dbu, expected=rules.dbu),
        dict(name="size", ok=fits, found=[box.left, box.bottom, box.right, box.top], expected=rules.die),
        dict(name="frame", ok=bool(frames) or not chip, found=frames, expected=list(rules.frames)),
        dict(name="forbidden", ok=not refused, found=refused)])


class Job(verify.Deck):
    """The usual verification, then the mask layers. The dock polls it like verify.Job."""
    def __init__(self, top, project, output_directory, sheet=None):
        tech = current(top)
        if tech is not current() or not tech.submission:
            raise ValueError(f"No submission check for {tech.name}")
        if os.environ.get("PDK") != tech.name or not os.environ.get("PDK_ROOT"):
            raise ValueError(f"Verification requires the {tech.name} Nix shell and decks")
        self.top, self.project, self.cell = top, project, top.name
        self.basics = basics(top, project)
        self.commands, self.processes = [], []
        self.stage = 0
        self.started = time.monotonic()
        pdk = Path(os.environ["PDK_ROOT"]) / tech.name
        masks = [pdk / tech.submission.mask_deck, pdk / tech.submission.check_deck]
        # Without a matching schematic there is no LVS. The other checks still help.
        self.drawn = None
        self.sheet = None  # Of a framed chip, which cannot be a Penguin project.
        self.reference = self.lvs = None
        self.lvs_note = ""
        if project and top.name == project["cell"]:
            try:
                self.drawn = verify.Job(top, project, output_directory)
            except verify.Unread as exc:
                self.lvs_note = exc.args[0]
        try:
            if self.drawn:
                self.tool, self.directory = self.drawn.tool, self.drawn.directory
                self.gds, self.layout_hash = self.drawn.gds, self.drawn.layout_hash
                self.manifest, decks = self.drawn.manifest, []
                self.inputs = dict(self.drawn.inputs)
            else:
                self.tool = verify.verifier_identity()
                root = Path(output_directory).expanduser().resolve()
                root.mkdir(parents=True, exist_ok=True)
                self.directory = Path(tempfile.mkdtemp(
                    prefix=datetime.now().strftime("submission-%Y%m%d-%H%M%S-"), dir=root))
                self.gds, self.manifest = self.directory / "layout.gds", self.directory / "verification-input.json"
                self.layout_hash = verify.write_snapshot(top, self.gds)
                self.manifest.write_text(json.dumps(dict(project=project), ensure_ascii=False, allow_nan=False),
                                         encoding="utf-8")
                decks = [pdk / tech.drc_deck]
                self.inputs = {str(f): verify.digest(f) for f in (self.gds, self.manifest)}
                if self.basics["chip"]:
                    self._read_sheet(sheet, tech)
                if self.reference:
                    decks.append(pdk / tech.lvs_deck)
            self.incomplete = self.directory / MARKER
            self.incomplete.touch(exist_ok=False)
            self.inputs.update((str(f), verify.digest(f)) for f in verify.deck_sources([*decks, *masks]))
            self.drc, self.mask, self.report = (self.directory / n for n in ("drc.lyrdb", "mask.gds", "mask.lyrdb"))
            self.steps = [("MDP", masks[0], dict(input=self.gds, cellname=self.cell, output=self.mask), self.mask),
                          ("IP62", masks[1], dict(input=self.mask, top_cell=self.cell, report=self.report),
                           self.report)]
            if decks:
                self.steps.insert(0, ("DRC", decks[0], dict(input=self.gds, top_cell=self.cell, report=self.drc),
                                      self.drc))
            if self.reference:
                self.lvs = self.directory / "lvs.lvsdb"
                self.steps.insert(1, ("LVS", decks[1],
                                      dict(input=self.gds, top_cell=self.cell, circuit=self.reference,
                                           extracted=self.directory / "layout.extracted", report=self.lvs,
                                           **dict(tech.lvs_options), **dict(tech.submission.lvs_options)), self.lvs))
            self.outputs = {}
            self.base = None
            if not self.drawn:
                self._start(0)
        except BaseException:
            if self.drawn:
                self.drawn.cancel()
            raise

    def _read_sheet(self, sheet, tech):
        """LVS stays unrun, with the reason, when the sheet is absent or has a part the deck cannot read."""
        if sheet is None:
            self.lvs_note = say(f"レイアウトと同じフォルダーに、チップの回路図 {self.cell}.sch がない",
                                f"no chip schematic {self.cell}.sch beside the layout")
            return
        try:
            text, files = chip_reference.read(sheet, self.cell, tech.submission.models)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            self.lvs_note = f"{Path(sheet).name}: {exc}"
            return
        self.lvs_note = ""
        self.sheet = str(sheet)
        self.reference = self.directory / "reference.spice"
        self.reference.write_text(text, encoding="utf-8", newline="\n")
        # Not the files of this moment. They may have been saved after Xschem read them.
        self.inputs.update({str(self.reference): verify.digest(self.reference)}, **files)

    @property
    def _running(self):
        return self.drawn if self.drawn and self.base is None else None

    @property
    def stage_name(self):
        return self._running.stage_name if self._running else self.steps[self.stage][0]

    def _start(self, stage):
        self.stage = stage
        name, deck, params, _ = self.steps[stage]
        log = self.directory / (name.lower() + ".log")
        self._launch(self._command(deck, params), log)
        self._await(self.processes[-1], log)

    def cancel(self):
        if self.result is not None:
            return
        if self._running:
            self.cancelled = True
            self._running.cancel()
        else:
            super().cancel()

    def check_deadline(self):
        if self.result is not None:
            return
        if self._running:
            self._running.check_deadline()
        else:
            super().check_deadline()

    def _unchanged(self):
        changed = [f for files in (self.inputs, self.outputs) for f, sha in files.items() if verify.digest(f) != sha]
        if changed or self.project and verify.schematic.stale(self.project):
            raise RuntimeError(f"Verification inputs changed. Outdated results in {self.directory}")
        if basics(self.top, self.project) != self.basics:
            raise RuntimeError("Layout changed during verification. Run the submission check again")

    def poll(self, validate=None):
        if self.cancelled or self.result:
            return self.result
        if self._running:
            report = self._running.poll(validate)
            if report is None or self.cancelled:
                return None
            self.base = report
            self.outputs.update(report["report_sha256"])
            self._unchanged()
            self._start(0)
            return None
        self.check_deadline()
        status = self.process.poll()
        if status is None:
            return None
        output = self.steps[self.stage][3]
        if status or not output.is_file():
            raise RuntimeError(f"Deck failed. See {self.log}")
        self._unchanged()
        files = [output, self.log]
        if output == self.lvs:
            files.append(self.directory / "layout.extracted")
        self.outputs.update((str(f), verify.digest(f)) for f in files)
        if self.stage + 1 < len(self.steps):
            if validate:
                validate()
            if not self.cancelled:
                self._start(self.stage + 1)
            return None
        return self._finish(validate)

    def _count(self, path):
        raw = path.read_bytes()
        if verify.hashlib.sha256(raw).hexdigest() != self.outputs[str(path)]:
            raise RuntimeError(f"{path.name} changed during verification")
        return verify.drc_count(raw, self.cell)

    def _finish(self, validate):
        # LVS that did not run is None: neither a match nor a mismatch.
        match, port_error = None, ""
        if self.lvs:
            log = (self.directory / "lvs.log").read_text(encoding="utf-8", errors="replace").splitlines()
            match = current().compare_lvs(log)
            dropped = match and chip_reference.missing_ports(
                self.reference.read_text(encoding="utf-8"),
                (self.directory / "layout.extracted").read_text(encoding="utf-8"), self.cell)
            if dropped:
                port_error = say("レイアウトから読み取れないピン: ", "Pins not found in the layout: ") + ", ".join(dropped)
        base = self.base or dict(
            tool=self.tool, cell=self.cell, drc_count=self._count(self.drc), deck_lvs_match=match,
            lvs_match=match and not port_error, port_error=port_error, omitted_ports=[],
            directory=str(self.directory), drc_report=str(self.drc), lvs_report=str(self.lvs or ""),
            drc_log=str(self.directory / "drc.log"), lvs_log=str(self.directory / "lvs.log") if self.lvs else "",
            layout_sha256=self.layout_hash,
            source_sha256=self.project["revision"] if self.project else None)
        result = dict(base, commands=[*base.get("commands", ()), *self.commands],
                      input_sha256=self.inputs, report_sha256=self.outputs,
                      submission=dict(self.basics, mask_count=self._count(self.report), mask_layout=str(self.mask),
                                      mask_report=str(self.report), schematic=self.sheet, lvs_note=self.lvs_note))
        if validate:
            validate(result)
        if self.cancelled:
            return None
        staged = self.directory / ".submission.tmp"
        with staged.open("x", encoding="utf-8") as output:
            output.write(json.dumps(result, indent=2) + "\n")
        self._unchanged()
        system.replace(staged, self.directory / "submission.json")
        self._unchanged()
        self.incomplete.unlink()
        self.result = result
        return result


def passed(report):
    """The verdict of the shuttle. A single cell can be clean, but is not a chip yet."""
    extra = report["submission"]
    return (report["lvs_match"] is True and not report["drc_count"] and not extra["mask_count"]
            and all(c["ok"] for c in extra["checks"]))


def current_for(ed, report):
    """Cells outside of the verified top are not part of its revision."""
    extra = report.get("submission")
    return not extra or basics(ed.top, ed.project) == {k: extra[k] for k in ("chip", "checks")}
