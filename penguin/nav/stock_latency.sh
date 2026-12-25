#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# macOS release build. Use a new output directory and isolate each Qt process.
# Defaults to the original raw-cursor baseline. STOCK_SMART=1 tests the
# profile default. Also set STOCK_CORRECTIONS=1 to exercise M1.S1 correction
# versus exact legal boundaries. STOCK_FIXTURE=inverter or bank selects one.
set -euo pipefail
if [[ $# != 1 ]]; then
  echo "Usage: $0 NEW_OUTPUT_DIRECTORY" >&2
  exit 2
fi
mkdir -p "$(dirname "$1")"
mkdir "$1"
out=$(cd "$1" && pwd)
cd "$(dirname "$0")/../.."
profiles=$(mktemp -d)
trap 'rm -rf "$profiles"' EXIT
export QT_QPA_PLATFORM=offscreen PENGUIN_MODE=Enforce PENGUIN_DEVICES=wrapped STOCK_SMART="${STOCK_SMART:-0}" STOCK_CORRECTIONS="${STOCK_CORRECTIONS:-0}"
case "${STOCK_FIXTURE:-both}" in
  inverter|bank) fixtures=("$STOCK_FIXTURE") ;;
  both) fixtures=(inverter bank) ;;
  *) echo "STOCK_FIXTURE must be inverter, bank or both" >&2; exit 2 ;;
esac
export STOCK_ROUNDS="${STOCK_ROUNDS:-20}" STOCK_INSTANCES="${STOCK_INSTANCES:-16}"
{
  sw_vers
  sysctl hw.model machdep.cpu.brand_string hw.memsize hw.ncpu
  echo "source=${STOCK_SOURCE:-$(git rev-parse HEAD)} rounds=$STOCK_ROUNDS instances=$STOCK_INSTANCES"
  shasum -a 256 build-release/libklayout_{db,laybasic,layui,lay,edt}.0.dylib penguin/nav/stock_latency.{sh,py} \
    penguin/python/penguin/{ui,editor,physical,stock_move,stock_preview,tr1um}.py
  for source in penguin/python/penguin/{native_snap,landmarks,partial_snap}.py; do
    if [[ -f "$source" ]]; then
      shasum -a 256 "$source"
    fi
  done
  for fixture in "${fixtures[@]}"; do
    for dpr in 1 2; do
      echo "$fixture DPR $dpr"
      export PENGUIN_HOME="$profiles/$fixture-$dpr"
      mkdir "$PENGUIN_HOME"
      QT_SCALE_FACTOR="$dpr" STOCK_CASE="$fixture" STOCK_OUT="$out/$fixture-dpr$dpr.csv" \
        ./penguin/run -nc -z -r "$PWD/penguin/nav/stock_latency.py"
    done
  done
} | tee "$out/machine.txt"
python3 - "$out" "$STOCK_ROUNDS" "$STOCK_CORRECTIONS" "${fixtures[@]}" <<'PY' | tee "$out/summary.txt"
import csv
import math
from pathlib import Path
import sys

out, rounds = Path(sys.argv[1]), int(sys.argv[2])
corrections = int(sys.argv[3])
tools = ["box", "path", "polygon", "move", "partial"]
kinds = ("spacing", "boundary") if corrections else ("legal", "short")
ok = True
for fixture in sys.argv[4:]:
    for dpr in (1, 2):
        path = out / f"{fixture}-dpr{dpr}.csv"
        print(path.name)
        with path.open() as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 4 * len(tools) * rounds
        for mode in tools:
            for action, limit in (("preview", 50), ("commit", 150)):
                group = [r for r in rows if r["tool"] == mode and r["action"] == action]
                assert {(int(r["iteration"]), r["candidate"]) for r in group} == {
                    (i, kind) for i in range(rounds) for kind in kinds}
                elapsed, spent = [], []
                for r in group:
                    start, sent, paint, end = (int(r[k]) for k in (
                        "input_ns", "sent_ns", "paint_enter_ns", "dispatch_return_ns"))
                    assert start <= sent <= paint <= end and int(r["paints"]) > 0
                    elapsed.append((end - start) / 1e6)
                    spent.append(int(r["cpu_ns"]) / 1e6)
                n = len(group)
                rank = math.ceil(n * 0.95) - 1
                value = sorted(spent)[rank]  # Decides. The wall clock also counts the other programs.
                passed = n >= 30 and value <= limit
                ok &= passed
                print(f"  {mode:7} {action:7} n={n} cpu_p95={value:7.3f}ms max={max(spent):7.3f}ms "
                      f"wall_p95={sorted(elapsed)[rank]:7.3f}ms max={max(elapsed):7.3f}ms {'PASS' if passed else 'FAIL'}")
sys.exit(0 if ok else 1)
PY
