# SPDX-License-Identifier: GPL-3.0-or-later
"""Reproduce TR-1um rule parity with the last implementation before gate reuse.

out="$(mktemp -d)"
git show acb11036121fde55896980bb8009909a3df46068:penguin/python/penguin/tr1um.py > "$out/tr1um.py"
QT_QPA_PLATFORM=offscreen PENGUIN_HOME="$out/home" PENGUIN_GATE_REFERENCE="$out/tr1um.py" \
    ./penguin/run -nc -z -r "$PWD/penguin/tests/compare_gate_reuse.py"
"""
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gate_reuse import GateReuse

path = Path(os.environ["PENGUIN_GATE_REFERENCE"])
if hashlib.sha256(path.read_bytes()).hexdigest() != "a603913a1d5fb92f4df40ef9f2416a6662bd350cd439575a850550b943bce669":
    raise ValueError("Expected the TR-1um rules at acb1103")
spec = importlib.util.spec_from_file_location("penguin.prior_tr1um", path)
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)


class CompareGateReuse(GateReuse):
    comparisons = 0

    def compare(self, before, hit):
        current = super().compare(before, hit)
        original = prior.Rules(current)
        for changes in (None, ("CO",), ("GC",), ("V1", "M2", "GC"), ("AR",)):
            regions = current.layers if changes is None else dict(current.layers)
            layers = current.rules if changes is None else changes
            self.assertEqual(list(current.process.drc(regions, layers)), list(original.drc(regions, layers)))
            CompareGateReuse.comparisons += 1
        return current


suite = unittest.defaultTestLoader.loadTestsFromTestCase(CompareGateReuse)
if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
    raise RuntimeError("Gate DRC differs from acb1103")
print("Order-sensitive DRC comparisons", CompareGateReuse.comparisons)
