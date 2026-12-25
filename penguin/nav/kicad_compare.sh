#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Compile upstream control methods independently from Penguin's Qt port.
# Supply a read-only local KiCad checkout to run completely offline.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
src=${KICAD_REFERENCE:-$PWD/build-penguin/kicad}
if [[ ! -d "$src" ]]; then
    src="$tmp/kicad"
    git clone --depth 1 --branch 10.0.8 --filter=blob:none --sparse https://gitlab.com/kicad/code/kicad.git "$src"
    git -C "$src" sparse-checkout set common/view include/view
fi
(
  cd "$src"
  [[ $(git rev-parse HEAD) == e432beac2668303194ba2040274f9e5efe773fc0 ]]
  shasum -a 256 --check <<'HASHES'
4d93c3882abf15c51f0003d64838af977c627380c17760d5f05d22ab3fc56409  common/view/wx_view_controls.cpp
11f2b4bdb84875252736b5693830afee37b424080e42f986592ef13175f65282  common/view/zoom_controller.cpp
d988e0d817e81aae8d16f96b25285dce7fed60f846e56aa0e9b380737a144402  include/view/zoom_controller.h
HASHES
  sed -n '157p;163p' include/view/zoom_controller.h > "$tmp/mac_scale.inc"
  sed -n '120,138p' common/view/zoom_controller.cpp > "$tmp/zoom.inc"
  sed -n '418,534p;735,743p;979,994p' common/view/wx_view_controls.cpp > "$tmp/controls.inc"
  sed -n '336,340p' common/view/wx_view_controls.cpp > "$tmp/drag.inc"
)
kl="$PWD/build-release"
set -- "$kl"
source="$tmp/compare.cc"
cp penguin/nav/kicad_compare.cc "$source"
source penguin/nav/compile.sh
for scale in 1 2; do
  DYLD_LIBRARY_PATH="$kl:$kl/db_plugins" QT_SCALE_FACTOR="$scale" QT_QPA_PLATFORM=offscreen \
    QT_PLUGIN_PATH="$qt/qt-6/plugins" "$tmp/nav-test"
done
