#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Time of one pointer motion with Box, Path, Partial and Move, on layouts of
# 500 and 5,000 shapes. Takes about a minute. Compare CPU time and extracted
# shapes when the Mac is busy.
# HOVER_TOOLS="short space outline" times clicks that the check refuses.
# HOVER_SIZES="500 5000 50000" adds a large layout (minutes).
# HOVER_TOOLS="box move" and HOVER_CASES="0" (cells) or "1" (schematic) select less.
# HOVER_DEVICES=100 HOVER_CASES=1 HOVER_TOOLS=device drags one of 100 devices.
# HOVER_EARLY=1 also starts gestures before the dock has read an Undo.
# HOVER_PROFILE="box first" prints a Python profile of that case.
set -euo pipefail
if [[ $# != 1 ]]; then
  echo "Usage: $0 NEW_OUTPUT_DIRECTORY" >&2
  exit 2
fi
mkdir -p "$(dirname "$1")"
mkdir "$1"
out=$(cd "$1" && pwd)
cd "$(dirname "$0")/../.."
export QT_QPA_PLATFORM=offscreen HOVER_ROUNDS=${HOVER_ROUNDS:-2} HOVER_TOOLS=${HOVER_TOOLS:-box path move partial wire two device}
export HOVER_EARLY=${HOVER_EARLY:-0}
{
  uptime
  git rev-parse HEAD
  git status --short
  for size in ${HOVER_SIZES:-500 5000}; do
    # Two layouts at a time. CPU time is not affected much.
    pids=()
    for linked in ${HOVER_CASES:-0 1}; do
      home="$out/home-$size-$linked"
      mkdir "$home"
      PENGUIN_HOME="$home" HOVER_SHAPES=$size HOVER_LINKED=$linked HOVER_OUT="$out/$size-$linked.csv" \
        ./penguin/run -nc -z -r "$PWD/penguin/nav/hover_latency.py" &
      pids+=($!)
    done
    for pid in "${pids[@]}"; do wait "$pid"; done
  done
  uptime
} 2>&1 | tee "$out/machine.txt"
python3 - "$out" <<'PY' | tee "$out/summary.txt"
import csv
import math
from pathlib import Path
import sys

groups = {}
for path in sorted(Path(sys.argv[1]).glob("*.csv")):
    with path.open() as stream:
        for row in csv.DictReader(stream):
            groups.setdefault((int(row["shapes"]), int(row["linked"]), row["case"]), []).append(row)
print(f"{'shapes':>6} {'design':9} {'case':14} {'n':>3} {'cpu p50':>8} {'cpu p95':>8} {'wall p50':>8} {'wall p95':>8} extracted")
for (size, linked, case), rows in sorted(groups.items()):
    def rank(key, q):
        values = sorted(float(r[key]) for r in rows)
        return values[math.ceil(len(values) * q) - 1]
    print(f"{size:6} {'schematic' if linked else 'cells':9} {case:14} {len(rows):3} "
          f"{rank('cpu_ms', .5):8.1f} {rank('cpu_ms', .95):8.1f} {rank('wall_ms', .5):8.1f} {rank('wall_ms', .95):8.1f} "
          f"{rank('extracted', .5):9.0f}")
PY
