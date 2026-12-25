# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the reopened GDS, each raw DRC category and the expected TR-1um boundaries."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from xml.etree import ElementTree as ET


def expected(family, gap):
    # Independent of the editor's rule table. Distances are in nm.
    if family in ("original", "new"):
        # Moving the bottom edge also changes the upper well's height.
        height = (22000 if family == "original" else 30000) - gap
        return [rule for rule, fail in (("WN.S1", gap < 4000), ("WN.S7", gap < 12000),
                                        ("WN.W1", height < 8000)) if fail]
    rule, limit = {"M1": ("M1.S1", 1400), "AP": ("AP.WN", 7000), "AN": ("AN.WN", 5000)}[family]
    return [rule] if gap < limit else []


def check(folder):
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    results = json.loads((folder / "all.json").read_text())
    cases = {(r["family"], r["gap_nm"]) for r in results}
    assert len(cases) == len(results) == 26, "Incomplete or duplicated matrix"
    print("family\tgap_or_enclosure_nm\tinitial\tlocal_full\tlocal_delta\tpath_preview\tstock_drc\tresult")
    failed = 0
    for case in results:
        family, gap = case["family"], case["gap_nm"]
        out = folder / f"{family}-{gap}"
        assert case == json.loads((out / "result.json").read_text())
        for name, field in (("input.gds", "input_sha256"), ("drc.lyrdb", "report_sha256")):
            assert sha256((out / name).read_bytes()).hexdigest() == case[field], out / name
        items = [i.findtext("category") for i in ET.parse(out / "drc.lyrdb").iter("item")]
        assert items == case["official"], out

        want = expected(family, gap)
        original = ["WN.S7"] if family == "original" else []
        delta = [] if (family, gap) == ("original", 10000) else want
        # 04_TapeOut.drc independently reports the same M1 gap as ER0045.
        deck = want + (["ER0045"] if family == "M1" and gap < 1400 else [])
        rules = [[i["rule"] for i in case[key] or []]
                 for key in ("baseline", "local_full", "local_delta", "local_candidate")]
        rules.append([s.strip("'").split(":")[0] for s in items])
        targets = (original, want, delta, want if family == "M1" else [], deck)
        ok = all(Counter(got) == Counter(target) for got, target in zip(rules, targets))
        print(family, gap, *(",".join(row) or "-" for row in rules), "PASS" if ok else "FAIL", sep="\t")
        if not ok:
            print(f"{family}-{gap} expected {targets}", file=sys.stderr)
            failed += 1
    if failed:
        raise SystemExit(f"{failed} of {len(results)} rule comparisons failed")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
