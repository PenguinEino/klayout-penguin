#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# From one pointer motion until the canvas is painted again, with Path and with a dragged device,
# beside the same motions in KLayout without Penguin. Offscreen: this is not the speed of a real screen.
# FRAME_SCENES="inverter nand chain shared" and FRAME_TOOLS="path device" select less.
# For 100 devices including the live checks and line totals, use FRAME_SCENES=hundred
# FRAME_TOOLS=device FRAME_KINDS=0 PENGUIN_MODE=Enforce FRAME_DETAILS=1.
# QT_SCALE_FACTOR=2 (default) paints as many pixels as a Retina screen.
# FRAME_PROFILE=1 prints a Python profile to the .log files, FRAME_PROFILE=first only of the first motion. FRAME_KINDS="0 1" selects Penguin (0) and plain (1).
# FRAME_TRACE=1 measures nothing. It writes what the canvas shows after every motion, to compare two versions with diff.
set -euo pipefail
if [[ $# != 1 ]]; then
  echo "Usage: $0 NEW_OUTPUT_DIRECTORY" >&2
  exit 2
fi
mkdir -p "$(dirname "$1")"
mkdir "$1"
out=$(cd "$1" && pwd)
cd "$(dirname "$0")/../.."
root=$PWD
if [[ -z "${PDK:-}" || -z "${KLAYOUT_PATH:-}" ]]; then
  rmdir "$out"
  exec "$root/penguin/env" "$root/penguin/nav/frame_latency.sh" "$out"
fi
export QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=${QT_SCALE_FACTOR:-2} FRAME_OUT=$out FRAME_COUNT=${FRAME_COUNT:-240}
export FRAME_WIDTH=${FRAME_WIDTH:-1500} FRAME_HEIGHT=${FRAME_HEIGHT:-950}
{ uptime; git rev-parse HEAD; git status --short; } > "$out/machine.txt"
# One after the other, nothing else may disturb the clock.
for scene in ${FRAME_SCENES:-inverter nand chain shared}; do
  for tool in ${FRAME_TOOLS:-path device}; do
    export FRAME_SCENE=$scene FRAME_TOOL=$tool
    for kind in $([[ ${FRAME_TRACE:-} = 1 ]] && echo 0 || echo ${FRAME_KINDS:-0 1}); do
      home="$out/home-$scene-$tool-$kind"
      mkdir "$home"
      log="$out/$scene-$tool-$kind.log"
      if [[ $kind = 0 ]]; then
        FRAME_PLAIN=0 PENGUIN_HOME="$home" nice ./penguin/run -nc -z -r "$root/penguin/nav/frame_latency.py" > "$log" 2>&1 || tail -20 "$log"
      else
        FRAME_PLAIN=1 KLAYOUT_HOME="$home" nice klayout -e -nc -z -r "$root/penguin/nav/frame_latency.py" > "$log" 2>&1 || tail -20 "$log"
      fi
    done
  done
done
uptime >> "$out/machine.txt"
[[ ${FRAME_TRACE:-} != 1 ]] || exit 0
python3 - "$out" <<'PY' | tee "$out/summary.txt"
import csv
import math
from pathlib import Path
import sys

print(f"{'scene':9} {'tool':7} {'kind':8} {'p50':>6} {'p95':>6} {'max':>6} {'first':>6} | {'event':>6} {'paint':>6} (p50) | {'cpu p50':>7} paints/s  canvas  (ms)")
out = Path(sys.argv[1])
for path in sorted(out.glob("*-*-*.csv")):
    scene, tool, kind = path.stem.split("-")
    rows = list(csv.DictReader(path.open()))

    def rank(key, q):
        values = sorted(float(r[key]) for r in rows)
        return values[math.ceil(len(values) * q) - 1]
    first = max(float(r["wall_ms"]) for r in rows if r["motion"] == "0")
    rate, size = path.with_suffix(".rate").read_text().split()
    print(f"{scene:9} {tool:7} {kind:8} {rank('wall_ms', .5):6.1f} {rank('wall_ms', .95):6.1f} {rank('wall_ms', 1):6.1f} {first:6.1f} | "
          f"{rank('event_ms', .5):6.1f} {rank('paint_ms', .5):6.1f}       | {rank('cpu_ms', .5):7.1f} {rate:>8}  {size}")
    if min(int(r["paints"]) for r in rows) < 1:
        print("   motions without a paint:", sum(r["paints"] == "0" for r in rows), "of", len(rows))
PY
