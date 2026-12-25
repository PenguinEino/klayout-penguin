#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
mkdir -p "$root/build-penguin"
out=$(mktemp -d "$root/build-penguin/snap-boundary.XXXXXXXX")
echo "$out"
unset PYTHONPATH KLAYOUT_PYTHONPATH DYLD_LIBRARY_PATH PYTHONOPTIMIZE QT_SCREEN_SCALE_FACTORS
export QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1
export CHECK_DIR="$out" CHECK_SOURCE="$root"
export PENGUIN_HOME="$out/home" KLAYOUT_HOME="$out/home"
mkdir "$PENGUIN_HOME"

# penguin/run enters the TR-1um shell when needed. Keep a relative PENGUIN_EDA valid.
(
    cd "$root"
    shasum -a 256 penguin/examples/snap/boundary/{run.sh,check.py,summary.py} \
        penguin/python/penguin/*.py build-release/libklayout_{db,laybasic,layui,edt,lay}.0.30.13.dylib
) > "$out/inputs.sha256"
"$root/penguin/run" -nc -z -r "$here/check.py" > "$out/check.log" 2>&1 || {
    cat "$out/check.log"
    exit 1
}
(cd "$root" && shasum -a 256 -c "$out/inputs.sha256") > "$out/integrity.log"
status=0
python3 "$here/summary.py" "$out" > "$out/summary.tsv" || status=$?
cat "$out/summary.tsv"
(
    cd "$out"
    shasum -a 256 all.json inputs.json inputs.sha256 integrity.log check.log summary.tsv \
        */{input.gds,drc.log,drc.lyrdb,result.json} > SHA256SUMS
)
exit "$status"
