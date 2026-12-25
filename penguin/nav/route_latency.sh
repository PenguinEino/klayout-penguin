#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Time from a mouse move to the finished paint of the stock Path preview,
# detour search included, and of the click on the route on display. The default takes about a minute on an idle Mac.
# ROUTE_ROUNDS=160 repeats the original long run, ROUTE_SMOKE=1 checks only
# that the script works.
set -euo pipefail
if [[ $# != 1 ]]; then
  echo "Usage: $0 NEW_OUTPUT_DIRECTORY" >&2
  exit 2
fi
mkdir -p "$(dirname "$1")"
mkdir "$1"
out=$(cd "$1" && pwd)
cd "$(dirname "$0")/../.."
export QT_QPA_PLATFORM=offscreen ROUTE_ROUNDS=${ROUTE_ROUNDS:-20}
if [[ ${ROUTE_SMOKE:-0} == 1 ]]; then export ROUTE_ROUNDS=1; fi
if [[ ! $ROUTE_ROUNDS =~ ^[1-9][0-9]*$ ]]; then echo "Invalid ROUTE_ROUNDS: $ROUTE_ROUNDS" >&2; exit 2; fi
{
  sw_vers
  uptime
  sysctl hw.model machdep.cpu.brand_string hw.memsize hw.ncpu
  git rev-parse HEAD
  git status --short
  echo "rounds=$ROUTE_ROUNDS synthetic Qt offscreen"
  shasum -a 256 build-release/libklayout_{db,laybasic,layui,lay,edt}.0.dylib penguin/nav/route_latency.* penguin/python/penguin/{ui,editor,router,path_walk,stock_preview,physical,tr1um}.py
  for fixture in inverter bank; do
    for dpr in 1 2; do
      export PENGUIN_HOME="$out/home-$fixture-$dpr"
      mkdir "$PENGUIN_HOME"
      QT_SCALE_FACTOR="$dpr" ROUTE_CASE="$fixture" ROUTE_OUT="$out/$fixture-dpr$dpr.csv" \
        ./penguin/run -nc -z -r "$PWD/penguin/nav/route_latency.py"
    done
  done
  uptime
} 2>&1 | tee "$out/machine.txt"
python3 - "$out" "$ROUTE_ROUNDS" <<'PY' | tee "$out/summary.txt"
import csv
import math
from pathlib import Path
import sys

out, rounds = Path(sys.argv[1]), int(sys.argv[2])
cases = ("straight", "wall", "both_L", "enclosed")
outcomes = dict(straight=("straight",), detour=("wall", "both_L"), blocked=("enclosed",))
ok = True
for fixture in ("inverter", "bank"):
    for dpr in (1, 2):
        path = out / f"{fixture}-dpr{dpr}.csv"
        with path.open() as stream:
            rows = list(csv.DictReader(stream))
        assert [(int(r["round"]), int(r["sample"]), r["case"]) for r in rows] == [
            (i, j, case) for i in range(rounds) for j in range(8) for case in cases]
        for r in rows:
            start, sent, paint, end = (int(r[k]) for k in (
                "input_ns", "sent_ns", "paint_enter_ns", "dispatch_return_ns"))
            assert start <= sent <= paint <= end and int(r["paints"]) > 0
            # Straight previews never search. Every other one must have.
            assert (int(r["expanded"]) > 0) == (r["case"] != "straight")
            assert r["blocked"] == str(r["case"] == "enclosed")
        for outcome, members in outcomes.items():
            group = [r for r in rows if r["case"] in members]
            elapsed = sorted(int(r["dispatch_return_ns"]) - int(r["input_ns"]) for r in group)
            expanded = sorted(int(r["expanded"]) for r in group)
            prefix = f"{path.name} {outcome} ({'+'.join(members)}) n={len(group)} expanded={expanded[0]}..{expanded[-1]}"
            if rounds < 5:
                print(prefix, "smoke only")
                continue
            p50, p95 = (elapsed[math.ceil(len(group) * q) - 1] for q in (.5, .95))
            status = "report only"
            if fixture == "inverter":
                ok &= p95 <= 50_000_000
                status = "PASS" if p95 <= 50_000_000 else "FAIL"
            print(prefix, f"p50={p50/1e6:.3f}ms p95={p95/1e6:.3f}ms max={elapsed[-1]/1e6:.3f}ms", status)
sys.exit(0 if ok else 1)
PY
