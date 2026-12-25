#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# No argument tests the current filter against stock Nix libraries.
# Pass the built fork's lib directory to exercise its own registration.
set -euo pipefail
if [[ $# != 0 ]]; then kl=$(cd "$1" && pwd); fi
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

source=penguin/nav/window_dispatch.cc
source penguin/nav/compile.sh
for scale in 1 2; do
  DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" QT_SCALE_FACTOR="$scale" QT_QPA_PLATFORM=offscreen \
      QT_PLUGIN_PATH="$qt/qt-6/plugins" "$tmp/nav-test"
done
