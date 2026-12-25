# SPDX-License-Identifier: GPL-3.0-or-later
"""Median, 95th percentile and maximum of each action in the directory of action_latency.sh.

``shown``: until the canvas was painted. ``longest``: the longest time in which the window did not answer.
``done``: until the dock had read the edit and showed what it left.
Several directories are pooled. Name the versions with NAME=DIRECTORY to see them side by side.
"""
import csv
import math
from pathlib import Path
import sys


def rank(values, q):
    values = sorted(values)
    return values[math.ceil(len(values) * q) - 1]


def load(folders):
    found = {}
    for folder in folders:
        for path in sorted(Path(folder).glob("*-*.csv")):
            scene, kind = path.stem.rsplit("-", 1)
            for row in csv.DictReader(path.open()):
                found.setdefault((scene, row["action"]), {}).setdefault(kind, []).append(row)
    return found


def cell(rows, key):
    values = [float(r[key]) for r in rows]
    return f"{rank(values, .5):7.1f} {rank(values, .95):7.1f} {rank(values, 1):7.1f}"


def main(names):
    versions = {}
    for name in names:
        label, _, folder = name.rpartition("=")
        versions.setdefault(label, []).append(folder)
    data = {label: load(folders) for label, folders in versions.items()}
    columns = [(label, kind) for label in data for kind in ("penguin", "plain")
               if any(kind in row for row in data[label].values())]
    print("p50, p95 and max in ms")
    print(f"{'scene':10} {'action':22} {'n':>4}", *(f"| {(label + ' ' + kind).strip():^23} shown | {'longest':^23} | {'done':^23}"
                                                  for label, kind in columns))
    for scene, action in dict.fromkeys(k for found in data.values() for k in found):
        texts, count = [], 0
        for label, kind in columns:
            rows = data[label].get((scene, action), {}).get(kind)
            count = count or len(rows or ())
            texts.append("| " + " | ".join([cell(rows, k) for k in ("shown_ms", "longest_ms", "done_ms")]
                                           if rows and "CPU" not in action else
                                           [cell(rows, "cpu_ms"), " " * 23, " " * 23] if rows else [" " * 23] * 3))
        print(f"{scene:10} {action:22} {count:4}", *texts)


if __name__ == "__main__":
    main(sys.argv[1:])
