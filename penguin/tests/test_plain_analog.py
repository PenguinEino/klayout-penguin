# SPDX-License-Identifier: GPL-3.0-or-later
"""The same GDS and .sch give the same DRC and LVS results without Penguin: NAND2 and analog."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plain_flow import PlainFlow, main

main(PlainFlow, "nand", "mirror", "differential")
