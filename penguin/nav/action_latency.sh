#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# How long the application is busy with every action of the user: tools, clicks, finished wires, Move, Undo, zoom,
# paste, Pick up, save and so on. KLayout without Penguin runs the same actions where it has them.
# Offscreen: this is not the speed of a real screen.
# ACTION_SCENES: inverter nand dffs hierarchy child chain shared shapes500 shapes5000 shapes50000
# ACTION_GROUPS: path refuse via box boolean move drag partial delete paste look navigate place save idle
# ACTION_KINDS="0 1" selects Penguin (0) and plain (1). ACTION_ROUNDS=3 repeats.
# ACTION_PROFILE="device drop" prints a Python profile of that action to the .log files.
# ACTION_TRACE=1 measures nothing. It writes what the user sees after every action, to compare two versions with diff.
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
  exec "$root/penguin/env" "$root/penguin/nav/action_latency.sh" "$out"
fi
export QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=${QT_SCALE_FACTOR:-2} ACTION_OUT=$out ACTION_ROUNDS=${ACTION_ROUNDS:-3}
export ACTION_WIDTH=${ACTION_WIDTH:-1500} ACTION_HEIGHT=${ACTION_HEIGHT:-950}
export ACTION_GROUPS=${ACTION_GROUPS:-path refuse via box boolean move drag partial delete paste look navigate place save idle}
unset PENGUIN_MODE PENGUIN_DEVICES
{ uptime; git rev-parse HEAD; git status --short; } > "$out/machine.txt"
# One after the other, nothing else may disturb the clock.
# A dialog that nobody closes would wait forever.
limit=${ACTION_TIMEOUT:-600} status=0
for scene in ${ACTION_SCENES:-inverter nand dffs hierarchy child chain shared}; do
  export ACTION_SCENE=$scene
  for kind in $([[ ${ACTION_TRACE:-} = 1 ]] && echo 0 || echo ${ACTION_KINDS:-0 1}); do
    home="$out/home-$scene-$kind"
    mkdir "$home"
    log="$out/$scene-$kind.log"
    if [[ $kind = 0 ]]; then
      ACTION_PLAIN=0 PENGUIN_HOME="$home" timeout "$limit" nice ./penguin/run -nc -z -r "$root/penguin/nav/action_latency.py" > "$log" 2>&1 || { tail -20 "$log"; status=1; }
    else
      ACTION_PLAIN=1 KLAYOUT_HOME="$home" timeout "$limit" nice klayout -e -nc -z -r "$root/penguin/nav/action_latency.py" > "$log" 2>&1 || { tail -20 "$log"; status=1; }
    fi
  done
done
uptime >> "$out/machine.txt"
[[ ${ACTION_TRACE:-} != 1 ]] || exit $status
python3 "$root/penguin/nav/action_summary.py" "$out" | tee "$out/summary.txt"
exit $status
