#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# From a macOS Penguin build: ./penguin/nav/paste_latency.sh NEW_DIRECTORY
set -euo pipefail
if [[ $# != 1 ]]; then echo "Usage: $0 NEW_DIRECTORY" >&2; exit 2; fi
mkdir -p "$(dirname "$1")"
mkdir "$1"
out=$(cd "$1" && pwd)
cd "$(dirname "$0")/../.."
profiles=$(mktemp -d)
trap 'rm -rf "$profiles"' EXIT
unset PYTHONOPTIMIZE PENGUIN_RESULTS QT_SCREEN_SCALE_FACTORS
export QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1 STOCK_ROUNDS=20 STOCK_INSTANCES=16
export STOCK_SMART=0 STOCK_CORRECTIONS=0 PENGUIN_MODE=Enforce PENGUIN_DEVICES=wrapped
{
  sw_vers
  sysctl hw.model machdep.cpu.brand_string hw.memsize hw.ncpu
  if [[ -e .git ]]; then git rev-parse HEAD; fi
  shasum -a 256 build-release/libklayout_{db,laybasic,layui,lay,edt}.0.dylib \
    penguin/nav/{stock_latency.py,paste_latency.py,paste_latency.sh} \
    penguin/tests/{test_move_veto,test_stock_hierarchy,test_stock_gui}.py \
    penguin/python/penguin/{stock_preview,stock_draw,stock_candidate,stock_delete,move_window,editor}.py
  for scale in 1 2; do
    for fixture in inverter bank child; do
      key="$fixture-dpr$scale"
      export PENGUIN_HOME="$profiles/$key"
      mkdir "$PENGUIN_HOME"
      QT_SCALE_FACTOR="$scale" STOCK_CASE="$fixture" STOCK_OUT="$out/$key.csv" \
        ./penguin/run -nc -z -r "$PWD/penguin/nav/paste_latency.py"
    done
  done
} | tee "$out/machine.txt"
python3 - "$out" <<'PY' | tee "$out/summary.txt"
import csv
from pathlib import Path
import sys

if not __debug__:
    raise RuntimeError("CSV validation requires Python assertions")
passed = True
for scale in (1, 2):
    for fixture in ("inverter", "bank", "child"):
        path = Path(sys.argv[1]) / f"{fixture}-dpr{scale}.csv"
        with path.open() as stream:
            rows = list(csv.DictReader(stream))
        counts = (1,) if fixture == "child" else (1, 2)
        assert len(rows) == 80 * len(counts)
        for shapes in counts:
            for command in ("cm_paste_interactive", "cm_duplicate_interactive"):
                group = [r for r in rows if int(r["shapes"]) == shapes and r["command"] == command]
                assert [(int(r["iteration"]), r["candidate"]) for r in group] == [
                    (i, c) for i in range(20) for c in ("short", "legal")]
                samples, wall = [], []
                for row in group:
                    start, sent, paint, end = (int(row[k]) for k in (
                        "input_ns", "sent_ns", "paint_enter_ns", "dispatch_return_ns"))
                    assert start <= sent <= paint <= end and int(row["paints"]) > 0
                    assert ("SHORT" in row["status"]) == (row["candidate"] == "short")
                    samples.append(int(row["cpu_ns"]) / 1e6)
                    wall.append((end-start) / 1e6)
                p95 = sorted(samples)[37]  # Decides. The wall clock also counts the other programs.
                passed &= p95 <= 50
                print(f"{path.name} {shapes} shape(s) {command} n=40 first={samples[0]:.3f}ms "
                      f"cpu_p95={p95:.3f}ms max={max(samples):.3f}ms over={sum(x > 50 for x in samples)} "
                      f"wall_p95={sorted(wall)[37]:.3f}ms max={max(wall):.3f}ms "
                      f"{'PASS' if p95 <= 50 else 'FAIL'}")
sys.exit(0 if passed else 1)
PY
