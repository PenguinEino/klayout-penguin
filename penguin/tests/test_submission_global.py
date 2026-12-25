# SPDX-License-Identifier: GPL-3.0-or-later
"""A supply that reaches the circuit as a .GLOBAL net, against the official deck run by hand."""
from pathlib import Path
import sys

from penguin import submission

sys.path.insert(0, str(Path(__file__).parent))
import chip_fixture as chip
from chip_check import check, dock
import shards

# The sheet has no VDD pin on the block. Only the .GLOBAL line ties it to the pad.
for name, layout, match in shards.part((("tied", {}, True), ("dead", dict(bare=("VDD",)), False), ("open", dict(cut=("VDD",)), False))):
    ed, report, job, path = check(name, chip.layout(inverter="INV_G", **layout), dict(inverter="INV_G"))
    assert report["lvs_match"] is match and submission.passed(report) is match, name
dock.shutdown_verification()
print("Global supply PASS", flush=True)
