# SPDX-License-Identifier: GPL-3.0-or-later
"""Summarize interactive latency and memory trends from the GUI soak log."""
import csv
import math
from pathlib import Path
import statistics
import sys


def p95_ns(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1] / 1e6


def summarize(name):
    with open(name) as f:
        rows = list(csv.DictReader(f))
    commits = [row for row in rows if row["commit_ns"]]
    if len(commits) < 160 or len(rows) != 8 * len(commits):
        print(f"{name} incomplete")
        return False
    if any(int(row["round"]) != i or int(row["tab"]) != i % 2 for i, row in enumerate(commits)):
        print(f"{name} unexpected tab or skipped round")
        return False
    preview = p95_ns([int(row["preview_ns"]) for row in rows])
    commit = p95_ns([int(row["commit_ns"]) for row in commits])
    print(f"{Path(name).name} rounds={len(commits)} previews={len(rows)} "
          f"preview_p95={preview:.3f}ms commit_p95={commit:.3f}ms")
    # Each tab fills its display history during the first 64 cycles. Compare
    # complete sets of orientations after warm-up. Report retained pages
    # separately so a high RSS alone is not mistaken for a live allocation.
    growing = False
    for field in ("rss_kib", "heap_blocks", "heap_live_bytes", "heap_allocated_bytes"):
        values = [int(row[field]) for row in commits]
        blocks = [statistics.median(values[i:i + 16]) for i in range(64, len(values) - 15, 16)]
        print(f"  {field} min={min(values)} max={max(values)} 16-round medians after warm-up={blocks}")
        if field in ("heap_blocks", "heap_live_bytes") and all(a < b for a, b in zip(blocks, blocks[1:])):
            print("  sustained increase in", field)
            growing = True
    return preview <= 50 and commit <= 150 and not growing


if __name__ == "__main__":
    results = [summarize(name) for name in sys.argv[1:]]
    sys.exit(0 if results and all(results) else 1)
