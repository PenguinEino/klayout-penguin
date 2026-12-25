#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Usage: ./penguin/nav/measure.sh OUTPUT_DIR [--live]
set -euo pipefail
if [[ $# -lt 1 || $# -gt 2 || ($# == 2 && ${2:-} != "--live") ]]; then
  echo "Usage: $0 OUTPUT_DIR [--live]" >&2
  exit 2
fi
root=$(cd "$(dirname "$0")/../.." && pwd)
if [[ ${PDK:-} != TR-1um ]]; then
  exec "$root/penguin/env" "$root/penguin/nav/measure.sh" "$@"
fi
mode=synthetic
if [[ ${2:-} == --live ]]; then mode=live; fi
mkdir -p "$(dirname "$1")"
mkdir "$1" # Never overwrite an existing run.
out=$(cd "$1" && pwd)
cd "$root"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
source=penguin/nav/benchmark.cc
kl=$PWD/build-release
set -- "$kl"
source penguin/nav/compile.sh
{
  sw_vers
  sysctl hw.model machdep.cpu.brand_string hw.memsize hw.ncpu
  echo "mode=$mode"
  shasum -a 256 build-release/libklayout_laybasic.0.dylib src/laybasic/laybasic/{layTrackpadNavigation.h,layKiCadViewControls.h,layLayoutCanvas.cc} "$source" penguin/nav/{live_inputs.py,summarize.py}
} > "$out/machine.txt"
for cell in DFFS OSS_FRAME_GIO; do
  if [[ $cell == DFFS ]]; then
    file=$PDK_ROOT/$PDK/STDLIB/LogicCells/gds/DFFS.gds
  else
    file=$PDK_ROOT/$PDK/libs.tech/klayout/libraries/TR-1um_frame_25x25.gds
  fi
  shasum -a 256 "$file" >> "$out/machine.txt"
  if [[ $mode == live ]]; then
    echo "$cell: Collect 30 painted frames EACH before clicking Save. Fit restores the full layout."
    echo "Right drag, then hold right and scroll with two fingers on both axes. Release, scroll vertically, flick, pinch."
    echo "Also rotate an ordinary mouse wheel and drag with the middle button. Early Save is diagnostic only."
    echo "Live samples: $out/$cell.csv.partial     Qt input: $out/$cell.csv.events.tsv"
    unset QT_SCALE_FACTOR QT_SCREEN_SCALE_FACTORS
    DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" QT_PLUGIN_PATH="$qt/qt-6/plugins" QT_QPA_PLATFORM=cocoa \
      "$tmp/nav-test" live "$file" "$cell" "$out/$cell.csv" || {
        shopt -s nullglob
        python3 penguin/nav/summarize.py "$out"/*.csv "$out"/*.csv.partial | tee "$out/summary.txt" || true
        echo "FAIL: live measurement did not finish. Partial data is for diagnostics only." | tee -a "$out/summary.txt" >&2
        exit 2
      }
  else
    for scale in 1 2; do
      DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" QT_PLUGIN_PATH="$qt/qt-6/plugins" QT_QPA_PLATFORM=offscreen \
        QT_SCALE_FACTOR="$scale" "$tmp/nav-test" synthetic "$file" "$cell" "$out/$cell-dpr$scale.csv"
    done
  fi
done
python3 penguin/nav/summarize.py "$out"/*.csv | tee "$out/summary.txt"
