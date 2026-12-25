# SPDX-License-Identifier: GPL-3.0-or-later
# Shared Nix framework discovery for the two macOS navigation test programs.
flags=(-std=c++17 -DHAVE_QT -DHAVE_QTBINDINGS -DQT_NO_DEBUG -fPIC)
if [[ "$(uname -m)" == arm64 ]]; then flags+=(-include arm_acle.h); fi
if [[ $# == 0 ]]; then
  libs=(/nix/store/*-klayout-0.30.13/lib)
  kl=${libs[0]}
  flags+=(-DTEST_BASE_KLAYOUT)
fi
lib="$kl/libklayout_laybasic.0.dylib"
test -f "$lib" || { echo "Missing $lib. Enter the TR-1um shell first." >&2; exit 1; }
qt=$(otool -L "$lib" | awk -F'/QtCore.framework/' 'NF>1 {sub(/^[[:space:]]+/, "", $1); print $1}')
compat=$(otool -L "$lib" | awk -F'/QtCore5Compat.framework/' 'NF>1 {sub(/^[[:space:]]+/, "", $1); print $1}')
test -n "$qt" && test -n "$compat" || { echo "Expected Nix Qt frameworks" >&2; exit 1; }
flags+=("-F$qt" "-F$compat" "-I$compat/QtCore5Compat.framework/Headers" -Isrc/gsiqt/qtbasic)
for module in laybasic db tl gsi rdb; do flags+=("-Isrc/$module/$module"); done
for module in QtGui QtCore QtWidgets; do flags+=("-I$qt/$module.framework/Headers"); done

clang++ "${flags[@]}" -Wno-unused-command-line-argument -fsyntax-only src/laybasic/laybasic/layLayoutCanvas.cc
# $sources: files of the library whose classes are not exported
clang++ "${flags[@]}" "$source" ${sources:-} -framework QtCore -framework QtGui -framework QtWidgets \
    -L"$kl" -Wl,-rpath,"$qt" -Wl,-rpath,"$kl" -lklayout_laybasic -lklayout_db -lklayout_tl -lklayout_gsi -o "$tmp/nav-test"
