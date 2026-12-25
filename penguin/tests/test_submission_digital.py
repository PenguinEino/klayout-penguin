# SPDX-License-Identifier: GPL-3.0-or-later
"""LVS of a chip in the digital frame, whose schematic has sizes written as expressions."""
from pathlib import Path
import sys

from penguin import submission

sys.path.insert(0, str(Path(__file__).parent))
import chip_fixture as chip
from chip_check import check, dock
import shards

# The digital frame has diodes with sizes written as expressions. Its drivers have floating inputs here.
for name, layout, match in shards.part((("digital", {}, True), ("digital-open", dict(cut=("Y",)), False))):
    ed, report, job, path = check(name, chip.layout(frame="OSS_FRAME_GIO", **layout), dict(frame="OSS_FRAME_GIO"), hand=False)
    assert report["lvs_match"] is match, dock.results.text
print("Digital frame PASS", flush=True)

dock.shutdown_verification()
print("Digital chip PASS", flush=True)
