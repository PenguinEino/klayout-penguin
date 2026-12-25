#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Apple Silicon + Nix Qt 6. Pass the fork's lib directory to test its built-in
# canvas registration. With no argument, attach the filter to stock KLayout.
set -euo pipefail
if [[ $# != 0 ]]; then kl=$(cd "$1" && pwd); fi
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

source=penguin/nav/trackpad_test.cc
source penguin/nav/compile.sh
fork=$#
set --
if [[ ${PDK:-} == TR-1um ]]; then
  set -- "$PDK_ROOT/$PDK/libs.tech/klayout/libraries/TR-1um_frame_25x25.gds"
fi
for scale in 1 2; do
  DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" QT_SCALE_FACTOR="$scale" QT_QPA_PLATFORM=offscreen \
      QT_PLUGIN_PATH="$qt/qt-6/plugins" "$tmp/nav-test" "$@"
done
clang++ "${flags[@]}" penguin/nav/event_test.cc src/tl/unit_tests/tlEventsTests.cc \
    -L"$kl" -Wl,-rpath,"$qt" -Wl,-rpath,"$kl" -lklayout_tl -framework QtCore -o "$tmp/event-test"
TESTTMP="$tmp" DYLD_LIBRARY_PATH="$kl" "$tmp/event-test"
if [[ $fork -gt 0 ]]; then
  set -- "$kl"
  source=penguin/nav/settings_test.cc
  source penguin/nav/compile.sh
  for scale in 1 2; do
    HOME="$tmp" DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" QT_SCALE_FACTOR="$scale" QT_QPA_PLATFORM=offscreen \
      QT_PLUGIN_PATH="$qt/qt-6/plugins" "$tmp/nav-test"
  done
  set -- "$kl"
  source=penguin/nav/layout_handle_test.cc
  source penguin/nav/compile.sh
  DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" "$tmp/nav-test"
  set -- "$kl"
  source=penguin/nav/redraw_thread_test.cc
  sources=$(printf 'src/laybasic/laybasic/%s.cc ' layRedrawThread layRedrawThreadWorker layRedrawThreadCanvas layRedrawLayerInfo)
  source penguin/nav/compile.sh
  sources=
  DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" QT_QPA_PLATFORM=offscreen QT_PLUGIN_PATH="$qt/qt-6/plugins" "$tmp/nav-test"
  set -- "$kl"
  source=penguin/nav/wide_marks_test.cc
  source penguin/nav/compile.sh
  DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" "$tmp/nav-test"
  # Only the fork has this canvas registration. All generated captures stay
  # in the temporary directory and are explicitly marked as offscreen.
  coverage=penguin/nav
  source=$coverage/input_test.cc
  set -- "$kl"
  source penguin/nav/compile.sh
  for scale in 1 2; do
    DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" QT_SCALE_FACTOR="$scale" QT_QPA_PLATFORM=offscreen \
      QT_PLUGIN_PATH="$qt/qt-6/plugins" "$tmp/nav-test" "$tmp/input-$scale.csv"
    python3 -B "$coverage/test_input.py" "$tmp/input-$scale.csv"
  done
fi
