#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
if ! command -v nix >/dev/null; then
    export PATH="/nix/var/nix/profiles/default/bin:$HOME/.nix-profile/bin:$PATH"
fi
# Let penguin/run select its TR-1um shell, including an explicit PENGUIN_EDA.
unset PDK KLAYOUT_PATH KLAYOUT_PYTHONPATH DYLD_LIBRARY_PATH
mkdir -p "$root/build-penguin"
PENGUIN_HOME=$(mktemp -d "$root/build-penguin/snap-demo.XXXXXXXX")
export PENGUIN_HOME PENGUIN_SNAP_DEMO="$1" PYTHONDONTWRITEBYTECODE=1
exec "$root/penguin/run" -nc -rm "$here/demo.py"
