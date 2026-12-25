# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the reviewed TR-1um inventory without running or rewriting the deck."""
from collections import Counter, defaultdict
from hashlib import sha256
import os
from pathlib import Path
import re
import unittest

from penguin.tr1um import TR1UM

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/drawing-layers.md"
DECK = Path(os.environ["PDK_ROOT"]) / TR1UM.name / TR1UM.drc_deck


def inventory(deck):
    sources = re.findall(r"^# %include (\S+)", deck.read_text(), re.M)
    counts = defaultdict(Counter)
    hashes = []
    for path in [*(deck.parent / name for name in sources), deck, ROOT / "python/penguin/tr1um.py"]:
        hashes.append(f"{sha256(path.read_bytes()).hexdigest()}  {path.name}")
        if path.suffix != ".drc":
            continue
        section = path.stem
        for line in path.read_text().splitlines():
            category = re.match(r"# (Cat-\d+):", line)
            if category:
                section = category[1]
            if line.lstrip().startswith("#") or ".output(" not in line:
                continue
            label = re.search(r"""\.output\(\s*['"]([^:'"]+)""", line)
            if not label:
                raise ValueError(line)
            rule = label[1].strip()
            counts[section]["[EXT]" if rule.startswith("[EXT]") else rule] += 1
    rows = []
    for section, rules in counts.items():
        ids = " ".join(key if n == 1 else f"{key}×{n}" for key, n in rules.items())
        rows.append(f"| {section} | {sum(rules.values())} | {ids} |")
    return "\n".join(rows), "\n".join(hashes)


class Inventory(unittest.TestCase):
    maxDiff = None

    def test_sources_and_outputs(self):
        doc = DOC.read_text()
        rows, hashes = inventory(DECK)
        self.assertEqual(doc.split("|---|---:|---|\n")[1].split("\n\n")[0], rows)
        self.assertEqual(doc.split("<!-- sources -->\n```text\n")[1].split("\n```")[0], hashes)

    def test_layers(self):
        source = (DECK.parent / "00_Layers.drc").read_text()
        aliases = {"TEMP": "SCRB", "M1_LBL": "TXM1", "M2_LBL": "TXM2",
                   "M1S": "M1", "M2S": "M2"}
        inputs = {}
        for name, layer, datatype in re.findall(r"^(\w+)\s*=\s*input\((\d+),\s*(\d+)\)", source, re.M):
            key = aliases.get(name, name)
            pair = (int(layer), int(datatype))
            self.assertEqual(inputs.setdefault(key, pair), pair)
        self.assertEqual(inputs, {**TR1UM.layers, "MASK": (63, 0),
                                  "TXM1": TR1UM.labels["M1"], "TXM2": TR1UM.labels["M2"]})
        table = DOC.read_text().split("| 入力と主な派生領域")[1].split("\n\n")[0]
        for name, (layer, datatype) in inputs.items():
            self.assertIn(f"{name} `{layer}/{datatype}`", table)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Inventory)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Review the TR-1um drawing inventory")
