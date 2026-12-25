#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Full application and Penguin dock. The two layouts are created in memory.
set -euo pipefail
if [[ $# != 1 ]]; then
  echo "Usage: $0 OUTPUT_DIR" >&2
  exit 2
fi
mkdir -p "$(dirname "$1")"
mkdir "$1"
out=$(cd "$1" && pwd)
cd "$(dirname "$0")/../.."
{
  sw_vers
  sysctl hw.model machdep.cpu.brand_string hw.memsize hw.ncpu
  for dpr in 1 2; do
    echo "DPR $dpr"
    shasum -a 256 build-release/libklayout_{db,laybasic,layui,lay,edt}.0.dylib penguin/nav/soak.py penguin/python/penguin/{ui,editor,router,physical}.py
    # The wire starts at the gate contact that only the wrapped devices bring.
    PENGUIN_DEVICES=wrapped QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR="$dpr" SOAK_CSV="$out/inv-dpr$dpr.csv" \
      ./penguin/run -nc -z -r "$PWD/penguin/nav/soak.py"
  done
} | tee "$out/machine.txt"
python3 penguin/nav/soak_summary.py "$out"/*.csv | tee "$out/summary.txt"
