# SPDX-License-Identifier: GPL-3.0-or-later
"""Batch KLayout entry point. Only the editor supplies the request and working directory."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from penguin import schematic, strict_audit, verify


def audit(request):
    project = request["project"]
    run = Path(request["run"])
    Path("stage").write_text("Checking Xschem source")
    schematic.authenticate_source(project)
    Path("stage").write_text("Checking reports and extracting LVS")
    data = strict_audit.inspect(run, request["revision"], attached=project)
    data["report_sha256"].update(request["watched"])
    Path("stage").write_text("Checking file revisions")
    stamp = strict_audit.file_versions(data)
    for group in ("input_sha256", "report_sha256"):
        for name, sha in data[group].items():
            if verify.digest(name) != sha:
                raise ValueError(f"{Path(name).name} changed during audit")
    if stamp != strict_audit.file_versions(data):
        raise ValueError("Files changed during audit")
    return dict(report=data, stamp=stamp)


try:
    output = audit(strict_audit.read_json(Path("request.json")))
except Exception as exc:
    output = dict(error=str(exc))
Path("response.json").write_text(json.dumps(output, allow_nan=False), encoding="utf-8")
