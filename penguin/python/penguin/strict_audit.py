# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent strict audit shared by batch acceptance and the editor."""
import hashlib
import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET

from . import report_check, schematic, signoff, verify
from .tech import current


def require(condition, diagnostic):
    if not condition:
        raise ValueError(diagnostic)


def parse_json(raw, name):
    def unique(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), f"Duplicate field in {name}")
        return data

    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    require(isinstance(data, dict), f"Expected an object in {name}")
    return data


def read_json(path):
    return parse_json(path.read_bytes(), path.name)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_execution(run, data):
    tech = current()
    pdk = Path(os.environ["PDK_ROOT"]) / tech.name
    decks = [pdk / tech.drc_deck, pdk / tech.lvs_deck]
    tool = verify.verifier_identity()
    require(data.get("tool") == tool, f"Missing or changed KLayout verifier in {run}")
    require(data["directory"] == str(run), f"Wrong verification directory in {run}")
    # Match the entire argv, including order and multiplicity. A duplicate
    # -rd can override a valid setting earlier in the command.
    common = ["-rd", f"input={run / 'layout.gds'}", "-rd", f"top_cell={data['cell']}"]
    drc, lvs = ([tool["executable"], "-b", "-r", str(deck), *common] for deck in decks)
    drc.extend(["-rd", f"report={run / 'drc.lyrdb'}"])
    lvs.extend(["-rd", f"circuit={run / 'reference.spice'}", "-rd", f"extracted={run / 'layout.extracted'}",
                "-rd", f"report={run / 'lvs.lvsdb'}"])
    for name, value in tech.lvs_options:
        lvs.extend(["-rd", f"{name}={value}"])
    require(data["commands"] == [drc, lvs], f"Unexpected verification command in {run}")
    reports = dict(drc_report="drc.lyrdb", lvs_report="lvs.lvsdb", drc_log="drc.log", lvs_log="lvs.log")
    for key, name in reports.items():
        require(data[key] == str(run / name), f"Wrong {key} in {run}")
    inputs = [run / name for name in ("layout.gds", "reference.spice", "verification-input.json")]
    inputs.extend(verify.deck_sources(decks))
    outputs = [run / name for name in (*reports.values(), "layout.extracted")]
    # Return the exact bytes that matched each recorded hash. Callers parse
    # these, never a second read that could see a replaced file.
    blobs = {}
    for group, files in (("input_sha256", inputs), ("report_sha256", outputs)):
        require(isinstance(data[group], dict), f"Invalid {group}")
        expected = {str(f) for f in files}
        changed = expected.symmetric_difference(data[group])
        require(not changed, f"Unexpected or missing {group} paths: {sorted(changed)}")
        for f in files:
            require(f.is_file() and not f.is_symlink(), f"Missing or indirect artifact: {f.name}")
            raw = f.read_bytes()
            require(data[group][str(f)] == hashlib.sha256(raw).hexdigest(), f"Changed {group}: {f.name}")
            blobs[f] = raw
    return blobs


def recheck(data, versions):
    # Path-based checks (GDS terminals, regenerated decks) read files again.
    # Any write during the audit changes ctime even if the content is restored.
    for group in ("input_sha256", "report_sha256"):
        for name, sha in data[group].items():
            require(digest(Path(name)) == sha, f"{Path(name).name} changed during audit")
    require(file_versions(data) == versions, "Files changed during audit")


def inspect(run, expected, *, sidecar=None, attached=None):
    run = run.resolve()
    require(not os.path.lexists(run / ".incomplete"), "Verification incomplete or cancelled")
    path = run / "result.json"
    data = read_json(path)
    # Stamp before reading so a write during the audit is detected even if
    # the content is restored. A missing file gets the specific diagnostic.
    try:
        versions = file_versions(data)
    except (KeyError, TypeError, AttributeError, OSError):
        versions = None
    blobs = check_execution(run, data)
    require(versions is not None, f"Files changed during audit in {run}")
    require(data["layout_sha256"] == expected == hashlib.sha256(blobs[run / "layout.gds"]).hexdigest(),
            "Layout differs from verified GDS")
    proof = parse_json(blobs[run / "verification-input.json"], "verification-input.json")
    project = proof["project"]
    require(project["cell"] == data["cell"] and project["revision"] == data["source_sha256"],
            "Wrong top cell or schematic revision")
    if attached is not None:
        require(json.dumps(project, sort_keys=True) == json.dumps(attached, sort_keys=True),
                "Saved verification project differs from attached schematic")
        require(blobs[run / "reference.spice"] == attached["spice"].encode("utf-8"),
                "Reference SPICE differs from attached Xschem netlist")
    if sidecar is not None:
        saved = read_json(Path(sidecar))
        schematic.split(saved)
        require(saved == project, f"Verification project differs from {sidecar}")
    require(project["pdk"] == current().name and
            proof["terminals"] == {k: list(v) for k, v in schematic.process.SPICE_TERMINALS.items()},
            f"Unexpected process or terminal definitions in {run}")
    omitted = signoff.compare(project, proof["terminals"], blobs[run / "reference.spice"].decode("utf-8"),
                              blobs[run / "layout.extracted"].decode("utf-8"))
    require(data["deck_lvs_match"] is True and data["port_error"] == "" and data["omitted_ports"] == omitted,
            f"Port integrity failure in {run}")
    verify._check_terminals(run / "layout.gds", project, omitted)
    require("WARNING rules disabled" not in blobs[run / "drc.log"].decode("utf-8"), f"Disabled warnings in {run}")
    drc = ET.fromstring(blobs[run / "drc.lyrdb"])
    require(drc.tag == "report-database" and drc.findall("items") and len(drc.findall("top-cell")) == 1
            and drc.findtext("top-cell") == data["cell"]
            and not list(drc.iter("item")) and type(data["drc_count"]) is int and data["drc_count"] == 0,
            "Missing or nonzero DRC result for top cell")
    log = blobs[run / "lvs.log"].decode("utf-8").splitlines()
    version = data["tool"]["version"].split()[1]
    require([line for line in log if line.startswith("Klayout version =>")] ==
            [f"Klayout version => {version} (Using recommended API)"], f"Wrong LVS version in {run}")
    require("Starting TR-1um LVS Comparison" not in log, f"Relaxed port comparison in {run}")
    for line in ["Checking ports ..",
                 "Starting TR-1um LVS Comparison in strict port mode",
                 "Unset equivalent_pins for STDCELL (strict_stdcel_pins=true)",
                 "flag_missing_ports enabled: missing/mislabeled top-level ports are treated as errors",
                 "INFO : Congratulations! Netlists match."]:
        require(log.count(line) == 1, f"Missing or duplicate strict LVS evidence: {line}")
    require(data["lvs_match"] is True and "ERROR : Netlists don't match" not in log, "LVS mismatch")
    for name in ("layout.extracted", "reference.spice", "lvs.lvsdb"):
        require(blobs[run / name], run / name)
    report_check.check(run, project, expected)
    recheck(data, versions)
    return data


def file_versions(report):
    return tuple((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                 for group in ("input_sha256", "report_sha256") for f in report[group]
                 for st in [os.stat(f)])
