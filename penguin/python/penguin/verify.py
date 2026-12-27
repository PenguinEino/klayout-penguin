# SPDX-License-Identifier: GPL-3.0-or-later
"""Run unmodified KLayout decks against immutable inputs; poll from Qt or wait in batch."""
from datetime import datetime
import hashlib
import json
import errno
import os
import re
from pathlib import Path
import subprocess
import tempfile
import time
from xml.etree import ElementTree

from . import programs, schematic, signoff, snapshot
from .physical import Physical
from .tech import current, pya
from .wording import say


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verifier_env():
    # In the Nix shell this runs the unmodified KLayout, without the editor's native interposition.
    env = os.environ.copy()
    env.pop("DYLD_LIBRARY_PATH", None)
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("KLAYOUT_PYTHONPATH", None)
    return env


_version = None  # (absolute path, launcher digest, version), never a verification result.


def verifier_identity():
    return programs.finish(_identity())


def _identity():
    global _version
    launcher = programs.klayout()
    if not launcher:
        raise ValueError("Missing KLayout verifier")
    executable = str(Path(launcher).resolve(strict=True))
    sha = digest(executable)
    if _version is None or _version[:2] != (executable, sha):
        run = yield [executable, "-v"], dict(env=verifier_env(), timeout=30)
        run.check_returncode()
        version = run.stdout.strip()
        if not version.startswith("KLayout ") or digest(executable) != sha:
            raise ValueError("Unknown KLayout version")
        _version = executable, sha, version
    return dict(executable=executable, sha256=sha, version=_version[2])


def deck_sources(decks):
    """Track KLayout %include dependencies in addition to entry points."""
    for path, _ in _deck_files(decks):
        yield path


def _deck_files(decks, locations=None):
    """Sign the same bytes that select the next files to include."""
    seen = set()
    pending = list(decks)
    while pending:
        source = pending.pop()
        path = source.resolve(strict=True)
        if locations is not None:
            locations[source] = path  # A link can change while its original target stays intact.
        if path in seen:
            continue
        seen.add(path)
        raw = path.read_bytes()
        yield path, raw
        for name in re.findall(r"(?m)^\s*#\s*%include\s+([^\s]+)", raw.decode()):
            pending.append(path.parent / name)


def _snapshot(top, path):
    options = pya.SaveLayoutOptions()
    options.gds2_write_timestamps = False
    top.write(str(path), options)
    return snapshot.ordered(path.read_bytes())


def write_snapshot(top, path):
    path = Path(path)
    data = _snapshot(top, path)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def revision(top):
    with tempfile.TemporaryDirectory() as folder:
        return hashlib.sha256(_snapshot(top, Path(folder) / "revision.gds")).hexdigest()


def _check_terminals(gds, project, omitted):
    """Check the submitted snapshot, independent of the live editor and net tags."""
    layout = pya.Layout()
    layout.read(str(gds))
    top = layout.cell(project["cell"])
    if top is None:
        raise ValueError("Missing top cell in submitted GDS")
    state = Physical(top, schematic.anchors(top, project))
    for issue in state.report():
        if issue.rule in ("SHORT", "OPEN", "MISSING"):
            raise ValueError(f"{issue.rule} on schematic terminals: {issue.message}")
    if omitted:
        from . import editor
        labels = editor.anchors(top, project)
        for net in omitted:
            port = next((a for a in state.anchors if a.label == "port." + net), None)
            if port is None or state.probe(port.layer, port.point) != {net}:
                raise ValueError(f"{net}: missing unused port landing")
            key = state._cluster(port.layer, port.point)
            if [a for a in labels if state._cluster(a.layer, a.point) == key] != [port]:
                raise ValueError(f"{net}: omitted pin is not isolated")


def reads_schematic(report):
    return report["source_sha256"] is not None


def same_source(project, report):
    """DRC alone is about any schematic. A submission check without one needs it to stay that way."""
    if not reads_schematic(report):
        return project is None or "submission" not in report
    return project is not None and project["revision"] == report["source_sha256"]


def headline(report):
    count = "not run" if report["drc_count"] is None else report["drc_count"]
    return f"DRC {count} · LVS " + signoff.summary(report)


def short(report):
    """The verdict in the fewest words. What did not run is a dash, never a pass."""
    if report is None:
        return "DRC — · LVS —"
    count, match = report["drc_count"], report["lvs_match"]
    lvs = "—" if match is None else "match" if match else "blocked" if report["port_error"] else "mismatch"
    text = f"DRC {'—' if count is None else count} · LVS {lvs}"
    if extra := report.get("submission"):
        text += f" · Mask {extra['mask_count']}"
        if bad := sum(not c["ok"] for c in extra["checks"]):
            text = f"Name {bad} · {text}"
    return text


def completes(kind, report):
    """Whether this kind of check leaves out one that the report has."""
    if report is None or "submission" in report or len(kind.checks) != 1:
        return False
    return report["lvs_match" if kind.checks == ("DRC",) else "drc_count"] is not None


_OF_DRC = "drc_count", "drc_report", "drc_log"


def rest(kind, report):
    """The half of a report that this kind of check does not run again, or None."""
    if not completes(kind, report):
        return None
    if kind.checks == ("DRC",):
        return dict(report, drc_count=None, drc_report="", drc_log="")
    return dict(report, lvs_match=None, deck_lvs_match=None, lvs_report="", lvs_log="", port_error="",
                omitted_ports=[], source_sha256=None)


def join(before, new):
    """DRC of one run and LVS of another, about the same layout and with the same KLayout.

    Only in memory: each folder keeps the record of its own run.
    """
    decks = before["input_sha256"].items() & new["input_sha256"].items()
    if (any(before[k] != new[k] for k in ("tool", "cell", "layout_sha256"))
            or len(decks) != len(before["input_sha256"].keys() & new["input_sha256"].keys())):
        raise ValueError("Not the same layout or decks")
    drc, lvs = (new, before) if new["lvs_match"] is None else (before, new)
    return dict(lvs, **{k: drc[k] for k in _OF_DRC}, directory=lvs["directory"],
                commands=[*drc["commands"][:1], *lvs["commands"][-1:]],
                input_sha256={**drc["input_sha256"], **lvs["input_sha256"]},
                report_sha256={**drc["report_sha256"], **lvs["report_sha256"]})


def drc_count(raw, cell):
    """Items of a complete report for this cell. A damaged report is not zero violations."""
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise RuntimeError(f"Invalid DRC report for {cell}") from exc
    tops = [node.text for node in root.iter("top-cell")]
    if root.tag != "report-database" or tops[-1:] != [cell]:
        raise RuntimeError(f"Invalid DRC report for {cell}")
    return sum(1 for _ in root.iter("item"))


class Unread(ValueError):
    """LVS cannot judge this schematic. It stays unrun, for the reason in args[0]."""
    def __str__(self):
        return say("LVS は未実行: ", "LVS not run: ") + self.args[0]


def _readable(project):
    unread = [line for line in schematic.spice.parse(project["spice"])[1] if not schematic.spice.is_global(line)]
    if unread:
        raise Unread(say(f"回路図に対応していない行: {unread[0]}", f"unsupported line in the schematic: {unread[0]}"))
    cells = [project]
    for spec in cells:  # SPICE takes the kind of a line from its first letter.
        for block in spec.get("blocks", ()):
            name = block["name"]
            if name[:1] not in ("x", "X"):
                raise Unread(say(f"{spec['cell']} のブロック {name} を、x で始まる名前（x1 など）に変えてください",
                                 f"rename block {name} in {spec['cell']} so that it starts with x, such as x1"))
        cells.extend(schematic.children(spec))


def side_by_side():
    """Whether DRC and LVS may run at once: one core each, and as many left to the editor and the rest."""
    try:
        cores = len(os.sched_getaffinity(0))
    except AttributeError:  # macOS
        cores = os.cpu_count() or 1
    return cores >= 4


class Deck:
    """Official decks, each in a process group that this object owns. One of them is awaited at a time."""
    checks = "DRC", "LVS"
    reads_schematic = True
    present = False  # Open the explained result when a user started this run.
    cancelled = False
    result = None

    def _command(self, deck, params):
        cmd = [self.tool["executable"], "-b", "-r", str(deck)]
        for name, value in params.items():
            cmd.extend(("-rd", f"{name}={value}"))
        return cmd

    def _launch(self, cmd, log):
        self.commands.append(cmd)
        with log.open("wb") as stream:
            # A dedicated process group lets cancel reap helpers the deck spawns.
            self.processes.append(subprocess.Popen(cmd, cwd=self.directory, env=verifier_env(),
                                                   stdout=stream, stderr=subprocess.STDOUT,
                                                   start_new_session=True))

    def _await(self, process, log):
        self.process, self.log = process, log
        self.deadline = time.monotonic() + 300

    def cancel(self):
        if self.result is not None:
            return
        self.cancelled = True
        # Target only the Popen handles created by this job, never a process
        # name, saved PID, or a command read from an external record.
        # The group id is the Popen child's PID, which stays reserved until
        # wait() reaps it, so the signal cannot reach an unrelated group.
        for process in self.processes:
            programs.stop_child(process)
        for process in self.processes:
            process.wait()

    def check_deadline(self):
        if time.monotonic() >= self.deadline:
            self.cancel()
            raise RuntimeError(f"Deck timed out. See {self.log}")

    def progress(self):
        elapsed = int(time.monotonic() - self.started)
        return f"{self.cell} · {self.stage_name} · {elapsed // 60:02d}:{elapsed % 60:02d}"


class Job(Deck):
    """DRC and LVS of one snapshot. With defer, poll() also advances the verifier probe and fresh export.

    LVS may run ahead, but nothing of it is read before DRC has ended well.
    """
    record = "result.json"  # What the strict audit and Open saved results read.

    def __init__(self, top, project, output_directory, *, defer=False):
        tech = current(top)
        if tech is not current():
            raise ValueError(f"No official verification adapter for {tech.name}")
        if (os.environ.get("PDK") != tech.name or not os.environ.get("PDK_ROOT")
                or not tech.drc_deck or not tech.lvs_deck):
            raise ValueError(f"Verification requires the {tech.name} Nix shell and decks")
        self.project = None
        if self.reads_schematic:
            self._attached(top, project, tech)
            if defer:
                _readable(project)  # Refuse unsupported rows immediately, and check the fresh export again.
            self.project = project if defer else programs.finish(self._reference(project))
        self.cell = top.name
        root = Path(output_directory).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        if not os.access(root, os.W_OK):  # Name the folder, not the one made in it.
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(root))
        directory = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("verification-%Y%m%d-%H%M%S-"), dir=root))
        self.directory = directory
        self.drc = self.lvs = self.manifest = None
        # Remains on disk after interruption, failure or cancellation, even
        # when both deck processes happened to finish before the next poll.
        self.incomplete = directory / ".incomplete"
        self.incomplete.touch(exist_ok=False)
        self.cancelled = False
        self.gds = directory / "layout.gds"
        self.layout_hash = write_snapshot(top, self.gds)
        pdk = Path(os.environ["PDK_ROOT"]) / tech.name
        self.decks, self.params = [], []
        self.inputs = {str(self.gds): self.layout_hash}
        if "DRC" in self.checks:
            self.drc = directory / "drc.lyrdb"
            self.decks.append(pdk / tech.drc_deck)
            self.params.append(dict(report=self.drc))
        if "LVS" in self.checks:
            self.lvs = directory / "lvs.lvsdb"
            self.spice = directory / "reference.spice"
            self.manifest = directory / "verification-input.json"
            proof = json.dumps({"project": project, "terminals": schematic.process.SPICE_TERMINALS},
                               ensure_ascii=False, allow_nan=False).encode("utf-8")
            if defer:
                # The editor can change while we wait for Xschem. Compare its
                # fresh export to the exact project submitted at the click.
                self.project = json.loads(proof)["project"]
            for path, data in ((self.spice, self.project["spice"].encode("utf-8")), (self.manifest, proof)):
                path.write_bytes(data)
                self.inputs[str(path)] = hashlib.sha256(data).hexdigest()
            self.decks.append(pdk / tech.lvs_deck)
            self.params.append(dict(circuit=self.spice, extracted=directory / "layout.extracted", report=self.lvs,
                                    **dict(tech.lvs_options)))
        self._deck_locations = {}
        for f, raw in _deck_files(self.decks, self._deck_locations):
            self.inputs[str(f)] = hashlib.sha256(raw).hexdigest()
        self.commands, self.processes = [], []
        self.logs = [directory / f"{check.lower()}.log" for check in self.checks]
        self.result = None
        self.started = time.monotonic()
        self.stage, self.process, self.waiting, self.drc_hash = 0, None, None, None
        self._preparation = None
        try:
            if defer:
                self._preparation = programs.pending(self._prepare(defer))
                self._advance()
            else:
                programs.finish(self._prepare(defer))
        except BaseException:
            self.cancel()  # Nobody else knows the first deck when the second cannot start.
            raise

    @staticmethod
    def _attached(top, project, tech):
        if project["pdk"] != tech.name or schematic.stale(project) or project.get("pending"):
            raise ValueError("Apply all schematic updates before verification")
        if top.name != project["cell"]:
            raise ValueError(f"LVS requires a top cell named {project['cell']!r}")
        schematic.validate_reference(project)

    @staticmethod
    def _reference(project):
        """The schematic as Xschem exports it now, if that is what the layout was drawn from."""
        fresh = yield from schematic.reading(project["source"])
        schematic.validate_reference(fresh)
        for k in ("spice", "ports", "devices", "blocks", "symbols", "header_symbol", "globals", "revision"):
            if project.get(k) != fresh.get(k):
                raise ValueError(f"Schematic {k} differs from Xschem export. Reload before verifying.")
        _readable(fresh)
        return fresh

    def _prepare(self, defer):
        self.tool = yield from _identity()
        self._check_inputs()
        parallel = len(self.checks) > 1 and side_by_side()
        if parallel:
            # DRC is independent of the schematic. On the dock it can already
            # run during export. Never launch LVS on an unconfirmed reference.
            self._start(0)
            self._watch(0)
        if defer and self.reads_schematic:
            self.project = yield from self._reference(self.project)
            self._check_inputs()
            if self.drc_hash and digest(self.drc) != self.drc_hash:
                raise RuntimeError("DRC report changed during export")
        if parallel:
            self._start(1)
        else:
            self._start(0)
            self._watch(0)

    def _advance(self):
        self.waiting, self.until = next(self._preparation, (None, None))

    def cancel(self):
        try:
            if self._preparation is not None:
                self._preparation.close()
        finally:
            super().cancel()

    def check_deadline(self):
        if self.waiting and time.monotonic() >= self.until:
            self.cancel()
            raise RuntimeError(f"Verification preparation timed out in {self.directory}")
        if self.process:
            super().check_deadline()

    def ready(self):
        """The dock need not read the manifest or refresh the window just to check a child's exit."""
        if self.waiting and (self.waiting.poll() is not None or time.monotonic() >= self.until):
            return True
        if self.process is None:
            return False
        if time.monotonic() >= self.deadline:
            return True
        if self.waiting and self.drc_hash:
            return False  # Already observed DRC finish during the export.
        return self.process.poll() is not None

    def _start(self, stage):
        self._launch(self._command(self.decks[stage],
                                   dict(input=self.gds, top_cell=self.cell, **self.params[stage])), self.logs[stage])

    def _watch(self, stage):
        self.stage = stage
        self._await(self.processes[stage], self.logs[stage])

    @property
    def stage_name(self):
        if self.stage == 0 and any(p.poll() is None for p in self.processes[1:]):
            return "DRC + LVS"
        return self.checks[self.stage]

    def _outdated(self):
        return (self.project is not None and schematic.stale(self.project)
                or any(source.resolve(strict=True) != target for source, target in self._deck_locations.items()))

    def _check_inputs(self):
        if (self._outdated() or digest(self.tool["executable"]) != self.tool["sha256"]
                or any(digest(f) != h for f, h in self.inputs.items())):
            raise RuntimeError(f"Verification inputs changed. Outdated results in {self.directory}")

    def check_files(self, result):
        if self._outdated() or any(
                digest(f) != h for group in ("input_sha256", "report_sha256") for f, h in result[group].items()):
            raise RuntimeError(f"Verification files changed before publication. Outdated results in {self.directory}")

    def _finished(self):
        status = self.process.poll()
        if status is None:
            return False
        if status or not self.params[self.stage]["report"].is_file():
            raise RuntimeError(f"Deck failed. See {self.log}")
        return True

    def poll(self, validate=None):
        if self.cancelled:
            return None
        if self.result:
            return self.result
        self.check_deadline()
        if self.waiting:
            # A large schematic can still be exporting after DRC ends.
            # Bind its report now, before resuming the export or launching LVS.
            if self.process and self.drc_hash is None and self._finished():
                self.drc_hash = digest(self.drc)
            if self.waiting.poll() is None:
                return None
            self._advance()
            return None
        if not self._finished():
            return None
        self._check_inputs()
        if self.stage + 1 < len(self.checks):
            if validate:
                validate()
            if self.cancelled:
                return None
            self.drc_hash = self.drc_hash or digest(self.drc)
            if len(self.processes) == 1:
                self._start(1)
            self._watch(1)
            return None
        # Hash and parse the same bytes, so a report replaced after reading
        # can neither be counted under its old hash nor recorded unverified.
        extracted = self.directory / "layout.extracted"
        drc_log, lvs_log = (self.directory / name for name in ("drc.log", "lvs.log"))
        drc = (self.drc, drc_log) if self.drc else ()
        lvs = (self.lvs, lvs_log, extracted) if self.lvs else ()
        raw = {f: f.read_bytes() for f in (*lvs, *drc)}
        hashes = {str(f): hashlib.sha256(data).hexdigest() for f, data in raw.items()}
        if drc and lvs and self.drc_hash != hashes[str(self.drc)]:
            raise RuntimeError("DRC report changed during LVS")
        # A check that did not run is None: neither a pass nor a failure.
        count = drc_count(raw[self.drc], self.cell) if drc else None
        match, error, omitted = None, "", []
        if lvs:
            if not raw[self.lvs]:
                raise RuntimeError("Empty LVS database")
            match = current().compare_lvs(raw[lvs_log].decode(errors="replace").splitlines())
        if match:
            # A positive deck result alone can hide an open external pin.
            # Keep the original verdict and reports available for inspection.
            proof = json.loads(self.manifest.read_text(encoding="utf-8"))
            try:
                omitted = signoff.compare(proof["project"], proof["terminals"],
                                          self.spice.read_text(encoding="utf-8"),
                                          raw[extracted].decode("utf-8"))
                _check_terminals(self.gds, proof["project"], omitted)
            except (ValueError, RuntimeError, UnicodeDecodeError) as exc:
                error = str(exc) or "Incomplete port evidence"
        result = {"tool": self.tool, "commands": self.commands, "cell": self.cell, "drc_count": count,
                  "deck_lvs_match": match, "port_error": error, "omitted_ports": omitted,
                  "lvs_match": match and not error, "directory": str(self.directory),
                  "drc_report": str(self.drc or ""), "lvs_report": str(self.lvs or ""),
                  "drc_log": str(drc_log) if drc else "", "lvs_log": str(lvs_log) if lvs else "",
                  "layout_sha256": self.layout_hash, "source_sha256": self.project and self.project["revision"],
                  "input_sha256": self.inputs,
                  "report_sha256": hashes}
        if validate:
            validate(result)
        if self.cancelled:
            return None
        staged = self.directory / ".result.tmp"
        with staged.open("x", encoding="utf-8") as output:
            output.write(json.dumps(result, indent=2) + "\n")
        self.check_files(result)
        staged.replace(self.directory / self.record)
        # A change while the record is being installed leaves .incomplete.
        self.check_files(result)
        self.incomplete.unlink()
        self.result = result
        return result


class DrcJob(Job):
    """DRC alone. It needs no schematic, and its record cannot be taken for a full one."""
    checks = "DRC",
    reads_schematic = False
    record = "drc.json"


class LvsJob(Job):
    checks = "LVS",
    record = "lvs.json"


def run(top, project, output_directory):
    job = Job(top, project, output_directory)
    try:
        while not job.poll():
            if not job.ready():
                time.sleep(.01)
        return job.result
    finally:
        job.cancel()
